"""Entry point of the pywebview desktop shell."""
import ctypes
import os
import shutil
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = os.path.dirname(HERE)
for _d in (HOST, HERE):
    if _d not in sys.path:
        sys.path.insert(0, _d)

TITLE = "DroidExtend"
DESIGN_W, DESIGN_H = 1000, 640
MIN_W, MIN_H = 880, 600
WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
_WEBV2_CLIENT = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_BOOT = None

_CLR_CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <startup useLegacyV2RuntimeActivationPolicy="true">
    <supportedRuntime version="v4.0" sku=".NETFramework,Version=v4.8" />
  </startup>
  <runtime>
    <loadFromRemoteSources enabled="true" />
  </runtime>
</configuration>
"""


def _program_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(HOST)


def _boot_log():
    candidates = (
        os.path.join(_program_dir(), "logs", "boot.log"),
        os.path.join(os.environ.get("TEMP") or os.path.expanduser("~"), "DroidExtend-boot.log"),
    )
    f = None
    path = ""
    for path in candidates:
        try:
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            f = open(path, "w", encoding="utf-8", buffering=1)
            break
        except (OSError, PermissionError):
            f = None
    if f is None:
        return None
    try:
        f.write("DroidExtend boot: %s\nboot log: %s\n" % (sys.executable, path))
        f.flush()
    except Exception:
        return None
    try:
        os.dup2(f.fileno(), 1)
        os.dup2(f.fileno(), 2)
    except Exception:
        pass
    sys.stdout = sys.stderr = f

    def hook(kind, value, tb):
        import traceback
        f.write("".join(traceback.format_exception(kind, value, tb)))
        f.flush()
        raise SystemExit(1)

    sys.excepthook = hook
    return f


def _trace(msg):
    if _BOOT is not None:
        try:
            _BOOT.write("%s\n" % (msg,))
        except Exception:
            pass


def _short_path(path):
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
        if 0 < n < len(buf) and buf.value and " " not in buf.value:
            return buf.value
    except Exception:
        pass
    return ""


def _no_space_dir():
    """Return a writable directory whose real path contains no spaces."""
    local = os.path.join(_program_dir(), "_runtime", "clr")
    if " " not in local:
        try:
            os.makedirs(local, exist_ok=True)
            return local
        except (OSError, PermissionError):
            pass
    for key in ("LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "TEMP"):
        base = os.environ.get(key)
        if base and " " not in base:
            folder = os.path.join(base, "DroidExtend", "clr")
            try:
                os.makedirs(folder, exist_ok=True)
                return folder
            except OSError:
                continue
    try:
        os.makedirs(local, exist_ok=True)
        return _short_path(local)
    except OSError:
        return ""


def _clr_assembly_dir(pythonnet_path):
    folder = os.path.dirname(os.path.abspath(pythonnet_path))
    dll = os.path.join(folder, "runtime", "Python.Runtime.dll")
    if " " not in folder or not os.path.isfile(dll):
        return folder
    target = _no_space_dir()
    if not target:
        return folder
    try:
        dst = os.path.join(target, "runtime")
        os.makedirs(dst, exist_ok=True)
        dst_dll = os.path.join(dst, "Python.Runtime.dll")
        if (not os.path.isfile(dst_dll)
                or os.path.getsize(dst_dll) != os.path.getsize(dll)
                or int(os.path.getmtime(dst_dll)) != int(os.path.getmtime(dll))):
            shutil.copy2(dll, dst_dll)
        _trace("clr copy: %s" % dst_dll)
        return target
    except Exception as exc:
        _trace("clr copy failed %r" % (exc,))
        return folder


def _fix_webview_dlls():
    try:
        from webview import util as _util
    except Exception:
        return
    lib = os.path.join(os.path.dirname(os.path.abspath(_util.__file__)), "lib")
    if " " not in lib or not os.path.isdir(lib):
        return
    target = _no_space_dir()
    if not target:
        return
    dst = os.path.join(target, "webview-lib")
    try:
        src_core = os.path.join(lib, "Microsoft.Web.WebView2.Core.dll")
        dst_core = os.path.join(dst, "Microsoft.Web.WebView2.Core.dll")
        stale = (not os.path.isfile(dst_core)
                 or (os.path.isfile(src_core) and (
                     os.path.getsize(dst_core) != os.path.getsize(src_core)
                     or int(os.path.getmtime(dst_core)) != int(os.path.getmtime(src_core)))))
        if stale:
            if os.path.isdir(dst):
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(lib, dst)
        _trace("webview lib: %s" % dst)
    except Exception as exc:
        _trace("webview lib failed %r" % (exc,))
        return

    def _path(name):
        for cand in (os.path.join(dst, name),
                     os.path.join(dst, "runtimes", name, "native")):
            if os.path.exists(cand):
                return cand
        return os.path.join(lib, name)

    _util.interop_dll_path = _path


def _clr_config(home):
    path = os.path.join(home, "DroidExtend.exe.config")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(_CLR_CONFIG)
        if " " not in path:
            return path
    except Exception as exc:
        _trace("clr config failed %r" % (exc,))
    return None


def _load_clr():
    try:
        import pythonnet
    except Exception:
        return
    try:
        home = _clr_assembly_dir(pythonnet.__file__)
        pythonnet.__file__ = os.path.join(home, "__init__.py")
        config = _clr_config(home)
        if config:
            pythonnet.load("netfx", config_file=config)
        else:
            pythonnet.load()
        _trace("clr ok")
    except Exception as exc:
        _trace("clr fail %r" % (exc,))
        ctypes.windll.user32.MessageBoxW(
            None,
            "无法初始化 .NET 运行时，界面起不来。\n\n%r\n\n"
            "请把程序放到不含空格的目录，或安装 .NET Framework 4.8。" % (exc,),
            TITLE, 0x10)
        raise SystemExit(1)


def _webview2_installed():
    """Check registry and standard EdgeWebView folders for the Evergreen runtime."""
    try:
        import winreg
        roots = (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\\" + _WEBV2_CLIENT),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\\" + _WEBV2_CLIENT),
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients\\" + _WEBV2_CLIENT),
        )
        for root, path in roots:
            try:
                with winreg.OpenKey(root, path) as k:
                    pv, _ = winreg.QueryValueEx(k, "pv")
                if pv and pv != "0.0.0.0":
                    return True
            except OSError:
                continue
    except Exception:
        return True

    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if not base:
            continue
        app = os.path.join(base, "Microsoft", "EdgeWebView", "Application")
        if os.path.isdir(app):
            return True
    return False


def _need_webview2():
    msg = ("这台机器上没有 Microsoft Edge WebView2 运行时，界面起不来。\n\n"
           "Win11 一般自带；Win10 需要装一次（很小，一次就好）。\n\n"
           "点「确定」打开微软的下载页。")
    _trace("webview2 missing")
    try:
        if ctypes.windll.user32.MessageBoxW(None, msg, TITLE, 0x01) == 1:
            os.startfile(WEBVIEW2_URL)
    except Exception:
        pass
    raise SystemExit(1)


def _web_dir():
    here = [os.path.join(HERE, "web")]
    frozen = [os.path.join(getattr(sys, "_MEIPASS", ""), "web"),
              os.path.join(os.path.dirname(sys.executable), "web")]
    for cand in (frozen if getattr(sys, "frozen", False) else []) + here:
        if os.path.isfile(os.path.join(cand, "index.html")):
            return cand
    return here[0]


def _no_windowed_game_opt():
    if not getattr(sys, "frozen", False):
        return
    try:
        import winreg
        k = winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\DirectX\UserGpuPreferences",
            0, winreg.KEY_READ | winreg.KEY_WRITE)
    except Exception:
        return
    try:
        exe = os.path.abspath(sys.executable)
        try:
            have, _ = winreg.QueryValueEx(k, exe)
        except OSError:
            have = ""
        have = str(have or "")
        if "SwapEffectUpgradeEnable=0" in have:
            return
        name = "SwapEffectUpgradeEnable="
        if name in have:
            i = have.index(name)
            j = have.find(";", i)
            new = have[:i] + "SwapEffectUpgradeEnable=0" + (have[j:] if j >= 0 else "")
        else:
            tail = "" if (not have or have.endswith(";")) else ";"
            new = have + tail + "SwapEffectUpgradeEnable=0;"
        winreg.SetValueEx(k, exe, 0, winreg.REG_SZ, new)
    except OSError:
        pass
    finally:
        k.Close()


def _scale():
    try:
        u32 = ctypes.WinDLL("user32")
        gdi = ctypes.WinDLL("gdi32")
        hdc = u32.GetDC(0)
        dpi = gdi.GetDeviceCaps(hdc, 88)
        u32.ReleaseDC(0, hdc)
        if 72 <= dpi <= 480:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def _geometry(settings, scale):
    try:
        spec = str(settings.get("window") or "")
        if "x" in spec and "+" in spec:
            size, rest = spec.split("+", 1)
            w, h = [int(v) for v in size.split("x")]
            x, y = [int(v) for v in rest.split("+")]
            if 400 <= w <= 8000 and 300 <= h <= 6000:
                return (x, y, w, h, True)
    except Exception:
        pass
    return (None, None, int(DESIGN_W * scale), int(DESIGN_H * scale), False)


def _clamp_to_work_area(fx, x, y, w, h):
    wa_l, wa_t, wa_r, wa_b = fx.work_area(x + w // 2, y + h // 2)
    wa_w, wa_h = max(400, wa_r - wa_l), max(300, wa_b - wa_t)
    w = min(w, wa_w)
    h = min(h, wa_h)
    x = max(wa_l, min(x, wa_r - w))
    y = max(wa_t, min(y, wa_b - h))
    return x, y, w, h


def _frame_pad(hwnd):
    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
    r, c = RECT(), RECT()
    u32 = ctypes.WinDLL("user32")
    u32.GetWindowRect(hwnd, ctypes.byref(r))
    u32.GetClientRect(hwnd, ctypes.byref(c))
    return ((r.right - r.left) - c.right, (r.bottom - r.top) - c.bottom)


def _logical(px_size, scale):
    return max(1, int(round(px_size / (scale or 1.0))))


def _webview_storage_dir():
    folder = os.path.join(_program_dir(), "_runtime", "webview2")
    try:
        os.makedirs(folder, exist_ok=True)
        if os.access(folder, os.W_OK):
            return folder
    except (OSError, PermissionError) as exc:
        _trace("webview data dir failed %r" % (exc,))
    return None


def _push_maxed(window, maxed):
    try:
        window.evaluate_js("window.setMaxed && window.setMaxed(%s)"
                           % ("true" if maxed else "false"))
    except Exception:
        pass


def main():
    global _BOOT
    import window as fx

    fx.dpi_aware()

    # Repair shortcut runs without mutex, CLR, or WebView2.
    if "--fix-display" in sys.argv:
        import repair
        sys.exit(repair.fix_display())

    # Check single-instance FIRST so a second launch exits instantly without
    # truncating the running instance's boot.log or loading .NET / WebView2.
    if not fx.single_instance():
        fx.activate_existing(TITLE)
        return

    _BOOT = _boot_log()
    _no_windowed_game_opt()
    if not _webview2_installed():
        _need_webview2()

    _load_clr()
    try:
        import webview
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(
            None,
            "缺少 pywebview，界面起不来。请先装一次：\n\n    pip install pywebview\n\n(%s)" % exc,
            TITLE, 0x10)
        raise SystemExit(1)

    _fix_webview_dlls()
    import core as core_mod
    from bridge import Bridge

    minimized = "--minimized" in sys.argv
    autostream = "--stream" in sys.argv
    scale = _scale()
    core = core_mod.Core()
    bridge = Bridge(core)

    x, y, w, h, saved_rect = _geometry(core.settings, scale)
    lw, lh = _logical(w, scale), _logical(h, scale)
    url = "file:///" + os.path.join(_web_dir(), "index.html").replace("\\", "/")
    dark_init = fx.resolve_dark(core.settings.get("theme", "auto"))

    window = webview.create_window(
        TITLE, url=url,
        width=lw, height=lh,
        min_size=(MIN_W, MIN_H),
        frameless=True,
        easy_drag=False,
        background_color="#111418" if dark_init else "#F6F8FB",
        hidden=True,
        js_api=bridge,
    )

    def _hook_caption_until_ready(win):
        for delay in (0.0, 0.15, 0.4, 0.8, 1.5, 3.0, 5.0):
            if delay:
                time.sleep(delay)
            if bridge._quitting:
                return
            try:
                if win.hook_caption():
                    return
            except Exception:
                return

    def after_start(win_obj):
        bridge._view = win_obj
        hwnd = 0
        pid = os.getpid()
        for _ in range(200):
            hwnd = fx.find_hwnd(TITLE, pid)
            if hwnd:
                break
            time.sleep(0.05)

        win = None
        if hwnd:
            win = fx.Win(hwnd, scale, on_state=lambda m: _push_maxed(win_obj, m))
            bridge._win = win
            win.on_shutdown = core.prepare_power_off
            win.on_theme_change = bridge.theme_frame
            dark = fx.resolve_dark(core.settings.get("theme", "auto"))
            win.dark_frame(dark)
            win.set_caption(TITLE, "安卓拓展屏", "v" + (core.version or ""))
            win.set_caption_theme(dark)
            win.frame_colors(fx.FRAME_BG_DARK if dark else fx.FRAME_BG_LIGHT,
                             fx.FRAME_LINE_DARK if dark else fx.FRAME_LINE_LIGHT)
            threading.Thread(target=_hook_caption_until_ready, args=(win,),
                             name="dx-caption", daemon=True).start()

            fw, fh = w, h
            if not saved_rect:
                pad_w, pad_h = _frame_pad(hwnd)
                fw, fh = fw + pad_w, fh + pad_h
            nx, ny = x, y
            if nx is None or ny is None:
                wa = fx.work_area(0, 0)
                nx = wa[0] + (wa[2] - wa[0] - fw) // 2
                ny = wa[1] + (wa[3] - wa[1] - fh) // 2
            nx, ny, fw, fh = _clamp_to_work_area(fx, nx, ny, fw, fh)
            win.set_rect(nx, ny, fw, fh)
            _push_maxed(win_obj, win.is_zoomed())

        if not minimized:
            shown = False
            if win is not None:
                try:
                    win.show()
                    shown = True
                except Exception:
                    shown = False
            if not shown:
                try:
                    win_obj.show()
                except Exception:
                    pass

        try:
            win_obj.events.closing += bridge.on_closing
        except Exception:
            pass
        core.on_quit = bridge.quit_app
        if bridge.start_tray():
            core.log("托盘图标已就绪，关掉窗口会收进那里。")
        else:
            core.log("托盘图标没能显示，关闭窗口时只会最小化到任务栏。")
        core.log("界面已就绪")
        if minimized:
            threading.Timer(1.5, bridge.hide_to_tray).start()
        if autostream:
            core.auto_stream()

    _trace("window created, starting event loop")
    try:
        webview.start(after_start, window, gui="edgechromium",
                      storage_path=_webview_storage_dir())
        bridge.ensure_shutdown()
    except Exception as exc:
        _trace("start failed %r" % (exc,))
        bridge.ensure_shutdown()
        ctypes.windll.user32.MessageBoxW(
            None,
            "界面没能启动：\n\n%r\n\n如果反复出现，装一次 Microsoft Edge WebView2 运行时再试：\n%s"
            % (exc, WEBVIEW2_URL),
            TITLE, 0x10)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
