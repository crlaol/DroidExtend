"""Thin JSON-safe bridge between WebView2 JS and Core / Win32 window."""
import inspect
import os
import queue
import sys
import threading
import traceback
import webbrowser

import window as fx


class Bridge:
    def __init__(self, core, win=None):
        self._core = core
        self._win = win
        self._view = None
        self._tray = None
        self._tray_q = queue.Queue()
        self._tray_thread = None
        self._quit_lock = threading.Lock()
        self._quitting = False
        self._quit_worker = None

    def __dir__(self):
        out = []
        for n in object.__dir__(self):
            if n.startswith("_"):
                continue
            try:
                v = getattr(self, n)
            except Exception:
                continue
            if inspect.ismethod(v) or inspect.isfunction(v):
                out.append(n)
        return out

    # ------------------------------------------------------------- JS API
    def snapshot(self):
        try:
            return self._core.snapshot()
        except Exception:
            return {"error": traceback.format_exc(limit=2)}

    def logs(self, seq=0):
        try:
            return self._core.log_since(seq)
        except Exception:
            return []

    def theme_frame(self):
        w = self._win
        if w is None:
            return
        dark = fx.resolve_dark(self._core.settings.get("theme", "auto"))
        try:
            w.dark_frame(dark)
            w.set_caption_theme(dark)
            w.frame_colors(fx.FRAME_BG_DARK if dark else fx.FRAME_BG_LIGHT,
                           fx.FRAME_LINE_DARK if dark else fx.FRAME_LINE_LIGHT)
        except Exception:
            pass

    def act(self, name, payload=None):
        payload = payload or {}
        c = self._core
        try:
            if name == "set":
                ok = c._set_field(payload.get("field"), payload.get("value"))
                if payload.get("field") == "theme":
                    self.theme_frame()
                return ok
            if name == "start":
                c.start(); return True
            if name == "stop":
                c.stop(); return True
            if name == "save_settings":
                c.apply_to_cfg(); c._save(); return True
            if name == "log":
                c.log(payload.get("text") or ""); return True
            if name == "open_url":
                url = str(payload.get("url") or "").strip()
                if url.startswith(("https://", "http://")):
                    webbrowser.open(url)
                return True
            if name == "quit":
                self.quit_app(); return "quit"
            if name == "installDriver":
                c.install_driver(); return True
            if name == "uninstallDriver":
                c.uninstall_driver(); return True
            if name == "diagnose":
                c.diagnose(); return True
            if name == "linkspeed":
                c.linkspeed(); return True
            if name == "cursorCheck":
                c.cursor_check(); return True
            if name == "testNotify":
                c.test_notify(); return True
            if name == "saveLog":
                return c.save_log()
            if name == "doc":
                return c.doc(payload.get("which"))
            if name == "cleanupOrphans":
                c.cleanup_orphans(); return True
            if name == "vddOff":
                c.vdd_off(); return True
            if name == "installUsbDriver":
                c.install_usb_driver(); return True
            if name == "installApk":
                c.install_apk(); return True
            if name == "openDir":
                return c.open_dir(payload.get("which") or "config")
            if name == "answer":
                return c.answer_ask(payload.get("id"), payload.get("ok"))
            if name == "privacy":
                return c.privacy()
            if name == "acceptTerms":
                return c.accept_terms()
            if name == "autoStream":
                c.auto_stream(); return True
            if name == "resetSettings":
                self._reset_settings(); return True
            return False
        except Exception:
            c.log("操作失败: %s" % traceback.format_exc(limit=2).strip().splitlines()[-1], "err")
            return False

    def _reset_settings(self):
        v = self._view
        ok = True
        if v is not None:
            try:
                ok = bool(v.create_confirmation_dialog(
                    "重置设置", "把界面上的参数恢复成默认值，并删掉已保存的设置文件。\n\n继续吗？"))
            except Exception:
                ok = True
        if ok:
            self._core.reset_settings()
            self.theme_frame()

    def _save_geom(self):
        w = self._win
        if w is None:
            return
        try:
            x, y, ww, hh = [int(v) for v in w.normal_rect()]
        except Exception:
            return
        if not (400 <= ww <= 8000 and 300 <= hh <= 6000):
            return
        spec = "%dx%d+%d+%d" % (ww, hh, x, y)
        if self._core.settings.get("window") != spec:
            self._core.settings["window"] = spec
            self._core._save()

    def quit_app(self):
        with self._quit_lock:
            if self._quitting:
                return True
            self._quitting = True
            self._core._closing = True
        self._save_geom()
        w = self._win
        if w is not None:
            try:
                w.hide()
            except Exception:
                pass
        worker = threading.Thread(target=self._quit_work, name="dx-quit", daemon=True)
        self._quit_worker = worker
        worker.start()
        return True

    def ensure_shutdown(self):
        """Wait for an in-flight quit or run cleanup if webview exited abnormally."""
        worker = self._quit_worker
        if worker is not None:
            worker.join(30)
            return
        with self._quit_lock:
            if self._quitting:
                return
            self._quitting = True
            self._core._closing = True
        self._quit_work(destroy_view=False)

    def _quit_work(self, destroy_view=True):
        self.stop_tray()
        w = self._win
        if w is not None:
            try:
                w.stop()
            except Exception:
                pass
        try:
            self._core.shutdown()
        except Exception:
            self._core.log("退出收尾失败: %s" % traceback.format_exc(limit=2), "err")
        if destroy_view and self._view is not None:
            try:
                self._view.destroy()
            except Exception:
                pass

    # ---------------------------------------------------------------- tray
    def start_tray(self):
        if self._tray is not None:
            return True
        try:
            import tray as tm
        except Exception:
            self._core.log("托盘图标模块加载失败: %s" % traceback.format_exc(limit=1), "err")
            return False
        if not tm.available():
            return False
        icon = None
        roots = [
            os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else "",
            self._core.app_root,
            os.path.dirname(self._core.app_root),
            getattr(sys, "_MEIPASS", "") if getattr(sys, "frozen", False) else "",
        ]
        for root in roots:
            if not root:
                continue
            for cand in ("icon.ico", "DroidExtend.ico", "app.ico"):
                p = os.path.join(root, cand)
                if os.path.isfile(p):
                    icon = p
                    break
            if icon:
                break
        if icon is None:
            self._core.log("没找到 DroidExtend.ico，托盘先用系统默认图标。", "err")
        t = tm.Tray(
            tip="%s v%s" % (self._core.app_name, self._core.version),
            on_command=self._tray_q.put,
            icon=icon,
            items=[(tm.CMD_SHOW, "显示主窗口"), (None, None), (tm.CMD_QUIT, "完全退出")],
            log=self._core.log)
        if not t.start():
            self._core.log("托盘图标没能加到通知区域。", "err")
            return False
        self._tray = t
        self._core.set_tray_balloon(t.balloon)
        self._tray_thread = threading.Thread(target=self._tray_loop, name="dx-tray", daemon=True)
        self._tray_thread.start()
        return True

    def _tray_loop(self):
        import tray as tm
        while True:
            cmd = self._tray_q.get()
            if cmd is None:
                return
            try:
                if cmd == tm.CMD_SHOW:
                    self.show_window()
                elif cmd == tm.CMD_QUIT:
                    self.quit_app()
                    return
            except Exception:
                self._core.log("托盘命令失败: %s" % traceback.format_exc(limit=1), "err")

    def stop_tray(self):
        t, self._tray = self._tray, None
        self._core.set_tray_balloon(None)
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass
        self._tray_q.put(None)

    def show_window(self):
        if self._win is not None:
            try:
                self._win.show()
                return
            except Exception:
                pass
        if self._view is not None:
            try:
                self._view.show()
            except Exception:
                pass

    def hide_to_tray(self):
        self._save_geom()
        if not self.start_tray():
            self._core.log("托盘图标没能显示，已最小化到任务栏。")
            if self._win is not None:
                self._win.show()
                self._win.minimize()
            return False
        self._core.log("已缩到托盘，双击托盘图标可以叫回来。")
        if self._win is not None:
            self._win.hide()
        return True

    def on_closing(self):
        if self._quitting:
            return True
        threading.Thread(target=self._closing_work, name="dx-close", daemon=True).start()
        return False

    def _closing_work(self):
        try:
            r = self.close_asked()
        except Exception:
            self._core.log("关闭时出错: %s" % traceback.format_exc(limit=1), "err")
            r = "quit"
        if r == "ask" and self._view is not None:
            try:
                self._view.evaluate_js("window.askClose && window.askClose()")
            except Exception:
                pass

    def close_asked(self):
        action = str(self._core.settings.get("close_action", "ask") or "ask")
        if action == "quit":
            self.quit_app()
            return "quit"
        if action == "tray":
            self.hide_to_tray()
            return "tray"
        return "ask"

    # ----------------------------------------------------------- window cmds
    def drag(self, _hit):
        if self._win is not None:
            self._win.browse()
        return True

    def win(self, action):
        w = self._win
        if w is None:
            return False
        if action == "min":
            w.minimize()
        elif action == "max":
            w.toggle_max()
        elif action == "dbl":
            w.double_click()
        elif action == "menu":
            w.system_menu()
        elif action == "close":
            return self.close_asked()
        elif action == "tray":
            return self.hide_to_tray()
        return True
