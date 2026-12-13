"""Desktop UI state and actions; pywebview page and tray are its clients."""
import os
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = os.path.dirname(HERE)
if HOST not in sys.path:
    sys.path.insert(0, HOST)

import applog                                                                # noqa: E402
import changelog as cl                                                       # noqa: E402
import i18n                                                                  # noqa: E402
import manual as mn                                                          # noqa: E402
import paths as paths_mod                                                    # noqa: E402
import settings as st                                                        # noqa: E402
import win_display as wd                                                     # noqa: E402
from capture import (ENCODERS, NVENC_PRESETS, X264_PRESETS,                  # noqa: E402
                     available_encoders, encoder_label)
from credits import LICENSES, credits                                        # noqa: E402
from paths import ROOT, adb_exe, apk_path, ffmpeg_exe                        # noqa: E402
from server import HOST_PORT                                                 # noqa: E402
from session import Session                                                  # noqa: E402
from touch import INPUT_PORT                                                 # noqa: E402
from version import (APP_DATE, APP_NAME, APP_VERSION, AUTHOR, EMAILS,        # noqa: E402
                     ISSUES_URL, OWNER, REPO_URL, app_title)

RESOLUTIONS = [
    (1280, 720), (1600, 720), (1600, 900), (1920, 864), (1920, 1080),
    (1920, 1200), (2000, 1200), (2160, 1080), (2280, 1080), (2340, 1080),
    (2400, 1080), (2412, 1080), (2560, 1440), (2560, 1600), (2700, 1224),
    (2712, 1220), (2800, 1260), (3040, 1440), (3120, 1440), (3200, 1440),
    (3200, 2136), (3840, 2160),
]
HZ_CHOICES = [30, 60, 75, 90, 120, 144, 165, 240]
FPS_CHOICES = [24, 30, 40, 48, 50, 60, 75, 90, 120, 144]
BITRATE_CHOICES = [4, 6, 8, 10, 12, 16, 20, 25, 30, 40, 50, 80, 120]
QUALITY_CHOICES = [14, 16, 17, 18, 20, 22, 23, 24, 26, 28, 32, 36]
POSITIONS = [("right", "右侧", "Right"), ("left", "左侧", "Left"),
             ("custom", "自定义", "Custom")]
BACKENDS = [("auto", "自动", "Auto"), ("native", "原生采集", "Native"),
            ("ffmpeg", "ffmpeg", "ffmpeg")]
RATE_CONTROL = [("vbr", "VBR 平均码率", "VBR"), ("cbr", "CBR 固定码率", "CBR")]
OFF_MODES = [("deep", "开机时连设备一起关掉（需要 UAC）",
              "Turn the device itself off (needs UAC)"),
             ("desk", "设备留着，但不放到桌面上（不需要 UAC）",
              "Keep the device, just keep it off the desktop")]
NOTIFY_KINDS = [
    ("stream", "开机自动投屏开始", "The automatic stream started"),
    ("manual", "我按开始投屏", "I pressed Start"),
    ("fail", "投屏失败或中断", "The stream failed or broke off"),
    ("driver", "虚拟显示器驱动事件", "Virtual display driver events"),
    ("apk", "手机端 App 需要更新", "The phone app needs an update"),
    ("misc", "其它", "Everything else"),
]

_FPS_LIST = [str(v) for v in FPS_CHOICES]
_BR_LIST = [str(v) for v in BITRATE_CHOICES]
_Q_LIST = [str(v) for v in QUALITY_CHOICES]
_RC_ITEMS = [{"v": v, "zh": zh, "en": en} for v, zh, en in RATE_CONTROL]
_BE_ITEMS = [{"v": v, "zh": zh, "en": en} for v, zh, en in BACKENDS]
_POS_ITEMS = [{"v": v, "zh": zh, "en": en} for v, zh, en in POSITIONS]
_OFF_ITEMS = [{"v": v, "zh": zh, "en": en} for v, zh, en in OFF_MODES]
_RC_VALS = {v for v, _, _ in RATE_CONTROL}
_BE_VALS = {v for v, _, _ in BACKENDS}
_POS_VALS = {v for v, _, _ in POSITIONS}
_OFF_VALS = {v for v, _, _ in OFF_MODES}
_CPU_PRESET_ENCODERS = frozenset(("libx264", "libx265", "h264_qsv", "hevc_qsv", "av1_qsv"))


def custom_label():
    return i18n.t("自定义", "Custom")


def _first_line(text):
    lines = (text or "").strip().splitlines()
    return lines[0] if lines else ""


