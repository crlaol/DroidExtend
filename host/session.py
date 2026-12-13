"""One streaming session: display -> capture -> encode -> USB -> phone."""
import os
import threading
import time

import apkver
import capture as cap_mod
import cursor_learn
import i18n
import win_display as wd
from capture import Capture
from paths import apk_path
from server import HOST_PORT, StreamServer
from touch import APP_GONE, INPUT_PORT, SCREEN_OFF, SCREEN_ON, TouchServer

DEFAULTS = {
    "width": 1920,
    "height": 1080,
    "hz": 60,
    "fps": 60,
    "bitrate_mbps": 40,
    "rate_control": "vbr",
    "quality": 20,
    "encoder": "h264_nvenc",
    "preset": "p4",
    "backend": "auto",
    "draw_mouse": True,
    "spatial_aq": True,
    "gop": 0,
    "mode": "extend",
    "position": "right",
    "pos_x": 0,
    "pos_y": 0,
    "monitor": "",
    "install_apk": True,
    "reinstall_apk": False,
    "auto_launch": True,
    "touch": True,
    "match_phone": True,
}

DISP_CHANGE = {
    0: "SUCCESSFUL", 1: "RESTART", -1: "FAILED", -2: "BADMODE",
    -3: "NOTUPDATED", -4: "BADFLAGS", -5: "BADDUALVIEW", -6: "BADMODE",
}

_NOTE_NAMES = {
    "h264_nvenc": "NVENC", "hevc_nvenc": "NVENC HEVC", "av1_nvenc": "NVENC AV1",
    "h264_amf": "AMF", "hevc_amf": "AMF HEVC", "av1_amf": "AMF AV1",
    "h264_qsv": "QSV", "hevc_qsv": "QSV HEVC", "av1_qsv": "QSV AV1",
    "libx264": "x264", "libx265": "x265 HEVC", "libsvtav1": "SVT-AV1",
}

_NOTICE_MAP = {SCREEN_OFF: "off", SCREEN_ON: "on", APP_GONE: "gone"}


class VddMissing(RuntimeError):
    pass


def _wrap_log(fn):
    if fn is None:
        return lambda m, tag=None: None

    def _call(m, tag=None):
        try:
            return fn(m) if tag is None else fn(m, tag)
        except TypeError:
            return fn(m)

    return _call


