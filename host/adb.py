"""Thin wrapper around the bundled adb.exe plus USB/port diagnostics."""
import ctypes
import os
import re
import subprocess

import i18n
import ps
from paths import TOOLS, adb_exe, popen

_ADB_TMP = os.path.join(TOOLS, "tmp")
_ADB_ENV_CACHE = None


def _env():
    """Cached process environment pointing TMP/TEMP at a writable tools\\tmp dir."""
    global _ADB_ENV_CACHE
    if _ADB_ENV_CACHE is not None:
        return _ADB_ENV_CACHE
    e = dict(os.environ)
    try:
        os.makedirs(_ADB_TMP, exist_ok=True)
        e["TMP"] = _ADB_TMP
        e["TEMP"] = _ADB_TMP
    except Exception:
        pass
    _ADB_ENV_CACHE = e
    return e


class AdbError(RuntimeError):
    pass


_DEVICE_STATES = frozenset({
    "device", "offline", "unauthorized", "bootloader", "recovery",
    "sideload", "connecting", "authorizing", "unknown", "no", "host",
    "rescue", "fastboot", "no permissions",
})


class Adb:
    def __init__(self, exe=None):
        self.exe = exe or adb_exe()
        if not self.exe:
            raise AdbError(i18n.t("adb.exe 未找到（tools/platform-tools/adb.exe）",
                                  "adb.exe not found (tools/platform-tools/adb.exe)"))
        self.last_devices_out = ""

    def run(self, *args, **kw):
        timeout = kw.pop("timeout", 20)
        cmd = [self.exe] + [str(a) for a in args]
        p = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=_env())
        try:
            out, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            raise AdbError(i18n.t("adb %s 超时", "adb %s timed out")
                           % (args[0] if args else ""))
        return p.returncode, (out or b"").decode("utf-8", "replace")

    def version(self):
        try:
            _, out = self.run("version", timeout=10)
            m = re.search(r"version ([\d.]+)", out)
            return m.group(1) if m else (out.strip().splitlines()[:1] or ["?"])[0]
        except Exception:
            return "?"

    def kill_server(self):
        return self.run("kill-server", timeout=10)

    def devices(self):
        """Return list of {'serial','state','label',...} dicts (skips daemon banners)."""
        _, out = self.run("devices", "-l", timeout=25)
        self.last_devices_out = out
        rows = []
        seen_header = False
        for raw in out.splitlines():
            line = raw.strip()
            if not line or line.startswith("*"):
                continue
            if line.lower().startswith("list of devices attached"):
                seen_header = True
                continue
            if not seen_header and "daemon" in line.lower():
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            if len(parts) >= 3 and parts[1] == "no" and parts[2].startswith("permissions"):
                state = "no permissions"
                rest = parts[3:]
            else:
                state = parts[1] if parts[1] in _DEVICE_STATES else "?"
                rest = parts[2:]
            rec = {"serial": parts[0], "state": state, "raw": line}
            for tok in rest:
                if ":" in tok:
                    k, v = tok.split(":", 1)
                    rec[k] = v
            rec["label"] = "%s  [%s]  %s" % (rec.get("model", rec["serial"]),
                                             rec["state"], rec["serial"])
            rows.append(rec)
        return rows

    def shell(self, serial, *args, **kw):
        return self.run(*(["-s", serial, "shell"] + list(args)), **kw)

    def reverse(self, serial, remote, local=None):
        local = local if local is not None else remote
        return self.run("-s", serial, "reverse", "tcp:%d" % remote, "tcp:%d" % local, timeout=20)

    def reverse_remove(self, serial, remote):
        args = (["-s", serial] if serial else []) + ["reverse", "--remove", "tcp:%d" % remote]
        return self.run(*args, timeout=15)

    def reverse_remove_all(self, serial=None):
        args = (["-s", serial] if serial else []) + ["reverse", "--remove-all"]
        return self.run(*args, timeout=15)

    def install(self, serial, apk, reinstall=True):
        args = ["-s", serial, "install"]
        if reinstall:
            args.append("-r")
        args.append(apk)
        rc, out = self.run(*args, timeout=180)
        ok = rc == 0 and "Success" in out
        if not ok and "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in out:
            self.uninstall(serial)
            rc, out = self.run(*args, timeout=180)
            ok = rc == 0 and "Success" in out
        return ok, out

    def uninstall(self, serial, package="com.droidextend"):
        rc, out = self.run("-s", serial, "uninstall", package, timeout=90)
        return rc == 0 and "Success" in out, out

    def is_installed(self, serial, package="com.droidextend"):
        _, out = self.run("-s", serial, "shell", "pm", "path", package, timeout=20)
        return "package:" in out

    def installed_version(self, serial, package="com.droidextend"):
        """Return (versionCode, versionName), or (None, None) if not installed/unreadable."""
        rc, out = self.run("-s", serial, "shell", "dumpsys", "package", package, timeout=30)
        if rc != 0 or "Unable to find package" in out:
            return None, None
        m_code = re.search(r"versionCode=(\d+)", out)
        m_name = re.search(r"versionName=([^\s]+)", out)
        return (int(m_code.group(1)) if m_code else None,
                m_name.group(1) if m_name else None)

    def start_app(self, serial, component="com.droidextend/.MainActivity"):
        return self.run("-s", serial, "shell", "am", "start", "-n", component, timeout=25)

    def force_stop(self, serial, package="com.droidextend"):
        return self.run("-s", serial, "shell", "am", "force-stop", package, timeout=20)

    def screen_portrait(self, serial, phys_size=None):
        """True while the display is taller than it is wide (None if unknown)."""
        try:
            rc, out = self.run("-s", serial, "shell",
                               "dumpsys window displays | grep -m2 -E 'init=|cur='",
                               timeout=20)
        except Exception:
            rc, out = 1, ""
        if rc == 0:
            m = re.search(r"cur=(\d+)x(\d+)", out)
            if m:
                w, h = int(m.group(1)), int(m.group(2))
                if w != h:
                    return h > w
        try:
            rc, out = self.run("-s", serial, "shell",
                               "dumpsys input | grep -m1 SurfaceOrientation",
                               timeout=20)
        except Exception:
            return None
        if rc != 0:
            return None
        m = re.search(r"SurfaceOrientation:\s*(\d+)", out)
        if not m:
            return None
        size = phys_size or self.physical_size(serial)
        if not size or size[0] == size[1]:
            return None
        return (size[1] > size[0]) != (int(m.group(1)) % 2 == 1)

    def physical_size(self, serial):
        rc, out = self.run("-s", serial, "shell", "wm", "size", timeout=20)
        if rc != 0:
            return None
        m = (re.search(r"Physical size:\s*(\d+)\s*x\s*(\d+)", out)
             or re.search(r"Override size:\s*(\d+)\s*x\s*(\d+)", out)
             or re.search(r"(\d+)\s*x\s*(\d+)", out))
        if not m:
            return None
        w, h = int(m.group(1)), int(m.group(2))
        return (w, h) if (w > 0 and h > 0) else None