class Core:
    """Application state and background actions."""

    def __init__(self):
        self.settings = st.load()
        i18n.set_lang(self.settings.get("language", "auto"))
        self.lang = i18n.lang()
        self._lock = threading.RLock()
        self._op_lock = threading.Lock()
        self.log_lines = []
        self.log_seq = 0
        self.busy = False
        self.stat = "ready"
        self.note = ""
        self.device = ""
        self.metrics = {"cap": "-", "send": "-", "phone": "-", "lat": "-"}
        self.dot = "idle"
        self.gpu = ""
        self.display = ""
        self.driver = {"state": "unknown", "instance": "", "enabled": False}
        self.streaming = False

        # Start immediately without blocking on ffmpeg; _probe_env populates real list.
        saved_enc = str(self.settings.get("encoder") or "h264_nvenc")
        init_encs = [saved_enc] if saved_enc in ENCODERS else ["h264_nvenc"]
        if "libx264" not in init_encs:
            init_encs.append("libx264")
        self._enc_items = init_encs
        self._res_list = ["%dx%d" % r for r in RESOLUTIONS]
        self._hz_list = [str(h) for h in HZ_CHOICES]

        self._closing = False
        self.on_quit = None
        self._tray_balloon = None
        self._adb = None
        self._ask_rec = None
        self._ask_ev = None
        self._ask_seq = 0
        self._auto_cancel = threading.Event()
        self._auto_begun = False
        self._did_stream = False

        applog.start(APP_VERSION)
        self.session = Session(log=self.log, on_notice=self._phone_notice)
        self.session.gpu_cb = self._on_gpu
        self.session.ask_install = self._ask_install
        self._say_hello()

        self._run_marker = os.path.join(os.path.dirname(st.where()), ".dx-running")
        # Leave unset until _check_last_run finishes so start() truly waits for recovery.
        self._lastrun_done = threading.Event()
        threading.Thread(target=self._check_last_run, name="dx-lastrun", daemon=True).start()
        threading.Thread(target=self._probe_env, name="dx-probe", daemon=True).start()
        threading.Thread(target=self._tick_loop, name="dx-tick", daemon=True).start()

    # ------------------------------------------------------------------ log
    def log(self, msg, tag=None):
        text = "" if msg is None else str(msg)
        line = {"m": text, "tag": tag or "", "n": 0, "t": time.strftime("%H:%M:%S")}
        with self._lock:
            self.log_seq += 1
            line["n"] = self.log_seq
            self.log_lines.append(line)
            if len(self.log_lines) > 4000:
                del self.log_lines[:1000]
        applog.line(text, tag)
        return line

    def log_since(self, seq):
        seq = int(seq or 0)
        with self._lock:
            if seq >= self.log_seq or not self.log_lines:
                return []
            first = self.log_lines[0]["n"]
            start = max(0, seq - first + 1)
            return self.log_lines[start:][-800:]

    def _say_hello(self):
        self.log("%s v%s 启动" % (APP_NAME, APP_VERSION))
        self.log("adb: %s" % (adb_exe() or "缺失"))
        self.log("ffmpeg: %s" % (ffmpeg_exe() or "缺失"))
        self.log("设置文件: %s" % st.where())
        apk = apk_path()
        self.log("APK: %s%s" % (apk or "(缺失)", "" if apk else "  ← 先运行 build_apk.bat 构建"))
        if not apk:
            self.log("提示：双击 build_apk.bat 可以重新构建手机端安装包。", "err")

    def set_tray_balloon(self, fn):
        self._tray_balloon = fn

    def _notify(self, kind, title, body):
        if not self.settings.get("notify", True):
            return
        if kind and not self.settings.get("notify_" + kind, True):
            return
        try:
            import notify as nf
            nf.toast(title, body, balloon=self._tray_balloon, log=self.log)
        except Exception:
            pass

    # ------------------------------------------------------- session hooks
    def _phone_notice(self, code, msg):
        self.note = msg if code in ("off", "gone", "error", "lost") else ""
        if code in ("off", "gone", "lost"):
            self.dot = "yellow"
            if code == "gone":
                self._notify("fail", APP_NAME, msg)

    def _on_gpu(self, text):
        self.gpu = text or ""

    def _ask_install(self, old_code, new_code, new_name):
        self.log("手机端 App 是旧的（%s），程序里带的是 %s" % (old_code, new_name))
        ans = self._ask("installApp", {"old": old_code, "new": new_code, "name": new_name},
                        timeout=300.0)
        # Timed out without user reply -> default to True as documented (unless closing).
        return (not self._closing) if ans is None else bool(ans)

    def _ask(self, kind, payload, timeout=300.0):
        ev = threading.Event()
        with self._lock:
            self._ask_seq += 1
            rec = {"id": self._ask_seq, "kind": kind, "payload": payload, "answer": None}
            self._ask_rec = rec
            self._ask_ev = ev
        ev.wait(timeout)
        with self._lock:
            self._ask_rec = None
            self._ask_ev = None
        return rec["answer"]

    def answer_ask(self, aid, ok):
        with self._lock:
            rec, ev = self._ask_rec, self._ask_ev
            if rec is None or ev is None or int(aid or 0) != rec["id"]:
                return False
            rec["answer"] = bool(ok)
            ev.set()
            return True

    def _probe_env(self):
        try:
            import vdd as vd
            sizes, rates = vd.declared_modes()
            if sizes:
                self._res_list = ["%dx%d" % s for s in sizes]
                self._hz_list = [str(r) for r in rates] or [str(h) for h in HZ_CHOICES]
        except Exception:
            pass
        try:
            avail = available_encoders()
            probed = [k for k in ENCODERS if k in avail]
            if probed:
                self._enc_items = probed
        except Exception:
            pass
        self.refresh_env()
        self.log("编码器检测完成: " + ", ".join(self._enc_items))

    def refresh_env(self):
        try:
            import vdd as vd
            name = vd.live_name()
            if name:
                self.display = name
        except Exception:
            pass
        self._refresh_device()

    def _get_adb(self):
        if self._adb is None:
            from adb import Adb
            self._adb = Adb()
        return self._adb

    def _refresh_device(self):
        try:
            rows = self._get_adb().devices()
        except Exception as exc:
            self.device = i18n.t("adb 不可用：%s", "adb unavailable: %s") % exc
            return
        ready = [r for r in rows if r["state"] == "device"]
        if ready:
            row = ready[0]
            model = (row.get("model") or "").strip()
            serial = row.get("serial") or ""
            self.device = ("%s  ·  %s" % (model, serial)) if (model and model != serial) else serial
        elif rows:
            self.device = (i18n.t("已连接但未授权: ", "Connected but not authorised: ")
                           + ", ".join(r["serial"] + "=" + r["state"] for r in rows))
        else:
            self.device = i18n.t(
                "没有检测到设备（用数据线连上，并打开 USB 调试）",
                "No device (plug in the cable and turn on USB debugging)")

    # ------------------------------------------------------- form <-> settings
    def _res_list_full(self):
        cur = "%dx%d" % (int(self.settings.get("width", 1920)),
                         int(self.settings.get("height", 1080)))
        lst = list(self._res_list)
        if cur not in lst:
            lst.insert(0, cur)
        return lst

    def form(self):
        s = self.settings
        w, h = int(s.get("width", 1920)), int(s.get("height", 1080))
        res = "%dx%d" % (w, h)
        lst = self._res_list_full()
        custom = bool(s.get("custom_res")) or res not in lst

        enc = s.get("encoder", "h264_nvenc")
        if enc not in self._enc_items:
            enc = "h264_nvenc" if "h264_nvenc" in self._enc_items else self._enc_items[0]
        rc = str(s.get("rate_control", "vbr") or "vbr")
        if rc not in _RC_VALS:
            rc = "vbr"
        be = str(s.get("backend", "auto") or "auto")
        if be not in _BE_VALS:
            be = "auto"
        pos = str(s.get("position", "right") or "right")
        if pos not in _POS_VALS:
            pos = "right"
        off = str(s.get("vdd_off_mode", "deep") or "deep")
        if off not in _OFF_VALS:
            off = "desk"

        presets = X264_PRESETS if enc in _CPU_PRESET_ENCODERS else NVENC_PRESETS
        preset = s.get("preset", "p4")
        if preset not in presets:
            preset = "veryfast" if enc in _CPU_PRESET_ENCODERS else "p4"

        notify = {"master": bool(s.get("notify", True))}
        for kind, _zh, _en in NOTIFY_KINDS:
            notify[kind] = bool(s.get("notify_" + kind, kind in ("fail", "driver", "apk")))

        return {
            "mode": s.get("mode", "extend"),
            "res": res,
            "resList": lst + [custom_label()],
            "custom": custom, "w": w, "h": h, "resCustom": custom_label(),
            "hz": int(s.get("hz", 60)), "hzList": self._hz_list,
            "fps": int(s.get("fps", 60)), "fpsList": _FPS_LIST,
            "bitrate": int(s.get("bitrate_mbps", 40)), "bitrateList": _BR_LIST,
            "rc": rc, "rcList": _RC_ITEMS,
            "quality": int(s.get("quality", 20)), "qualityList": _Q_LIST,
            "encoder": enc,
            "encList": [{"v": k, "label": encoder_label(k)} for k in self._enc_items],
            "preset": preset, "presetList": presets,
            "backend": be, "backendList": _BE_ITEMS,
            "position": pos, "positionList": _POS_ITEMS,
            "posX": int(s.get("pos_x", 0) or 0), "posY": int(s.get("pos_y", 0) or 0),
            "drawMouse": bool(s.get("draw_mouse", True)),
            "touch": bool(s.get("touch", True)),
            "matchPhone": bool(s.get("match_phone", True)),
            "reinstallApk": bool(s.get("reinstall_apk", False)),
            "autoStream": bool(s.get("auto_stream", False)),
            "autoStreamWait": int(s.get("auto_stream_wait", 60) or 0),
            "autostart": bool(s.get("autostart", False)),
            "closeAction": str(s.get("close_action", "ask") or "ask"),
            "vddOffMode": off, "vddOffModeList": _OFF_ITEMS,
            "theme": str(s.get("theme", "auto") or "auto"),
            "language": str(s.get("language", "auto") or "auto"),
            "notify": notify,
        }

    def _set_field(self, key, value):
        s = self.settings
        try:
            if key == "res":
                if value == custom_label():
                    s["custom_res"] = "1"
                else:
                    s["custom_res"] = ""
                    w, h = str(value).split("x")
                    s["width"], s["height"] = int(w), int(h)
            elif key in ("w", "h"):
                n = int(value)
                if not (160 <= n <= 16384):
                    raise ValueError("size out of range")
                s["width" if key == "w" else "height"] = n
                s["custom_res"] = "1"
            elif key in ("hz", "fps", "bitrate", "quality", "posX", "posY", "autoStreamWait"):
                name = {"bitrate": "bitrate_mbps", "posX": "pos_x", "posY": "pos_y",
                        "autoStreamWait": "auto_stream_wait"}.get(key, key)
                s[name] = int(value)
            elif key == "encoder":
                s["encoder"] = str(value)
                presets = X264_PRESETS if value in _CPU_PRESET_ENCODERS else NVENC_PRESETS
                if s.get("preset") not in presets:
                    s["preset"] = "veryfast" if value in _CPU_PRESET_ENCODERS else "p4"
            elif key in ("rc", "preset", "backend", "position", "mode", "theme",
                         "language", "closeAction", "vddOffMode"):
                name = {"rc": "rate_control", "closeAction": "close_action",
                        "vddOffMode": "vdd_off_mode"}.get(key, key)
                s[name] = str(value)
            elif key == "notify":
                if isinstance(value, dict):
                    if "master" in value:
                        s["notify"] = bool(value["master"])
                    for kind, _zh, _en in NOTIFY_KINDS:
                        if kind in value:
                            s["notify_" + kind] = bool(value[kind])
                else:
                    s["notify"] = bool(value)
            elif key in ("drawMouse", "touch", "matchPhone", "reinstallApk",
                         "autoStream", "autostart"):
                name = {"drawMouse": "draw_mouse", "matchPhone": "match_phone",
                        "reinstallApk": "reinstall_apk", "autoStream": "auto_stream"}.get(key, key)
                s[name] = bool(value)
            else:
                return False
        except (TypeError, ValueError):
            return False

        if key == "autostart" and not s.get("autostart", False) and s.get("auto_stream", False):
            s["auto_stream"] = False
            self.log("取消了开机自动启动，「开机后自动开始投屏」也一并取消。")
        if key == "touch" and self.session is not None and self.session.running:
            # Apply touch toggle immediately to a live stream without restarting video.
            self.session.set_touch(bool(s["touch"]))
        self._save()
        if key in ("autostart", "autoStream", "closeAction"):
            threading.Thread(target=self._sync_autostart, name="dx-autostart", daemon=True).start()
        return True

    def _save(self):
        try:
            st.save(self.settings)
        except Exception as e:
            self.log("保存设置失败: %s" % e, "err")

    def apply_to_cfg(self):
        s = self.settings
        cfg = self.session.cfg
        cfg["width"] = int(s.get("width", 1920))
        cfg["height"] = int(s.get("height", 1080))
        cfg["hz"] = int(s.get("hz", 60))
        cfg["fps"] = int(s.get("fps", 60))
        cfg["bitrate_mbps"] = max(4, int(s.get("bitrate_mbps", 40))) if s.get("mode", "extend") == "extend" else int(s.get("bitrate_mbps", 40))
        cfg["rate_control"] = str(s.get("rate_control", "vbr") or "vbr")
        cfg["quality"] = int(s.get("quality", 20) or 20)
        cfg["encoder"] = str(s.get("encoder", "h264_nvenc"))
        cfg["preset"] = str(s.get("preset", "p4"))
        cfg["backend"] = str(s.get("backend", "auto") or "auto")
        cfg["position"] = str(s.get("position", "right") or "right")
        cfg["pos_x"] = int(s.get("pos_x", 0) or 0)
        cfg["pos_y"] = int(s.get("pos_y", 0) or 0)
        cfg["draw_mouse"] = bool(s.get("draw_mouse", True))
        cfg["touch"] = bool(s.get("touch", True))
        cfg["match_phone"] = bool(s.get("match_phone", True))
        cfg["mode"] = str(s.get("mode", "extend"))
        cfg["install_apk"] = True
        cfg["reinstall_apk"] = bool(s.get("reinstall_apk", False))
        cfg["tray_on_close"] = bool(s.get("close_action", "ask") != "quit")
        cfg["autostart"] = bool(s.get("autostart", False))
        cfg["vdd_off_mode"] = str(s.get("vdd_off_mode", "deep") or "deep")

    # -------------------------------------------------------------- status
    def _tick_loop(self):
        tick = 0
        while not self._closing:
            try:
                self._refresh_status()
                tick += 1
                # Skip spawning `adb devices` every 4 s while streaming (session monitors link).
                if tick % 8 == 0 and not self.streaming:
                    self._refresh_device()
            except Exception:
                pass
            time.sleep(0.5)

    def _refresh_status(self):
        s = self.session
        if s is None:
            return
        if s.fatal:
            self.dot, self.note = "red", s.fatal
            self._clear_metrics()
            return
        if s.server and not s.running and self.streaming:
            self.dot = "yellow"
            self.note = i18n.t("采集中断，正在自动重连…", "Capture interrupted, reconnecting...")
            self._clear_metrics()
            return
        if s.running and s.server:
            st_d = s.stats
            linked = bool(s.server.connected)
            self.dot = "green" if linked else "idle"
            if linked and self.dot == "green":
                self.note = ""
            elif not linked and not self.note:
                self.note = i18n.t("等待手机连接…", "waiting for the phone...")
            cs = s.server.client_stats
            age = time.monotonic() - (s.server.client_stats_at or 0.0)
            self.metrics = {
                "cap": "%.0f" % st_d.get("fps", 0.0),
                "send": "%.1f" % st_d.get("mbps", 0.0),
                "phone": "%d" % cs.get("shown_fps", 0) if (cs and age < 6.0) else "-",
                "lat": "%d" % cs.get("latency_ms", 0) if (cs and age < 6.0) else "-",
            }
            if s.target:
                self.display = s.target
        else:
            self.dot = "idle"
            self._clear_metrics()

    def _clear_metrics(self):
        self.metrics = {"cap": "-", "send": "-", "phone": "-", "lat": "-"}

    def summary(self):
        s = self.settings
        enc = str(s.get("encoder", "h264_nvenc"))
        rc = str(s.get("rate_control", "vbr") or "vbr").upper()
        if rc.startswith("VBR"):
            rc = "VBR"
        return "%s · %s · %dx%d@%d" % (
            enc, rc, int(s.get("width", 1920)), int(s.get("height", 1080)), int(s.get("hz", 60)))

    @property
    def app_root(self):
        return HOST

    @property
    def app_name(self):
        return APP_NAME

    @property
    def version(self):
        return APP_VERSION

    # ---------------------------------------------------------- actions
    def _run_exclusive(self, name, fn, stat=None):
        with self._op_lock:
            if self.busy:
                return False
            self.busy = True
            if stat is not None:
                self.stat = stat

        def _wrap():
            try:
                fn()
            finally:
                with self._op_lock:
                    self.busy = False

        threading.Thread(target=_wrap, name=name, daemon=True).start()
        return True

    def install_driver(self):
        self._run_exclusive("dx-driver", self._install_driver_work)

    def _install_driver_work(self):
        import vdd as vd
        try:
            stt = vd.status() or {}
            if stt.get("state") == "node" and not stt.get("enabled"):
                self.log("驱动已经装好，只是处于关闭状态，现在打开它…")
                r = vd.set_enabled(True, log=self.log)
            else:
                self.log("正在安装 / 修复虚拟显示器驱动（会弹一次 UAC，请点“是”）…")
                r = vd.install(log=self.log)
            ok, out = self._ok2(r)
            if not ok:
                self.log("驱动操作没有成功：%s" % _first_line(out), "err")
            self.driver = vd.status() or self.driver
            self.refresh_env()
        except Exception as e:
            self.log("驱动操作出错: %s" % e, "err")

    def uninstall_driver(self):
        self._run_exclusive("dx-uninst", self._uninstall_driver_work)

    def _uninstall_driver_work(self):
        import vdd as vd
        try:
            self.log("正在卸载虚拟显示器驱动（会弹一次 UAC，请点“是”）…")
            ok, out = self._ok2(vd.uninstall(log=self.log))
            if not ok:
                self.log("卸载没有成功：%s" % _first_line(out), "err")
            self.driver = vd.status() or self.driver
            self.refresh_env()
        except Exception as e:
            self.log("卸载出错: %s" % e, "err")

    @staticmethod
    def _ok2(r):
        if isinstance(r, tuple):
            return bool(r[0]), (r[1] if len(r) > 1 else "")
        return bool(r), ""

    def diagnose(self):
        threading.Thread(target=self._diagnose_work, name="dx-diag", daemon=True).start()

    def _diagnose_work(self):
        import adb
        self.log("—— 连接诊断 ——")
        devs = []
        a = None
        try:
            a = self._get_adb()
            self.log("  adb %s" % a.version())
            devs = a.devices()
        except Exception as e:
            self.log("  adb 不可用：%s" % e, "err")
        for d in devs:
            self.log("  手机：%s" % d["label"])
            if d["state"] == "device":
                try:
                    info = adb.phone_info(a, d["serial"])
                    self.log("    %s" % adb.describe_phone(info, d["serial"]))
                except Exception:
                    pass
        # Single PowerShell call covers USB mode, Device Manager errors, HDC, and ports.
        diag = adb.diagnose_host()
        if not devs:
            self.log("  没有检测到手机", "err")
            raw = getattr(a, "last_devices_out", "") if a is not None else ""
            for line in [l.strip() for l in raw.splitlines()[1:] if l.strip()]:
                self.log("    " + line)
            if diag["usb_hint"]:
                self.log("  " + diag["usb_hint"])
            for status, _cls, name in diag["problems"]:
                self.log("  设备管理器：%s（%s）" % (name, status))
        if diag["hdc"]:
            self.log("  " + diag["hdc"], "err")
        busy = diag["ports"]
        for port in adb.PORTS:
            who = busy.get(port)
            if who is None:
                self.log("  端口 %d：空闲" % port)
            elif "adb" in who.lower():
                self.log("  端口 %d：%s（adb 的转发，正常）" % (port, who))
            else:
                self.log("  端口 %d 被 %s 占用，投屏起不来，先关掉它" % (port, who), "err")
        self.log("—— 诊断结束 ——")

    def cursor_check(self):
        threading.Thread(target=self._cursor_check_work, name="dx-cur", daemon=True).start()

    def _cursor_check_work(self):
        try:
            import cursor_learn
            self.log("—— 光标绘制检测 ——")
            self.log("  正在读取这台机器上的系统光标（不会换掉你正在用的光标）…")
            with self._lock:
                recent = list(self.log_lines[-400:])
            extra = {
                "log": "\n".join("[%s] %s" % (l["t"], l["m"]) for l in recent),
                "streaming": "yes" if (self.session and self.session.running) else "no",
                "note": "本报告由「光标绘制检测」按钮生成；只读取系统光标位图，不会改动系统设置。",
            }
            path = cursor_learn.report(log=self.log, extra=extra)
            if not path:
                self.log("  报告没写出来，请把上面的提示一起发回。", "err")
                return
            self.log("  把这个 zip 发给开发者，就能看出光标为什么显示异常。", "ok")
            try:
                os.startfile(os.path.dirname(path))
            except Exception:
                pass
            self.log("—— 检测结束 ——")
        except Exception as e:
            self.log("光标绘制检测出错: %s" % e, "err")

    def linkspeed(self):
        threading.Thread(target=self._linkspeed_work, name="dx-link", daemon=True).start()

    def _linkspeed_work(self):
        import linkspeed
        try:
            a = self._get_adb()
            rows = [r for r in a.devices() if r["state"] == "device"]
            if not rows:
                self.log("没有可用的安卓设备，先插好数据线", "err")
                return
            if self.session and self.session.running:
                self.log("投屏正在进行，测速结果会偏低，建议先停止投屏再测。", "err")
            serial = rows[0]["serial"]
            self.log("正在测量 %s 的 USB 链路（约 6 秒）…" % serial)
            r = linkspeed.measure(a, serial, log=self.log)
            if r.get("error"):
                self.log("链路测速失败: %s" % r["error"], "err")
                return
            v = linkspeed.verdict(r["mbps"])
            cap = max(2, int(r["mbps"] * 0.75))
            self.log("链路 %.1f Mbps（%s）→ 建议码率上限不超过 %d Mbps" % (r["mbps"], v, cap), "ok")
            if int(self.settings.get("bitrate_mbps", 40) or 40) > cap:
                self.settings["bitrate_mbps"] = cap
                self._save()
                self.log("当前码率上限高于链路可承载，已自动下调到 %d Mbps" % cap, "err")
        except Exception as e:
            self.log("测速出错: %s" % e, "err")

    def test_notify(self):
        def _work():
            try:
                import notify as nf
                self.log("发一条测试通知…")
                nf.toast(APP_NAME, i18n.t("这是一条测试通知。看到它就说明通知能正常工作。",
                                          "This is a test notification."),
                         balloon=self._tray_balloon, log=self.log)
            except Exception as e:
                self.log("通知发送失败: %s" % e, "err")
        threading.Thread(target=_work, name="dx-toast", daemon=True).start()

    def save_log(self):
        try:
            base = os.path.join(os.path.expanduser("~"), "Desktop")
            if not os.path.isdir(base):
                base = os.path.expanduser("~")
            path = os.path.join(base, "DroidExtend-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
            with self._lock:
                snapshot = list(self.log_lines)
            with open(path, "w", encoding="utf-8") as f:
                for l in snapshot:
                    f.write("[%s] %s\n" % (l["t"], l["m"]))
            self.log("日志已保存: %s" % path, "ok")
            return path
        except Exception as e:
            self.log("保存日志失败: %s" % e, "err")
            return ""

    # ------------------------------------------- leftover screens and tools
    def cleanup_orphans(self):
        self._run_exclusive("dx-orphan", self._cleanup_orphans_work)

    def _cleanup_orphans_work(self):
        try:
            if self.session and self.session.running:
                self.log("正在投屏，先停止再清理")
                try:
                    self.session.stop()
                    self.streaming = False
                    self.stat = "stopped"
                except Exception as e:
                    self.log("停止投屏失败: %s" % e)
            gone = wd.cleanup_orphans(log=self.log)
        except Exception as e:
            self.log("清理失败: %s" % e, "err")
            return
        if gone:
            self.log("已关闭 %d 块残留的虚拟屏：%s" % (len(gone), "、".join(gone)))
            self.session._display_applied = None
        else:
            self.log("没有需要清理的虚拟屏")
        self.refresh_env()

    def vdd_off(self):
        self._run_exclusive("dx-vddoff", self._vdd_off_work)

    def _vdd_off_work(self):
        import vdd as vd
        try:
            if self.session and self.session.running:
                self.log("正在投屏，先停止再关闭")
                try:
                    self.session.stop()
                    self.streaming = False
                    self.stat = "stopped"
                except Exception as e:
                    self.log("停止投屏失败: %s" % e)
            stt = vd.status() or {}
            if stt.get("state") not in ("ready", "node"):
                self.log("虚拟屏还没装好，没有可关闭的东西")
                return
            ok, text = self._ok2(vd.set_enabled(False, log=self.log))
            if ok:
                self.session._display_applied = None
                self.log(i18n.t("虚拟屏已彻底关闭：开机不会有这块屏，远程软件也看不到它",
                                "The virtual display is switched off for real"))
                self.driver = vd.status() or self.driver
                self.refresh_env()
                return
            self.log(i18n.t("彻底关闭没成功（%s），至少先把它移出桌面",
                            "Could not switch it off (%s); taking it off the desktop")
                     % (str(text)[:200] or i18n.t("未知原因", "unknown reason")))
            gone = wd.cleanup_orphans(log=self.log)
            if gone:
                self.log("已关闭 %d 块残留的虚拟屏：%s" % (len(gone), "、".join(gone)))
            self.refresh_env()
        except Exception as e:
            self.log("关闭虚拟屏出错: %s" % e, "err")

    def install_usb_driver(self):
        threading.Thread(target=self._install_usb_driver_work, name="dx-usbdrv", daemon=True).start()

    def _install_usb_driver_work(self):
        import webbrowser
        import adb
        try:
            done, msg = adb.install_usb_driver()
            if done:
                self.log(msg)
                return
            self.log(msg, "err")
            self.log("  先试试这个：手机下拉通知栏，把「USB 用途」改成「传输文件 / MTP」，Windows 多半会自己把驱动装上。")
            webbrowser.open(adb.DRIVER_URL)
        except Exception as e:
            self.log("安装 USB 驱动出错: %s" % e, "err")

    def install_apk(self):
        self._run_exclusive("dx-apk", self._install_apk_work)

    def _install_apk_work(self):
        try:
            self.log("正在把手机端 App 装到手机上（会先卸载旧版本）…")
            self.session.cfg["install_apk"] = True
            self.session.cfg["reinstall_apk"] = True
            self.session.find_device()
            self.session.prepare_device()
            self.log("手机端 App 已就绪", "ok")
        except Exception as e:
            self.log("安装手机端 App 失败: %s" % e, "err")
        finally:
            self.refresh_env()

    def open_dir(self, which):
        d = ROOT if which == "root" else paths_mod.data_dir()
        try:
            os.makedirs(d, exist_ok=True)
            os.startfile(d)
            return True
        except Exception as e:
            self.log("打不开 %s：%s" % (d, e), "err")
            return False

    # ------------------------------------------- terms & autostream
    @property
    def terms_pending(self):
        try:
            import privacy as pv
            return pv.needs_accept(self.settings)
        except Exception:
            return False

    def accept_terms(self):
        try:
            import privacy as pv
            pv.accept(self.settings)
            self._save()
            self.log("已接受使用条款与隐私说明（第 %s 版）。" % pv.VERSION, "ok")
            return True
        except Exception as e:
            self.log("记录条款同意失败: %s" % e, "err")
            return False

    def auto_stream(self):
        if self._auto_begun:
            return
        self._auto_begun = True
        if not self.settings.get("auto_stream", False):
            self.log("命令行带了 --stream，但设置里「开机后自动开始投屏」是关的，这次不自动开始。")
            return
        if self.terms_pending:
            self.log("开机自动投屏没有开始：还没看过并同意使用条款。", "err")
            self._notify("fail", "自动投屏没有开始", "先打开 DroidExtend 看一遍并同意使用条款。")
            return
        wait = int(self.settings.get("auto_stream_wait", 60) or 0)
        self.log("开机自动投屏：开始等手机（%s）。"
                 % ("会一直等到手机接上为止" if wait <= 0 else "最多等 %d 秒" % wait))
        threading.Thread(target=self._auto_stream_work, args=(wait,),
                         name="dx-auto", daemon=True).start()

    def _auto_stream_work(self, wait):
        t0 = time.monotonic()
        last = ""
        while not self._closing and not self._auto_cancel.is_set():
            if wait > 0 and time.monotonic() - t0 >= wait:
                self.log("开机自动投屏：等了 %d 秒还没等到手机，这次算了。" % wait, "err")
                self._notify("fail", "自动投屏没有开始",
                             "等手机等了 %d 秒。连上数据线后点「开始投屏」。" % wait)
                return
            if self.busy or self.streaming:
                self._auto_cancel.wait(0.5)
                continue
            try:
                row, why = self.session.probe_device()
            except Exception as e:
                row, why = None, str(e)
            if row is not None:
                self.log("开机自动投屏：手机到了（%s），开始投屏。"
                         % (row.get("label") or row.get("serial")), "ok")
                self.start()
                return
            if why and why != last:
                last = why
                self.log("开机自动投屏：还在等 —— %s" % why)
            self._auto_cancel.wait(3.0)

    def _sync_autostart(self):
        s = self.settings
        try:
            import autostart as auto
            want = bool(s.get("autostart", False))
            extra = []
            if want and (str(s.get("close_action", "ask")) == "tray"
                         or bool(s.get("auto_stream", False))):
                extra.append("--minimized")
            if want and bool(s.get("auto_stream", False)):
                extra.append("--stream")
            key = " ".join(extra)
            if want:
                if s.get("auto_extra", "") != key or not auto.enabled():
                    cmd = auto.write(extra)
                    s["auto_extra"] = key
                    self._save()
                    self.log("已设置开机自动启动：%s" % cmd)
            elif auto.enabled():
                auto.remove()
                s["auto_extra"] = ""
                self._save()
                self.log("已取消开机自动启动。")
        except Exception as e:
            self.log("设置开机自启动失败：%s" % e, "err")

    # ------------------------------------------------------------ documents
    def privacy(self):
        import privacy as pv
        return {
            "title": pv.title(),
            "body": pv.body(),
            "links": [[i18n.t("项目主页", "Project home"), REPO_URL],
                      [i18n.t("反馈问题", "Report a problem"), ISSUES_URL]],
        }

    def doc(self, which):
        which = str(which or "").strip().lower()
        if which == "manual":
            return {"title": i18n.t("使用说明", "Manual"), "body": mn.text(),
                    "links": [[i18n.t("项目主页", "Project home"), REPO_URL],
                              [i18n.t("反馈问题", "Report a problem"), ISSUES_URL]]}
        if which == "changelog":
            return {"title": i18n.t("更新日志", "Changelog"), "body": cl.all_text(), "links": []}
        if which == "about":
            return {"title": i18n.t("关于 %s", "About %s") % APP_NAME,
                    "body": self._about_text(), "links": []}
        if which == "license":
            for base in (ROOT, HOST):
                p = os.path.join(base, LICENSES)
                if os.path.isfile(p):
                    try:
                        with open(p, "r", encoding="utf-8", errors="replace") as f:
                            body = f.read()
                    except Exception as e:
                        body = str(e)
                    return {"title": i18n.t("第三方组件许可", "Third-party licences"),
                            "body": body, "links": []}
            return {"title": i18n.t("第三方组件许可", "Third-party licences"),
                    "body": i18n.t("没有找到 %s。\n\n它随安装包一起分发，来源见：\n%s",
                                   "%s was not found.\n\nSources: %s") % (LICENSES, REPO_URL),
                    "links": [[i18n.t("项目主页", "Project home"), REPO_URL]]}
        return {"title": "", "body": "", "links": []}

    def _about_text(self):
        lines = [
            "%s — %s" % (APP_NAME, app_title()),
            i18n.t("版本 v%s  (%s)", "Version v%s  (%s)") % (APP_VERSION, APP_DATE),
            "",
            i18n.t("用一根 USB 数据线，把安卓手机/平板变成 Windows 的第二块显示器。",
                   "Turns an Android phone or tablet into a second monitor for Windows over USB."),
            i18n.t("真扩展桌面，不是投屏镜像；支持触摸反控。",
                   "A real extended desktop, not a mirror; touch is passed back to the PC."),
            "",
            i18n.t("代码作者：%s", "Code by: %s") % AUTHOR,
            i18n.t("项目所有者：%s", "Project owner: %s") % OWNER,
            i18n.t("仓库：%s", "Repository: %s") % REPO_URL,
            i18n.t("反馈：%s", "Issues: %s") % ISSUES_URL,
            i18n.t("邮箱：%s", "Email: %s") % " / ".join(EMAILS),
            "",
            i18n.t("—— 用到的第三方组件 ——", "-- Third-party components --"),
        ]
        for comp, lic, src in credits():
            lines.append(i18n.t("· %s（%s）  %s", "- %s (%s)  %s") % (comp, lic, src))
        lines += ["", i18n.t("完整许可与出处见程序目录下的《%s》。",
                             "Full licences: %s in the program folder.") % LICENSES]
        return "\n".join(lines)

    # ------------------------------------------------------- lifecycle
    def _check_last_run(self):
        try:
            dirty = os.path.isfile(self._run_marker)
            try:
                with open(self._run_marker, "w", encoding="utf-8") as f:
                    f.write("%d %s\n" % (os.getpid(), time.strftime("%Y-%m-%d %H:%M:%S")))
            except Exception as e:
                self.log("写运行标记失败: %s" % e)
            if not dirty:
                return
            self.log("上次没有正常退出（重启、崩溃或强制结束），先收拾残留。")
            try:
                import vdd as vd
                if vd.device_enabled() is True and not vd.find_vdd_adapter():
                    self.log("虚拟显示器驱动还开着，系统里却找不到它的屏，重启一次设备节点。")
                    vd.restart_device(log=self.log)
            except Exception as e:
                self.log("重启虚拟显示器设备节点失败: %s" % e, "err")
            try:
                import repair
                repair.release_display(disable_node=True, log=self.log)
            except Exception as e:
                self.log("收拾上次留下的虚拟屏失败: %s" % e, "err")
            self.session._display_applied = None
            self.session._display_used = False
            self.log("残留收拾完了。", "ok")
        finally:
            self._lastrun_done.set()

    def prepare_power_off(self):
        try:
            import repair
            ok, _notes = repair.release_display(disable_node=True, fast=True, log=self.log)
            if ok:
                self.log("关机前已经把虚拟屏摘下来、设备节点也禁用了。", "ok")
                try:
                    os.remove(self._run_marker)
                except OSError:
                    pass
        except Exception as e:
            self.log("关机前收拾虚拟屏失败: %s" % e, "err")

    def shutdown(self):
        self._closing = True
        self._auto_cancel.set()
        with self._lock:
            ev = self._ask_ev
            if ev is not None:
                ev.set()

        live = bool(self.streaming or self.busy or self.session.running)
        try:
            self.session.shutdown()
            if live:
                self.log("已停流，把虚拟屏从桌面摘下来了")
        except Exception as e:
            self.log("退出时结束会话失败: %s" % e, "err")

        try:
            mode = str(self.session.cfg.get("vdd_off_mode", "deep") or "deep")
            if mode == "deep" and (live or self._did_stream):
                import vdd as vd
                if vd.device_enabled() is True:
                    self.log("退出前把虚拟显示器设备节点禁用了。")
                    self._ok2(vd.set_enabled(False, log=self.log))
        except Exception as e:
            self.log("禁用虚拟显示器设备节点失败: %s" % e, "err")

        try:
            a = self.session.adb or self._adb
            if a is not None:
                if self.session.serial:
                    a.reverse_remove(self.session.serial, HOST_PORT)
                    a.reverse_remove(self.session.serial, INPUT_PORT)
                a.kill_server()
                self.session.adb = None
                self._adb = None
                self.log("已撤掉 adb 端口转发并关掉 adb 服务。")
        except Exception as e:
            self.log("清理 adb 时出错: %s" % e, "err")

        try:
            os.remove(self._run_marker)
        except OSError:
            pass
        self.log("收尾完成，退出。", "ok")
        applog.close()

    def reset_settings(self):
        try:
            p = st.path()
            if os.path.exists(p):
                os.remove(p)
        except Exception as e:
            self.log("删除设置文件失败: %s" % e, "err")
        self.settings = st.load()
        self._save()
        threading.Thread(target=self._sync_autostart, name="dx-autostart", daemon=True).start()
        self.refresh_env()
        self.log("设置已重置为默认值。", "ok")
        return True

    def start(self):
        self._auto_cancel.set()
        self.apply_to_cfg()
        self._save()
        self._run_exclusive("dx-start", self._start_work, stat="connecting")

    def _start_work(self):
        try:
            self._lastrun_done.wait(20)
            self.log("连接手机…")
            self.session.find_device()
            self.log("准备拓展屏…")
            self.session.apply_display()
            self.session.prepare_device()
            self.log("启动编码…")
            self.session.start_stream()
            self.streaming = True
            self.stat = "streaming"
            self._did_stream = True
            self.log("=== 投屏已开始：%s ===" % self.session.describe(), "ok")
        except Exception as e:
            self.stat = "ready"
            self.streaming = False
            self.log("开始失败: %s" % e, "err")
            self.log(traceback.format_exc().strip().splitlines()[-1], "err")

    def stop(self):
        self._auto_cancel.set()
        with self._lock:
            ev = self._ask_ev
            if ev is not None:
                ev.set()
        if self.stat == "stopping":
            return
        self.busy = True
        self.stat = "stopping"
        threading.Thread(target=self._stop_work, name="dx-stop", daemon=True).start()

    def _stop_work(self):
        try:
            self.session.stop()
            self.log("已停止：虚拟屏从桌面摘下，驱动保持就绪", "ok")
        except Exception as e:
            self.log("停止时出错: %s" % e, "err")
        finally:
            self.streaming = False
            self.stat = "stopped"
            with self._op_lock:
                self.busy = False

    def snapshot(self):
        stat_text = {
            "ready": i18n.t("就绪", "Ready"),
            "connecting": i18n.t("连接手机…", "Connecting..."),
            "streaming": i18n.t("投屏中", "Streaming"),
            "stopping": i18n.t("正在停止…", "Stopping..."),
            "stopped": i18n.t("已停止", "Stopped"),
        }.get(self.stat, "")
        return {
            "stat": self.stat,
            "statText": stat_text,
            "dot": self.dot,
            "note": self.note,
            "device": self.device,
            "metrics": dict(self.metrics),
            "gpu": self.gpu,
            "display": self.display,
            "driver": dict(self.driver),
            "streaming": self.streaming,
            "busy": self.busy,
            "summary": self.summary(),
            "form": self.form(),
            "lang": self.lang,
            "version": APP_VERSION,
            "date": APP_DATE,
            "seq": self.log_seq,
            "terms": self.terms_pending,
            "ask": self._ask_rec,
        }