class Session:
    CAPTURE_BOOT_WAIT = 6.0
    HELLO_GRACE = 2.5
    STALL_LIMIT = 3.0
    RECOVER_WAIT = 4.0
    STATS_EVERY = 10.0
    STATS_QUIET = 12.0
    STATS_LATE = 20.0
    LINK_RETRY = 2.0
    LINK_RETRY_BACK = 6.0
    LINK_FIRST_GRACE = 3.0

    def __init__(self, log=None, on_notice=None):
        self.log = _wrap_log(log)
        self.on_notice = on_notice
        self.cfg = dict(DEFAULTS)
        self.adb = None
        self.serial = None
        self.server = None
        self.capture = None
        self.touch = None
        self.target = None
        self.rect = None
        self._pump = None
        self._stop = threading.Event()
        self._capture_lock = threading.Lock()
        self._display_applied = None
        self._vdd_ready_name = None
        self._display_used = False
        self._prev_mode = None
        self.gpu_cb = None
        self.ask_install = None
        self._link_busy = False
        self._idr_log_at = 0.0
        self._reset_stream_state()

    def _reset_stream_state(self):
        now = time.monotonic()
        self.stats = {"fps": 0.0, "mbps": 0.0, "dropped": 0, "sent": 0}
        self._last = now
        self._last_frames = 0
        self._last_bytes = 0
        self._last_stat_log = 0.0
        self._stat_seen = None
        self._orientation_hinted = None
        self._last_recover = 0.0
        self._recover_tries = 0
        self.fatal = None
        self._capture_cfg = None
        self._stream_fps = 0
        self._stream_t0 = now
        self._last_boot_try = 0.0
        self._last_cfg_check = 0.0
        self._ever_client = False
        self._link_gone_at = 0.0
        self._link_said = False
        self._link_retry_at = 0.0
        self._link_back = False

    # ------------------------------------------------------------------ state
    @property
    def running(self):
        return self.server is not None and not self.fatal

    def describe(self):
        r = self.rect or {}
        return "%s  %dx%d@%d  %s" % (
            self.cfg["mode"], r.get("width", 0), r.get("height", 0),
            self._stream_fps or self.cfg.get("fps", 0), self.target or "-")

    # ------------------------------------------------------------- 1. display
    def _position_for(self, primary, w, h):
        pos = self.cfg.get("position", "right")
        if pos == "custom":
            try:
                return int(self.cfg.get("pos_x", 0)), int(self.cfg.get("pos_y", 0))
            except (TypeError, ValueError):
                return primary["right"], primary["top"]
        if pos == "left":
            return primary["left"] - w, primary["top"]
        if pos == "above":
            return primary["left"], primary["top"] - h
        if pos == "below":
            return primary["left"], primary["bottom"]
        return primary["right"], primary["top"]

    def _match_phone(self, name, w, h, hz):
        try:
            if self.adb is None:
                self.find_device()
            size = self.adb.physical_size(self.serial) if self.adb else None
        except Exception as e:
            self.log("  读手机分辨率失败: %s" % e)
            size = None
        if not size:
            self.log("  读不到手机分辨率，按 %dx%d 处理" % (w, h))
            return w, h, hz

        portrait = None
        try:
            if self.adb is not None:
                portrait = self.adb.screen_portrait(self.serial)
        except Exception as e:
            self.log("  读手机方向失败: %s" % e)
        pw, ph = (min(size), max(size)) if portrait is True else (max(size), min(size))
        self.log("  手机分辨率 %dx%d（%s）" % (
            pw, ph, "竖屏" if portrait else ("横屏" if portrait is False else "方向未知，按横屏处理")))

        best = wd.best_mode(name, pw, ph, hz)
        if not best:
            self.log("  驱动模式表读不到，按 %dx%d 处理" % (w, h))
            return w, h, hz
        bw, bh, bhz, exact = best
        if exact:
            self.log("  虚拟屏按手机分辨率 %dx%d@%d 撑满" % (bw, bh, bhz))
            return bw, bh, bhz
        self.log("  驱动模式表里还没有 %dx%d，先加进去再重启一次驱动" % (pw, ph))
        return pw, ph, hz

    def _vdd_off_mode(self):
        return (self.cfg.get("vdd_off_mode") or "deep").lower()

    def _ensure_vdd_on(self):
        import vdd as vd
        if vd.device_enabled() is not False:
            return
        if self._vdd_off_mode() != "deep":
            self.log(i18n.t(
                "虚拟屏的设备节点现在是被禁用的（以前用过「彻底关闭」），先把它打开…",
                "The virtual display's device node is currently disabled; switching it back on..."))
        else:
            self.log(i18n.t(
                "虚拟屏上次是彻底关掉的（设备节点被禁用），先把它打开…",
                "The virtual display was switched off completely last time; switching it back on..."))
        ok, text = vd.set_enabled(True, log=self.log)
        if not ok:
            if text:
                self.log("  " + str(text)[:400])
            raise RuntimeError(i18n.t(
                "虚拟屏没能打开（这一步要管理员权限）。可以在设置里重试，或将退出模式改为「只移出桌面」。",
                "The virtual display could not be switched on (needs administrator rights)."))

    def _name_foreign(self, foreign):
        if not foreign:
            return
        labels = " / ".join(
            "%s (%s)" % (x.get("desc") or "?", x.get("name") or "?") for x in foreign)
        self.log("  这台机器上还有别的虚拟显示适配器：%s（不是本程序的屏，已忽略）" % labels)

    def _shut_vdd_down(self):
        import vdd as vd
        if self._vdd_off_mode() != "deep" or vd.device_enabled() is not True:
            return
        self.log(i18n.t("按设置把虚拟屏彻底关掉（禁用设备节点）…",
                        "shutting the virtual display down completely (disabling device node)..."))
        ok, text = vd.set_enabled(False, log=self.log)
        if ok:
            self._vdd_ready_name = None
            self.log(i18n.t("  虚拟屏已彻底关闭：下次开机不会有这块屏，远程软件也看不到它",
                            "  the virtual display is gone: it will not come back at boot"))
        else:
            self.log(i18n.t("  没能彻底关掉（%s）。它现在只是不在桌面上，下次开机还会回来。",
                            "  could not shut it down completely (%s).")
                     % (str(text)[:200] if text else i18n.t("未知原因", "unknown reason")))

    def apply_display(self):
        import vdd as vd
        if self.cfg["mode"] == "mirror":
            mons = wd.live_monitors()
            if not mons:
                raise RuntimeError(i18n.t("找不到任何活动的显示器", "No active monitor was found"))
            want = self.cfg.get("monitor")
            mon = next((m for m in mons if m["name"] == want), None)
            if mon is None:
                mon = next((m for m in mons if m["primary"]), mons[0])
            self.target = mon["name"]
            self.rect = dict(mon)
            self._display_applied = None
            self.log("镜像模式：采集 %s (%s) %dx%d" % (
                mon["name"], mon["monitor"] or mon["desc"], mon["width"], mon["height"]))
            return self.rect

        baseline = wd.active_target_keys(exclude_vdd=True)
        prev = self._display_applied
        try:
            adapter = vd.find_vdd_adapter()
        except Exception:
            adapter = None
        known = prev or self._vdd_ready_name
        fast = bool(adapter is not None and known and adapter.get("name") == known)
        if fast:
            st = {"state": "ready", "adapter": adapter}
        else:
            self._ensure_vdd_on()
            st = vd.status()
            if st["state"] != "ready":
                self._name_foreign(st.get("foreign"))
                raise VddMissing(vd.summary_line(st))

        a = st["adapter"]
        name = a["name"]
        self.log("虚拟显示器: %s (%s)%s" % (name, a["desc"], "（驱动还开着）" if fast else ""))
        self._display_applied = name
        self._vdd_ready_name = name
        self._display_used = True

        w, h, hz = int(self.cfg["width"]), int(self.cfg["height"]), int(self.cfg["hz"])
        if self.cfg.get("match_phone", True):
            w, h, hz = self._match_phone(name, w, h, hz)
        name, w, h, hz, note = self._fit_size(name, w, h, hz)
        if note:
            self.log("  " + note)

        pm = wd.current_mode(name)
        if pm:
            self._prev_mode = dict(pm)

        name = self._put_on_desktop(name, w, h, hz, keep_targets=baseline)
        mons = wd.live_monitors()
        primary = next((m for m in mons if m["primary"]), mons[0] if mons else None)
        if primary is None:
            raise RuntimeError(i18n.t("找不到主显示器", "No primary monitor was found"))
        x, y = self._position_for(primary, w, h)
        self._set_mode_retry(name, w, h, hz, x, y)
        pruned = wd.prune_unexpected(baseline, allow_device=name)
        if pruned:
            self.log(i18n.t("  已关闭系统自动点亮的额外显示器：%s",
                            "  turned back off extra display(s) woken by Windows: %s")
                     % ", ".join(pruned))

        rect = wd.desktop_rect(name)
        if not rect:
            raise RuntimeError(i18n.t("虚拟显示器设置后仍然不可用",
                                      "The virtual display is still unusable after being configured"))
        if rect["width"] != w or rect["height"] != h:
            self.log("  实际模式 %dx%d@%d（请求 %dx%d@%d）" % (
                rect["width"], rect["height"], rect["hz"], w, h, hz))
        self.target = name
        self.rect = rect
        self.log("拓展屏就绪: %s -> %dx%d@%d at (%d,%d)" % (
            name, rect["width"], rect["height"], rect["hz"], rect["left"], rect["top"]))
        if self.cfg.get("mode") != "mirror":
            self.log("  手机上是桌面 (%d,%d) 往右 %d 像素那块屏；把窗口拖过去就看得见"
                     % (rect["left"], rect["top"], rect["width"]))
        return rect

    def _vdd_live_name(self, fallback):
        import vdd as vd
        try:
            name = vd.live_name()
            if name:
                return name
        except Exception:
            pass
        return fallback

    def _put_on_desktop(self, name, w, h, hz, keep_targets=None):
        import vdd as vd

        def _ready(dev):
            return bool(wd.desktop_rect(dev)) and not wd.unexpected_active_targets(
                keep_targets, allow_device=dev)

        def rounds(count):
            nonlocal name
            for attempt in range(count):
                live = self._vdd_live_name(name)
                if live != name:
                    self.log("  显示号变了：%s -> %s" % (name, live))
                    name = live
                    self._display_applied = live
                    self._vdd_ready_name = live
                if _ready(name):
                    return True
                rc = wd.attach(name, True, prefer=(w, h, hz), keep_targets=keep_targets)
                self.log("  激活显示器 attach rc=%s%s" % (
                    rc, "" if attempt == 0 else " (重试 %d)" % attempt))
                for _ in range(6):
                    time.sleep(0.15)
                    if _ready(name):
                        return True
            return bool(wd.desktop_rect(name))

        if rounds(4):
            return name

        self.log(i18n.t("  多次激活虚拟屏都没把它放上桌面，重启一次虚拟屏的设备节点再试",
                        "  restarting the virtual display's device node once and trying again"))
        ok, _text = vd.restart_device(log=self.log)
        fresh = vd.wait_adapter(25.0) if ok else None
        if fresh and fresh.get("name"):
            if fresh["name"] != name:
                self.log("  显示号变了：%s -> %s" % (name, fresh["name"]))
            name = fresh["name"]
            self._display_applied = name
            self._vdd_ready_name = name
            if rounds(3):
                self.log(i18n.t("  重启驱动之后它上桌面了",
                                "  it reached the desktop after the driver restart"))
                return name

        self._log_activation_trouble(name)
        raise RuntimeError(i18n.t(
            "虚拟显示器 %s 无法激活：多次重试和重启驱动都试过了，Windows 仍然不肯把它放上桌面。\n\n"
            "请在设置 → 设备 里点「安装 / 修复驱动」重装一次，或者重启电脑后再试。",
            "Virtual display %s could not be activated. Reinstall the driver in Settings -> Devices or reboot."
        ) % name)

    def _log_activation_trouble(self, name):
        import vdd as vd
        state = enabled = None
        adapter = None
        try:
            st = vd.status()
            state, enabled, adapter = st.get("state"), st.get("enabled"), st.get("adapter")
        except Exception:
            pass
        monitors = len((adapter or {}).get("modes") or ())
        try:
            modes = len(wd.available_modes(name))
        except Exception:
            modes = -1
        try:
            paths = len(wd.active_paths())
        except Exception:
            paths = -1
        self.log(i18n.t(
            "  诊断：驱动状态 %s，设备节点%s，适配器%s，显示器 %d 个，可用模式 %d 个，桌面上 %d 条路径",
            "  diagnosis: driver state %s, device node %s, adapter %s, %d monitor(s), %d usable mode(s), %d path(s)")
            % (state,
               i18n.t("开着", "on") if enabled else i18n.t("关着", "off"),
               i18n.t("在", "present") if adapter else i18n.t("不见了", "missing"),
               monitors, modes, paths))

    def _set_mode_retry(self, name, w, h, hz, x, y, attempts=4):
        def _matches(r):
            return (r and r["width"] == w and r["height"] == h
                    and (not hz or int(r.get("hz") or 0) == int(hz))
                    and r["left"] == x and r["top"] == y)

        if _matches(wd.desktop_rect(name)):
            self.log("  模式与位置都没变，跳过 ChangeDisplaySettingsEx")
            return 0
        rc = None
        for attempt in range(attempts):
            try:
                rc = wd.set_mode(name, w, h, hz, x, y)
            except OSError as e:
                rc = "OSError: %s" % e
            self.log("  ChangeDisplaySettingsEx -> %s%s" % (
                DISP_CHANGE.get(rc, rc), "" if attempt == 0 else " (重试 %d)" % attempt))
            if rc == -2:
                return rc
            # Poll briefly for Windows to commit the mode instead of sleeping blindly.
            end = time.monotonic() + (0.8 if rc == 0 else 1.2)
            while time.monotonic() < end:
                time.sleep(0.15)
                if _matches(wd.desktop_rect(name)):
                    return rc
            r = wd.desktop_rect(name)
            if r and r["width"] == w and r["height"] == h and r["left"] == x and r["top"] == y:
                return rc
        return rc

    def _resolve_mode(self, name, w, h, hz):
        import vdd as vd
        modes = wd.available_modes(name)
        if not modes or (w, h, hz) in modes:
            return w, h, hz, None, True, None

        rates = sorted({m[2] for m in modes if m[0] == w and m[1] == h})
        if rates:
            best = min(rates, key=lambda r: abs(r - hz))
            return w, h, best, i18n.t(
                "%dx%d 没有 %d Hz，改用 %d Hz" % (w, h, hz, best),
                "%dx%d does not offer %d Hz; using %d Hz" % (w, h, hz, best)), True, None

        sizes = sorted({(m[0], m[1]) for m in modes})
        near = (", " if i18n.en() else "、").join("%dx%d" % s for s in sizes[:8])
        try:
            added = vd.add_resolution(w, h, hz)
        except Exception:
            added = None
        if added:
            return w, h, hz, i18n.t(
                "驱动模式表里原本没有 %dx%d，已经写进去了。现在这张表里有：%s" % (w, h, near),
                "Added %dx%d to the driver mode table. Available now: %s" % (w, h, near)), False, True
        if added is False:
            return w, h, hz, i18n.t(
                "驱动还没读过 %dx%d（文件里已有，需重启设备）。现在能用的：%s" % (w, h, near),
                "The driver has not read %dx%d yet. Available now: %s" % (w, h, near)), False, False
        return w, h, hz, i18n.t(
            "驱动给不出 %dx%d（模式表里没有，也没能写进去）。现在能用的：%s" % (w, h, near),
            "The driver cannot offer %dx%d. Available now: %s" % (w, h, near)), False, None

    def _fit_size(self, name, w, h, hz):
        import vdd as vd
        w, h, hz, note, usable, added = self._resolve_mode(name, w, h, hz)
        if usable or added is None:
            return name, w, h, hz, note

        self.log(i18n.t("  重启一次驱动，让它读到刚写进模式表的 %dx%d（约 4–7 秒，不会弹窗）" % (w, h),
                        "  restarting the driver once to pick up %dx%d" % (w, h)))
        ok, new = vd.reload_modes((w, h), log=self.log)
        if not ok or not new:
            self.log(i18n.t("  驱动没能重启成功，先用这张模式表里有的尺寸",
                            "  the driver did not come back; using an existing mode"))
            fb = wd.best_mode(name, w, h, hz)
            return (name, fb[0], fb[1], fb[2], note) if fb else (name, w, h, hz, note)
        self._display_applied = new
        self._vdd_ready_name = new
        w2, h2, hz2, note2, usable2, _added = self._resolve_mode(new, w, h, hz)
        if usable2:
            return new, w2, h2, hz2, note2
        self.log(i18n.t("  驱动重启后还是给不出 %dx%d", "  the driver still cannot offer %dx%d") % (w, h))
        fb = wd.best_mode(new, w, h, hz)
        return (new, fb[0], fb[1], fb[2], note2) if fb else (new, w2, h2, hz2, note2)

    def retarget(self):
        if not self.running or not self._display_applied:
            return False
        name = self._display_applied
        mons = wd.live_monitors()
        primary = next((m for m in mons if m["primary"]), mons[0] if mons else None)
        if primary is None:
            return False

        w, h, hz = int(self.cfg["width"]), int(self.cfg["height"]), int(self.cfg["hz"])
        if self.cfg.get("match_phone", True):
            w, h, hz = self._match_phone(name, w, h, hz)
        w, h, hz, note, usable, added = self._resolve_mode(name, w, h, hz)
        if note:
            self.log("  " + note)
        if not usable:
            if added is not None:
                self.log(i18n.t(
                    "显示模式未更改：驱动还没读过这个尺寸。点「停止」再「开始投屏」会自动加载。",
                    "Display mode unchanged: stop and start casting again to load this size."))
            else:
                self.log("显示模式未更改")
            return False

        x, y = self._position_for(primary, w, h)
        cur = wd.desktop_rect(name) or {}
        if (cur.get("width") == w and cur.get("height") == h
                and cur.get("hz") == hz and cur.get("left") == x and cur.get("top") == y):
            self.log("显示模式没变，无需切换")
            return False

        self.log("切换虚拟屏到 %dx%d@%d 位置 (%d,%d)…" % (w, h, hz, x, y))
        self._set_mode_retry(name, w, h, hz, x, y)
        got = wd.desktop_rect(name)
        if got:
            self.log("  现在实际是 %dx%d@%d at (%d,%d)" % (
                got["width"], got["height"], got["hz"], got["left"], got["top"]))
        if not got or got["width"] != w or got["height"] != h:
            self.log("切换没有生效，保持原来的显示模式（画面不重启）")
            return False
        self._recover_capture("显示模式已更改")
        return True

    # -------------------------------------------------------------- 2. device
    def probe_device(self):
        from adb import Adb
        try:
            if self.adb is None:
                self.adb = Adb()
            rows = self.adb.devices()
        except Exception as e:
            return None, i18n.t("adb 没有应答：%s", "adb did not answer: %s") % e
        ready = [r for r in rows if r["state"] == "device"]
        if ready:
            self.serial = ready[0]["serial"]
            return ready[0], None
        if not rows:
            return None, i18n.t("数据线上没有设备（也可能 USB 调试没打开）",
                                "there is no device on the cable (or USB debugging is off)")
        if any(r["state"] == "unauthorized" for r in rows):
            return None, i18n.t("手机还没授权这台电脑，在手机上点「允许」",
                                "the phone has not authorised this PC yet -- tap Allow on the phone")
        states = ", ".join("%s=%s" % (r["serial"], r["state"]) for r in rows)
        return None, i18n.t("设备状态不对：%s", "the device is in the wrong state: %s") % states

    def find_device(self):
        from adb import Adb
        if self.adb is None:
            self.adb = Adb()
        rows = self.adb.devices()
        ready = [r for r in rows if r["state"] == "device"]
        if not ready:
            states = ", ".join("%s=%s" % (r["serial"], r["state"]) for r in rows) or "无"
            raise RuntimeError(i18n.t("没有可用的安卓设备（adb devices: %s）",
                                      "No usable Android device (adb devices: %s)") % states)
        self.serial = ready[0]["serial"]
        self.log("设备: %s" % ready[0]["label"])
        return ready[0]

    def prepare_device(self, port=HOST_PORT):
        if self.adb is None:
            self.find_device()
        s = self.serial
        # Only remove our own reverse ports rather than wiping unrelated adb tunnels.
        self.adb.reverse_remove(s, port)
        self.adb.reverse_remove(s, INPUT_PORT)

        rc, out = self.adb.reverse(s, port, port)
        self.log("adb reverse tcp:%d -> tcp:%d  (rc=%s)" % (port, port, rc))
        if rc != 0:
            self.log("  reverse 失败: " + out.strip(), "err")
            raise RuntimeError(i18n.t("建立视频端口转发失败：%s",
                                      "Failed to set up video port forward: %s") % out.strip())

        rc2, out2 = self.adb.reverse(s, INPUT_PORT, INPUT_PORT)
        self.log("adb reverse tcp:%d -> tcp:%d  (rc=%s)" % (INPUT_PORT, INPUT_PORT, rc2))
        if rc2 != 0:
            self.log("  触摸通道 reverse 失败: " + out2.strip(), "err")

        self._prepare_apk(s)

        if self.cfg.get("auto_launch"):
            self.adb.force_stop(s)
            time.sleep(0.2)
            rc, _out = self.adb.start_app(s)
            self.log("已启动手机端 App (rc=%s)" % rc)
        return True

    def _prepare_apk(self, s):
        apk = apk_path()
        if not apk or not os.path.exists(apk):
            self.log(i18n.t("找不到随程序附带的 APK（DroidExtend.apk），这次不改手机端",
                            "No DroidExtend.apk next to the program; leaving the phone alone"))
            return
        code, name = apkver.read_apk_version(apk)
        ver = name or "?"
        if self.cfg.get("reinstall_apk"):
            self.log(i18n.t("按设置重新安装 APK（%s）…", "Reinstalling the APK as configured (%s)...") % ver)
            self._install_apk(s, apk)
            return
        # Check version in one adb call; only call pm path if dumpsys gave no version.
        had, had_name = self.adb.installed_version(s)
        if had is None:
            if not self.adb.is_installed(s):
                self.log(i18n.t("手机上没有 App，正在安装 %s（%s）…",
                                "The app is not on the phone; installing %s (%s)...") % (apk, ver))
                self._install_apk(s, apk)
                return
            self.log(i18n.t("APK 已安装：跳过安装（查不到手机上的版本号，勾“每次重新安装 APK”可强制重装）",
                            "APK installed: skipping (could not read phone version)"))
            return
        if not code or code <= had:
            self.log(i18n.t("APK 已是最新（手机 %s / versionCode %d，这里 %s）",
                            "APK up to date (phone %s / versionCode %d, here %s)")
                     % (had_name or "?", had, ver))
            return
        self.log(i18n.t("手机上的 App 是旧的：手机 %s（versionCode %d），这里是 %s（%d）",
                        "The phone's app is older: %s (versionCode %d) on phone, %s (%d) here")
                 % (had_name or "?", had, ver, code))
        yes = False
        if self.ask_install is not None:
            try:
                yes = bool(self.ask_install(had, code, ver))
            except Exception as e:
                self.log(i18n.t("  询问安装时出错: %s", "  Asking about the update failed: %s") % e)
        if not yes:
            self.log(i18n.t("  这次不更新（新旧的界面与协议可能对不上，出问题先更新手机端）",
                            "  Not updating this time"))
            return
        self._install_apk(s, apk)

    def _install_apk(self, s, apk):
        ok, out = self.adb.install(s, apk)
        last = out.strip().splitlines()[-1] if out.strip() else ""
        self.log(i18n.t("  安装%s: %s", "  Install %s: %s")
                 % (i18n.t("成功", "ok") if ok else i18n.t("失败", "failed"), last))
        if ok:
            return True
        from adb import install_hint
        hint = install_hint(out)
        if hint:
            self.log("  " + hint, "err")
        raise RuntimeError(i18n.t("APK 安装失败：%s", "APK install failed: %s")
                           % (hint or out.strip()))

    # -------------------------------------------------------------- 3. stream
    def start_stream(self, port=HOST_PORT):
        # Stop any lingering pump thread from an earlier run before starting a new one.
        old_pump = self._pump
        if old_pump is not None and old_pump.is_alive():
            self._stop.set()
            old_pump.join(timeout=2.0)

        self._reset_stream_state()
        self._learn_cursors()
        self.server = StreamServer(port=port, log=self.log, on_client=self._on_client,
                                   on_keyframe_request=self._request_keyframe)
        self.server.start()
        self.capture = None
        if self.cfg.get("touch", True):
            self.set_touch(True)
        stop_ev = threading.Event()
        self._stop = stop_ev
        self._pump = threading.Thread(target=self._pump_loop, args=(stop_ev,),
                                      name="pump", daemon=True)
        self._pump.start()
        return "waiting for the phone"

    def _learn_cursors(self):
        try:
            cursor_learn.probe(log=self.log)
        except Exception as e:
            self.log("  光标体检出错: %s" % e)

    def _request_keyframe(self):
        cap = self.capture
        if cap is None:
            return
        try:
            if not cap.request_idr():
                return
        except Exception:
            return
        now = time.monotonic()
        if now - self._idr_log_at > 2.0:
            self._idr_log_at = now
            self.log("手机请求关键帧，已让编码器补一帧")

    def _phone_notice(self, code, msg):
        # TouchServer already logs NOTICE_TEXT[code]; forward normalized code to UI.
        norm = _NOTICE_MAP.get(code, code)
        if self.on_notice is not None:
            try:
                self.on_notice(norm, msg)
            except Exception:
                pass

    def _quality_note(self):
        enc = str(self.cfg.get("encoder", ""))
        name = _NOTE_NAMES.get(enc)
        if not name:
            codec = cap_mod.codec_of(enc)
            suffix = {cap_mod.CODEC_HEVC: " HEVC", cap_mod.CODEC_AV1: " AV1"}.get(codec, "")
            name = (enc or "?") + (suffix if suffix.strip() not in enc.upper() else "")
        rc = str(self.cfg.get("rate_control", "vbr")).upper()
        note = "%s %s" % (name, rc)
        if rc == "VBR":
            note += " Q%s" % self.cfg.get("quality", 20)
        note += " · %sMbps" % self.cfg.get("bitrate_mbps", 40)
        cap = self.capture
        if cap is not None and cap.backend_used:
            note += " · " + str(cap.backend_used)
        return note

    def _on_client(self, addr):
        if self._link_gone_at or self._link_back:
            self.log("手机重新连上了，画面继续", "ok")
        self._ever_client = True
        self._link_gone_at = 0.0
        self._link_said = False
        self._link_retry_at = 0.0
        self._link_back = False
        self.log("客户端接入，发送握手")
        fps, _hz = self._wanted_fps()
        self._stream_fps = fps or self.cfg["fps"]
        srv = self.server
        if srv and self.rect:
            srv.send_header(self.rect["width"], self.rect["height"],
                            self._stream_fps, self._quality_note())
        threading.Thread(target=self._ensure_capture, name="capture-boot", daemon=True).start()

    def _orientation_hint(self):
        if not self.cfg.get("match_phone", True) or self.server is None or not self.rect:
            return
        upright = getattr(self.server, "client_portrait", None)
        w = int(self.rect.get("width", 0) or 0)
        h = int(self.rect.get("height", 0) or 0)
        if upright is None or w <= 0 or h <= 0 or upright == (h > w):
            return
        if self._orientation_hinted == upright:
            return
        self._orientation_hinted = upright
        self.log("手机现在是%s，虚拟屏是%s；点「停止」再「开始投屏」就按手机的方向重排"
                 % ("竖屏" if upright else "横屏", "竖屏" if h > w else "横屏"))

    def _wanted_fps(self):
        want = int(self.cfg.get("fps", 60) or 60)
        srv = self.server
        hz = int(getattr(srv, "client_hz", 0) or 0) if srv is not None else 0
        if hz <= 0 or want <= 0:
            return want, hz
        return min(want, hz), hz

    def _ensure_capture(self):
        with self._capture_lock:
            if self._stop.is_set() or not self.rect:
                return
            fps, hz = self._wanted_fps()
            if self.capture is None and hz <= 0 and self.server is not None:
                self._wait_hello(self.HELLO_GRACE)
                if self._stop.is_set():
                    return
                fps, hz = self._wanted_fps()
            if self.capture is not None:
                if fps == self._stream_fps:
                    return
                self.log("编码帧率 %d → %d fps（对齐手机面板 %dHz）" % (self._stream_fps, fps, hz))
                try:
                    self.capture.stop()
                except Exception:
                    pass
                self.capture = None
            elif hz and fps != int(self.cfg.get("fps", 60) or 60):
                self.log("手机面板 %dHz，编码帧率 %d → %d fps（多出来的帧只会积压成卡顿）"
                         % (hz, int(self.cfg.get("fps", 60) or 60), fps))
            cfg = dict(self.cfg)
            cfg["fps"] = fps
            cap = Capture(cfg, self.rect, log=self.log)
            try:
                backend = cap.start()
            except Exception as e:
                self.log("采集启动失败: %s" % e)
                return
            if self._stop.is_set():
                cap.stop()
                return
            self.capture = cap
            self._capture_cfg = cfg
            self._stream_fps = fps
            self.log("编码器 %s / 采集 %s" % (cfg["encoder"], backend))
            self._log_gpu(cap)

    def _log_gpu(self, cap):
        adapter = getattr(cap, "dda_adapter", None)
        enc = str(self.cfg.get("encoder", ""))
        if "nvenc" in enc:
            enc_txt = i18n.t("NVIDIA 显卡的 NVENC", "NVIDIA GPU (NVENC)")
        elif "amf" in enc:
            enc_txt = i18n.t("AMD 显卡的 AMF", "AMD GPU (AMF)")
        elif "qsv" in enc:
            enc_txt = i18n.t("Intel 显卡的 QSV", "Intel GPU (QSV)")
        elif enc.startswith(("libx", "libsvt")):
            enc_txt = i18n.t("CPU（%s）", "CPU (%s)") % enc
        else:
            enc_txt = enc or i18n.t("未知", "unknown")
        if adapter is None:
            grab = i18n.t("桌面拷贝（gdigrab，不经过显卡）", "desktop copy (gdigrab, no GPU)")
            short = i18n.t("gdigrab 抓桌面 · 编码 %s", "gdigrab · encode %s") % enc_txt
        else:
            name = getattr(cap, "dda_gpu", None) or i18n.t("名字未知", "unknown")
            idx = getattr(cap, "dda_output", 0)
            grab = i18n.t('显卡%d "%s"（输出 #%d）', 'GPU %d "%s" (output #%d)') % (adapter, name, idx)
            short = i18n.t('显卡%d "%s" · 编码 %s', 'GPU %d "%s" · encode %s') % (adapter, name, enc_txt)
        self.log(i18n.t("采集显卡: %s ／ 编码: %s", "Capture card: %s / encode: %s") % (grab, enc_txt))
        self._notify_gpu(short)

    def _notify_gpu(self, text):
        cb = self.gpu_cb
        if cb is not None:
            try:
                cb(text)
            except Exception:
                pass

    def _wait_hello(self, limit):
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline and not self._stop.is_set():
            srv = self.server
            if srv is not None and int(getattr(srv, "client_hz", 0) or 0) > 0:
                return
            self._stop.wait(0.025)

    def _pump_loop(self, stop_ev):
        while not stop_ev.is_set():
            try:
                cap = self.capture
                if cap is None:
                    now = time.monotonic()
                    if (now - self._stream_t0 > self.CAPTURE_BOOT_WAIT
                            and now - self._last_boot_try > 5.0):
                        self._last_boot_try = now
                        threading.Thread(target=self._ensure_capture,
                                         name="capture-boot", daemon=True).start()
                    self._tick()
                    stop_ev.wait(0.05)
                    continue
                now = time.monotonic()
                if now - self._last_cfg_check > 1.0:
                    self._last_cfg_check = now
                    if self._wanted_fps()[0] != self._stream_fps:
                        threading.Thread(target=self._ensure_capture,
                                         name="capture-boot", daemon=True).start()
                units = cap.get_units(0.4)
                srv = self.server
                if units and srv is not None:
                    srv.put(units)
                self._tick()
                self._watch_capture()
            except Exception as e:
                self.log("采集循环异常（已忽略）: %r" % (e,))
                stop_ev.wait(0.5)

    # ------------------------------------------------------ capture watchdog
    def _watch_capture(self):
        cap = self.capture
        if cap is None or self._stop.is_set() or self.fatal:
            return
        now = time.monotonic()
        if cap.dead():
            why = "采集进程已退出"
        elif cap.stalled(self.STALL_LIMIT):
            why = "采集卡住（%.0f 秒没有画面）" % (now - cap.last_data)
        else:
            self._recover_tries = 0
            return
        if now - self._last_recover < self.RECOVER_WAIT:
            return
        self._last_recover = now
        self._recover_capture(why)

    def _recover_capture(self, why):
        with self._capture_lock:
            if self._stop.is_set():
                return
            cap = self.capture
            self._recover_tries += 1
            n = self._recover_tries
            quiet = n > 1 and n % 6 != 0
            if not quiet:
                hint = ""
                if cap is not None and cap.access_lost():
                    hint = "（DXGI 报 887a0026 ACCESS_LOST：显示模式变了，或者刚弹过 UAC 提权窗口）"
                self.log("采集中断：%s%s，正在重连采集…" % (why, hint))
                if cap is not None and cap.err_tail.strip():
                    self.log("  ffmpeg: " + cap.err_tail.strip().splitlines()[-1])
            if cap is not None:
                try:
                    cap.stop()
                except Exception:
                    pass
            self.capture = None

            old = self.rect or {}
            old_w, old_h = int(old.get("width") or 0), int(old.get("height") or 0)
            res = self._refresh_rect()
            if res is None:
                self.fatal = i18n.t("虚拟显示器已从桌面消失，投屏停止",
                                    "The virtual display vanished from the desktop; streaming stopped")
                self.log("采集中断：" + self.fatal, "err")
                return
            size_changed, _pos_changed = res
            try:
                new_cap = Capture(self._capture_cfg or self.cfg, self.rect, log=self.log)
                backend = new_cap.start()
            except Exception as e:
                if not quiet:
                    self.log("  重连失败: %s" % e)
                return
            if self._stop.is_set():
                new_cap.stop()
                return
            self.capture = new_cap
            self._recover_tries = 0
            self.log("  采集已恢复: %s  %dx%d@%d" % (
                backend, self.rect["width"], self.rect["height"],
                self._stream_fps or self.cfg["fps"]))
            if size_changed and self.server is not None:
                self.log("  画面尺寸变了 %dx%d → %dx%d，让手机重新握手" % (
                    old_w, old_h, self.rect["width"], self.rect["height"]))
                self.server.drop_client()
            if self.touch is not None:
                self.touch.set_rect(self.rect)
                self.touch.set_device(self._display_applied or self.target)

    def _refresh_rect(self):
        """Re-read the captured screen's rectangle.

        Returns None if the display vanished, or (size_changed, pos_changed).
        """
        name = self._display_applied or self.target
        if not name:
            return False, False
        mon = next((m for m in wd.live_monitors() if m["name"] == name), None)
        if mon is None:
            return None
        old = self.rect or {}
        size_changed = (old.get("width") != mon["width"] or old.get("height") != mon["height"])
        pos_changed = (old.get("left") != mon["left"] or old.get("top") != mon["top"])
        self.rect = dict(mon)
        # Never mark a mirrored physical monitor as _display_applied (stop() would detach it!).
        if self.cfg.get("mode") != "mirror":
            self._display_applied = name
        return size_changed, pos_changed

    def _keep_link(self, now):
        srv = self.server
        if srv is None or srv.conn is not None:
            return
        if not self._link_gone_at:
            self._link_gone_at = now
            return
        if self._ever_client and not self._link_said and now - self._link_gone_at >= 1.5:
            self._link_said = True
            self.log("手机断开了，等它回来（插回数据线会自动恢复，不用重新点开始投屏）")
            if self.on_notice:
                try:
                    self.on_notice("lost", i18n.t(
                        "手机断开了，插回数据线会自动恢复",
                        "the phone went away -- replug the cable and it comes back"))
                except Exception:
                    pass
        if not self._ever_client and now - self._link_gone_at < self.LINK_FIRST_GRACE:
            return
        every = self.LINK_RETRY_BACK if self._link_back else self.LINK_RETRY
        if self._link_busy or now - self._link_retry_at < every:
            return
        self._link_retry_at = now
        self._link_busy = True
        port = srv.port
        threading.Thread(target=self._restore_link_work, args=(port,),
                         name="link-recover", daemon=True).start()

    def _restore_link_work(self, port):
        try:
            if self._stop.is_set():
                return
            if self.adb is None:
                from adb import Adb
                self.adb = Adb()
            rows = self.adb.devices()
            ready = [r for r in rows if r.get("state") == "device"]
            if not ready:
                self._link_back = False
                return
            serial = ready[0].get("serial") or self.serial
            if not serial:
                return
            self.serial = serial
            rc, out = self.adb.reverse(serial, port, port)
            if rc != 0:
                if not self._link_back:
                    self.log("  重新建立 adb 转发失败: %s" % (out or "").strip(), "err")
                return
            rc2, out2 = self.adb.reverse(serial, INPUT_PORT, INPUT_PORT)
            if rc2 != 0 and not self._link_back:
                self.log("  重新建立触摸 adb 转发失败: %s" % (out2 or "").strip(), "err")
            if not self._link_back:
                if self._ever_client:
                    self.log("手机回来了，adb 转发已经重新建立，等它连上来…", "ok")
                else:
                    self.log("adb 转发不在了，重新建立了一下，继续等手机连上来")
            self._link_back = True
        except Exception as e:
            self.log("重新建立 adb 转发失败: %s" % e, "err")
        finally:
            self._link_busy = False

    def _tick(self):
        now = time.monotonic()
        dt = now - self._last
        if dt < 0.75:
            return
        cap = self.capture
        if cap is not None:
            f = cap.stats["frames"]
            b = cap.stats["bytes"]
            df, db = max(0, f - self._last_frames), max(0, b - self._last_bytes)
            self.stats["fps"] = df / dt
            self.stats["mbps"] = db * 8 / dt / 1e6
            self._last_frames, self._last_bytes = f, b
        srv = self.server
        if srv is not None:
            self.stats["dropped"] = srv.stats["dropped"]
            self.stats["sent"] = srv.stats["sent"]
            self._keep_link(now)
        self._last = now
        if srv is not None and srv.conn is not None:
            self._orientation_hint()
            key = self._stat_key(now)
            if (key is not None and self._stat_moved(key)
                    and now - self._last_stat_log >= self.STATS_EVERY):
                self._stat_seen = key
                self._last_stat_log = now
                self.log(self._stat_line(now))

    def _stat_key(self, now):
        since = now - self._stream_t0
        if since < self.STATS_QUIET:
            return None
        srv = self.server
        st = getattr(srv, "client_stats", None) if srv is not None else None
        age = now - (getattr(srv, "client_stats_at", 0.0) or 0.0)
        if not st or age >= 6.0:
            return ("手机没回报", self.stats["fps"])
        if st["shown_fps"] < 0.6 * (self._stream_fps or 1) and since < self.STATS_LATE:
            return None
        return ("手机有回报", float(st["recv_fps"]), float(st["shown_fps"]),
                float(st["latency_ms"]))

    def _stat_moved(self, key):
        old = self._stat_seen
        if old is None or old[0] != key[0] or len(old) != len(key):
            return True
        for i, (a, b) in enumerate(zip(old[1:], key[1:])):
            span = 50.0 if i == 2 else max(15.0, 0.25 * abs(a))
            if abs(b - a) > span:
                return True
        return False

    def _stat_line(self, now):
        line = "采集 %.0f fps · 发送 %.1f Mbps" % (self.stats["fps"], self.stats["mbps"])
        srv = self.server
        st = getattr(srv, "client_stats", None) if srv is not None else None
        age = now - (getattr(srv, "client_stats_at", 0.0) or 0.0)
        if st and age < 6.0:
            line += " · 手机 收 %d fps / 显示 %d fps · %d ms" % (
                st["recv_fps"], st["shown_fps"], st["latency_ms"])
        else:
            line += " · 手机暂无回报（1.8.4 之前的 App 不会回话）"
        return line

    # ------------------------------------------------------------------ stop
    def attached_display(self):
        return self._display_applied

    def set_touch(self, on):
        want = bool(on)
        self.cfg["touch"] = want
        if not want:
            if self.touch is not None:
                try:
                    self.touch.stop()
                except Exception:
                    pass
                self.touch = None
                self.log("触摸控制已关闭（画面照旧，手机上的触摸不再控制电脑）")
            return True
        if self.touch is None and self.running and self.rect:
            self.touch = TouchServer(self.rect, self._display_applied or self.target,
                                     log=self.log, on_notice=self._phone_notice)
            self.touch.start()
            self.log("触摸控制已开启（点按/拖动/双指滚动/双指轻点=右键）")
        return True

    def release_input(self):
        if self.touch:
            try:
                self.touch.release("控制窗口已关闭")
            except Exception:
                pass

    def stop(self, restore_display=True, vdd_off=False):
        self._stop.set()
        if self.touch:
            try:
                self.touch.stop()
            except Exception:
                pass
            self.touch = None
        with self._capture_lock:
            cap = self.capture
            self.capture = None
            if cap is not None:
                try:
                    cap.stop()
                except Exception:
                    pass
        self._capture_cfg = None
        self._stream_fps = 0
        srv = self.server
        port = srv.port if srv is not None else HOST_PORT
        if srv is not None:
            try:
                srv.stop()
            except Exception:
                pass
            self.server = None
        pump = self._pump
        if pump is not None and pump.is_alive() and pump is not threading.current_thread():
            pump.join(timeout=2.0)
        self._pump = None
        self.fatal = None

        if self.adb and self.serial:
            try:
                self.adb.force_stop(self.serial)
            except Exception:
                pass
            try:
                self.adb.reverse_remove(self.serial, port)
                self.adb.reverse_remove(self.serial, INPUT_PORT)
            except Exception:
                pass

        if restore_display and self._display_applied:
            name = self._display_applied
            self._display_applied = None
            try:
                if wd.detach(name):
                    self.log("已移除虚拟显示器 %s，桌面恢复为 %s" % (name, wd.desktop_bounds()))
                else:
                    self.log("移除虚拟显示器失败（%s 仍在系统中）" % name)
            except Exception as e:
                self.log("移除虚拟显示器失败: %s" % e)
        if vdd_off:
            try:
                self._shut_vdd_down()
            except Exception as e:
                self.log("彻底关闭虚拟屏时出错: %s" % e)
        self._notify_gpu(None)
        self.log("会话已停止")

    def shutdown(self):
        if not (self.running or self.server or self._display_applied or self._display_used):
            return
        self.stop(restore_display=True, vdd_off=True)