# ------------------------------------------------------------- diagnostics
PORTS = (27183, 27184)
HDC_PORT = 8710
DRIVER_URL = "https://developer.android.com/studio/run/win-usb"
_ANDROID_HINT = re.compile(
    r"android|adb|\bphone\b|mtp|composite|便携设备|未知设备|unknown device", re.I)


def _powershell(script, timeout=30):
    exe = ps.exe()
    if not exe:
        return ""
    p = None
    try:
        p = popen([exe, "-NoProfile", "-NonInteractive", "-Command", script],
                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out, _ = p.communicate(timeout=timeout)
        return (out or b"").decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        if p is not None:
            try:
                p.kill()
                p.communicate(timeout=3)
            except Exception:
                pass
        return ""
    except Exception:
        return ""


def _diag_snapshot(ports=PORTS + (HDC_PORT,)):
    """Collect ports, hdc processes, and problem PnP devices in ONE PowerShell call."""
    lst = ",".join(str(p) for p in ports)
    script = (
        "Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | "
        "Where-Object { @(%s) -contains $_.LocalPort } | ForEach-Object { "
        "$n = (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName; "
        "Write-Output \"PORT|$($_.LocalPort)|$($_.OwningProcess)|$n\" }; "
        "Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^(hdc|hdb)' } | "
        "ForEach-Object { Write-Output \"HDC|$($_.ProcessName)|$($_.Id)\" }; "
        "Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.Status -ne 'OK' } | "
        "ForEach-Object { Write-Output \"PNP|$($_.Status)|$($_.Class)|$($_.FriendlyName)\" }" % lst
    )
    res = {"ports": {}, "hdc": [], "pnp": []}
    for line in _powershell(script).splitlines():
        parts = line.strip().split("|")
        if len(parts) == 4 and parts[0] == "PORT" and parts[1].isdigit():
            res["ports"][int(parts[1])] = "%s (pid %s)" % (parts[3] or "?", parts[2])
        elif len(parts) == 3 and parts[0] == "HDC" and parts[1]:
            res["hdc"].append("%s (pid %s)" % (parts[1], parts[2]))
        elif len(parts) == 4 and parts[0] == "PNP" and parts[1]:
            res["pnp"].append((parts[1], parts[2], parts[3]))
    return res


def diagnose_host(ports=PORTS):
    """Single-shell host diagnostic bundle for core.diagnose()."""
    snap = _diag_snapshot(tuple(ports) + (HDC_PORT,))
    probs = [r for r in snap["pnp"] if _ANDROID_HINT.search(r[2] or "")]
    procs = snap["hdc"]
    holder = snap["ports"].get(HDC_PORT, "")
    hdc_msg = ""
    if procs or holder:
        if procs and holder:
            detail = "检测到华为的 hdc（%s）且端口 %d 被占" % ("、".join(procs), HDC_PORT)
        elif procs:
            detail = "检测到华为的 hdc 进程正在运行（%s）" % "、".join(procs)
        else:
            detail = "检测到 hdc 端口 %d 被占用（%s）" % (HDC_PORT, holder)
        hdc_msg = i18n.t(
            "%s：hdc 会把设备从 adb 手里抢走，插着线也看不到手机。"
            "先退出 DevEco Studio / 华为电脑管家 / HiSuite 并结束 hdc 进程，再重新插拔数据线。",
            "Huawei hdc conflict detected (%s): hdc takes the USB device away from adb. "
            "Quit DevEco Studio / Huawei PC Manager / HiSuite, end hdc, then replug the cable."
        ) % detail
    return {
        "ports": {p: snap["ports"].get(p) for p in ports},
        "hdc_conflict": hdc_msg,
        "android_problems": probs,
    }


def port_listeners(ports=PORTS):
    return {p: v for p, v in _diag_snapshot(ports)["ports"].items() if p in ports}


def phone_info(adb, serial):
    info = {}
    try:
        _, out = adb.run("-s", serial, "shell", "getprop", timeout=25)
    except Exception:
        return info
    want = ("ro.product.manufacturer", "ro.product.model", "ro.product.brand",
            "ro.build.version.release", "ro.build.version.sdk",
            "ro.build.version.harmonyos", "ro.build.version.emui",
            "hw_sc.build.platform.version")
    for line in out.splitlines():
        m = re.match(r"\[(.+?)\]\s*:\s*\[(.*?)\]", line.strip())
        if m and m.group(1) in want and m.group(2):
            info[m.group(1)] = m.group(2)
    return info


def describe_phone(info, serial=""):
    if not info:
        return serial
    name = " ".join(b for b in (info.get("ro.product.manufacturer", ""),
                                info.get("ro.product.model", "")) if b) or serial
    os_name = (info.get("ro.build.version.harmonyos")
               or info.get("hw_sc.build.platform.version") or "")
    if os_name:
        os_bit = os_name if os_name.lower().startswith("harmony") else ("HarmonyOS %s" % os_name)
    elif info.get("ro.build.version.emui"):
        os_bit = "EMUI %s" % info["ro.build.version.emui"]
    else:
        os_bit = "Android %s" % info.get("ro.build.version.release", "?")
    sdk = info.get("ro.build.version.sdk", "")
    return "%s · %s%s" % (name, os_bit, (" (API %s)" % sdk) if sdk else "")


def install_hint(out):
    """Evaluate localized install-failure guidance lazily at call time."""
    text = (out or "").upper()
    if "INSTALL_FAILED_VERIFICATION_FAILURE" in text:
        return i18n.t(
            "华为/鸿蒙的「纯净模式」拦下了安装：到 设置 → 系统和更新 → 纯净模式 里关掉（或允许本次安装），再试一次。",
            "Huawei/HarmonyOS 'Pure mode' blocked the install. Turn it off under Settings -> System and updates -> Pure mode and retry.")
    if "INSTALL_FAILED_USER_RESTRICTED" in text:
        return i18n.t(
            "手机上的安装限制（纯净模式 / 家长控制 / 应用锁）拦下了安装，先解除限制再试。",
            "An install restriction on the phone blocked it -- lift the restriction and retry.")
    if "INSTALL_FAILED_INSUFFICIENT_STORAGE" in text:
        return i18n.t("手机存储空间不够，清出几百 MB 再试。",
                      "The phone is out of storage -- free a few hundred MB and retry.")
    return ""


def usb_mode_hint(devices, problems=None):
    if devices:
        return ""
    probs = problems if problems is not None else [
        r for r in _diag_snapshot(())["pnp"] if _ANDROID_HINT.search(r[2] or "")]
    if probs:
        return i18n.t(
            "设备管理器里有 %d 个无法识别的设备，看着像这台手机：%s。多半是缺 USB 驱动。",
            "Device Manager lists %d unrecognised devices matching this phone: %s. Likely missing USB driver."
        ) % (len(probs), "、".join(p[2] for p in probs[:3]))
    return i18n.t(
        "没有检测到手机。最常见的原因是手机插上后停在「仅充电」模式："
        "下拉通知栏，把「USB 用途」改成「传输文件 / MTP」，adb 才能看到它。",
        "No phone detected. Check that USB mode is set to 'File transfer / MTP' instead of 'Charge only'.")


def bundled_driver_dir():
    d = os.path.join(TOOLS, "usb_driver")
    return d if os.path.isdir(d) else None


def install_usb_driver():
    d = bundled_driver_dir()
    if not d:
        return False, i18n.t(
            "本程序没有随包提供 USB 驱动（授权原因），请从这里下载安装：%s",
            "This build does not bundle the USB driver (licensing); download it from: %s") % DRIVER_URL
    inf = os.path.join(d, "android_winusb.inf")
    if not os.path.exists(inf):
        return False, i18n.t("随包驱动目录里没有 android_winusb.inf：%s",
                             "android_winusb.inf missing in: %s") % d
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "pnputil.exe", '/add-driver "%s" /install' % inf, None, 1)
        if rc > 32:
            return True, i18n.t("已请求管理员权限安装驱动，装完请重新插拔数据线",
                                "Elevation requested -- replug the USB cable after install finishes")
    except Exception:
        pass
    return False, i18n.t("提权被取消，驱动没有安装", "Elevation was cancelled")
