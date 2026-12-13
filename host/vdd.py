"""Virtual Display Driver (MttVDD): detect, install, uninstall, reload, toggle."""
import ctypes
import os
import re
import subprocess
import threading
import time

import i18n
import ps
import win_display as wd
from paths import ROOT, TOOLS, data_dir, popen

INSTALL_SCRIPT = os.path.join(TOOLS, "vdd_install.ps1")
UNINSTALL_SCRIPT = os.path.join(TOOLS, "vdd_uninstall.ps1")
VDD_SRC = os.path.join(TOOLS, "vdd", "vdd25", "VirtualDisplayDriver")
VDD_NEF = os.path.join(TOOLS, "vdd", "nefcon", "x64", "nefconw.exe")
VDD_SETTINGS_DIR = r"C:\VirtualDisplayDriver"

# Exit codes indicating PowerShell or its launcher died before running the script.
_NO_SCRIPT = (0xFFFF0000, -65536, 0xC0000142, -1073741502)

# Driver buffer ceiling: (<resolution> rows) x (<g_refresh_rate> values) must stay
# below upstream issue #254 (~100), or IddCxMonitorArrival fails with 0xC00000BB.
MAX_TARGET_MODES = 90

_LOOKALIKE_DESC = ("virtual display adapter", "virtual monitor")
_PNPUTIL_OK = frozenset(("started", "ok", "running", "已启动", "已启用"))
_PNPUTIL_OFF = frozenset(("disabled", "disconnected", "stopped", "problem", "error",
                          "unknown", "已禁用", "已停用", "已断开", "已停止", "未知"))


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def driver_files_present():
    return os.path.isdir(VDD_SETTINGS_DIR) and os.path.isfile(settings_path())


def stage_present():
    return os.path.isfile(os.path.join(VDD_SRC, "MttVDD.inf"))


def settings_path():
    return os.path.join(VDD_SETTINGS_DIR, "vdd_settings.xml")


def _is_foreign(adapter):
    if wd.is_foreign_display(adapter):
        return True
    low = (adapter.get("desc") or "").lower()
    return any(k in low for k in _LOOKALIKE_DESC)


def find_vdd_adapter(adapters=None):
    """Return the enum_adapters() entry for our MttVDD virtual display, or None."""
    if adapters is None:
        adapters = wd.enum_adapters()
    for a in adapters:
        if "mttvdd" in (a.get("id") or "").lower():
            return a
    for a in adapters:
        for m in (a.get("modes") or ()):
            mid = (m.get("id") or "").lower()
            if "mtt1337" in mid or "mttvdd" in mid:
                return a
    for a in adapters:
        low = (a.get("desc") or "").lower()
        if "virtual display driver" in low and not _is_foreign(a):
            return a
    return None


def live_name(adapters=None):
    """Return our adapter's Windows display name (e.g. \\\\.\\DISPLAY31), or ''."""
    a = find_vdd_adapter(adapters)
    return (a.get("name") or "") if a else ""


def foreign_adapters(adapters=None):
    """Virtual display adapters belonging to other software (MuMu, Parsec, ...)."""
    if adapters is None:
        adapters = wd.enum_adapters()
    out = []
    for a in adapters:
        low = (a.get("desc") or "").lower()
        if "virtual display" not in low and "virtual monitor" not in low:
            continue
        own = ("mttvdd" in (a.get("id") or "").lower()
               or ("virtual display driver" in low and not _is_foreign(a)))
        if not own:
            out.append({"name": a.get("name"), "desc": a.get("desc")})
    return out


def _pnputil_exe():
    return os.path.join(os.environ.get("SystemRoot") or r"C:\Windows",
                        "System32", "pnputil.exe")


def _decode_text(raw):
    for enc in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _read_text_file(path):
    try:
        with open(path, "rb") as f:
            return _decode_text(f.read())
    except OSError:
        return ""


def _parse_pnputil_display(text):
    """Parse `pnputil /enum-devices /class Display /ids` output for MttVDD nodes.

    Returns a list of {id, status, name} dicts, or None if a matching block's
    localized Status string could not be classified (caller falls back to PS).
    """
    rows = []
    for block in re.split(r"\r?\n\s*\r?\n", text):
        if "mttvdd" not in block.lower():
            continue
        fields = []
        for line in block.splitlines():
            if not line or line[0].isspace() or ":" not in line:
                continue
            k, v = line.split(":", 1)
            fields.append((k.strip(), v.strip()))
        if len(fields) < 2:
            continue
        iid = fields[0][1]
        desc = fields[1][1]
        status = None
        for k, v in fields[2:]:
            kl, vl = k.lower(), v.lower()
            if "status" in kl or "状态" in k:
                if vl in _PNPUTIL_OK:
                    status = "OK"
                elif vl in _PNPUTIL_OFF:
                    status = "Error"
                break
        if status is None:
            for _k, v in fields[2:]:
                vl = v.lower()
                if vl in _PNPUTIL_OK:
                    status = "OK"
                    break
                if vl in _PNPUTIL_OFF:
                    status = "Error"
                    break
        if status is None:
            return None
        rows.append({"id": iid, "status": status, "name": desc})
    return rows


def device_node_exists():
    """Return MttVDD PnP display device nodes as [{id, status, name}].

    Uses `pnputil /enum-devices /class Display /ids` (~30 ms) first and falls
    back to PowerShell Get-PnpDevice (~1.5-3 s) only if pnputil is unavailable
    or returns an unrecognised localized status string.
    """
    try:
        p = subprocess.run(
            [_pnputil_exe(), "/enum-devices", "/class", "Display", "/ids"],
            capture_output=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode == 0:
            parsed = _parse_pnputil_display(_decode_text(p.stdout or b""))
            if parsed is not None:
                return parsed
    except Exception:
        pass

    script = (
        "Get-PnpDevice -Class Display -ErrorAction SilentlyContinue | ForEach-Object { "
        "$h = Get-PnpDeviceProperty -InstanceId $_.InstanceId "
        "-KeyName 'DEVPKEY_Device_HardwareIds' -ErrorAction SilentlyContinue; "
        "$j = ''; if ($h -and $h.Data) { $j = ($h.Data -join ';') }; "
        "if ($j -match 'MttVDD') { "
        "$_.InstanceId + '|' + $_.Status + '|' + $_.FriendlyName } }")
    try:
        out = subprocess.run(
            [ps.exe() or "powershell.exe", "-NoProfile", "-Command", script],
            capture_output=True, text=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return []
    rows = []
    for line in out.splitlines():
        parts = line.strip().split("|")
        if len(parts) >= 3:
            rows.append({"id": parts[0], "status": parts[1], "name": parts[2]})
    return rows


def device_enabled():
    """True = node started, False = disabled, None = cannot tell."""
    rows = device_node_exists()
    if not rows:
        return None
    st = (rows[0].get("status") or "").strip().lower()
    return (st == "ok") if st else None


def status():
    """Status dict describing driver/device readiness for the UI."""
    adm = is_admin()
    node = device_node_exists()
    adapters = wd.enum_adapters()
    adapter = find_vdd_adapter(adapters)
    enabled = None
    if node:
        st = (node[0].get("status") or "").strip().lower()
        if st:
            enabled = st == "ok"
    files = driver_files_present()
    if adapter is not None:
        state = "ready"
    elif node:
        state = "node"
    elif files:
        state = "staged"
    elif stage_present():
        state = "download"
    else:
        state = "missing"
    return {
        "admin": adm,
        "state": state,          # missing | download | staged | node | ready
        "node": node,
        "enabled": enabled,
        "adapter": adapter,
        "files": files,
        "foreign": [] if adapter is not None else foreign_adapters(adapters),
    }


def _ps_single(s):
    return "'" + s.replace("'", "''") + "'"


def _ps_arg(s):
    return "'\"" + s.replace("'", "''") + "\"'"


def _tmp_ps1(tag):
    path = os.path.join(
        data_dir(), "tmp",
        "droidextend_vdd_%s_%d_%d.ps1" % (tag, os.getpid(), threading.get_ident()))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def _write_elevator(args, exe, tag):
    argv = ", ".join(_ps_arg(a) for a in args)
    body = (
        "$ErrorActionPreference = 'Stop'\r\n"
        "try {\r\n"
        "  $p = Start-Process -FilePath %s -Verb RunAs -Wait -PassThru "
        "-WorkingDirectory %s -ArgumentList @(%s)\r\n"
        "} catch {\r\n"
        "  [Console]::Error.WriteLine($_.Exception.Message)\r\n"
        "  exit 1223\r\n"
        "}\r\n"
        "if ($null -eq $p) { exit 1223 }\r\n"
        "exit $p.ExitCode\r\n" % (_ps_single(exe), _ps_single(ROOT), argv)
    )
    path = _tmp_ps1("elev_" + tag)
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write(body)
    return path


def _run_ps_file(script_path, extra_args, log_path, tag, log=None,
                 elevate=True, timeout=300):
    """Run a .ps1 script (elevating via UAC if needed) and return (code, text)."""
    log = log or (lambda m: None)
    try:
        if log_path and os.path.exists(log_path):
            os.remove(log_path)
    except OSError:
        pass
    exe = ps.exe()
    if not exe:
        return None, ps.hint()
    ps_args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script_path] + list(extra_args)
    launcher = None
    if elevate and not is_admin():
        try:
            launcher = _write_elevator(ps_args, exe, tag)
        except OSError as e:
            return None, i18n.t("无法准备提权脚本: %s",
                                "could not prepare the elevation script: %s") % e
        cmd = [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", launcher]
        log(i18n.t("正在请求管理员权限（请在弹窗中点击“是”）…",
                   "asking for administrator rights (please click \"Yes\")..."))
    else:
        cmd = [exe] + ps_args

    p = None
    try:
        p = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out, _ = p.communicate(timeout=timeout)
        code = p.returncode
        text = _decode_text(out or b"")
    except subprocess.TimeoutExpired:
        if p is not None:
            try:
                p.kill()
                p.communicate(timeout=5)
            except Exception:
                pass
        return "timeout", ""
    except Exception as e:
        return None, str(e)
    finally:
        if launcher:
            try:
                os.remove(launcher)
            except OSError:
                pass

    if log_path and os.path.isfile(log_path):
        file_text = _read_text_file(log_path)
        if file_text:
            text = file_text
    return code, text


def _run_ps1(body, tag, log=None, elevate=True, timeout=180):
    """Write an inline PowerShell snippet to a temp file and run it."""
    log_path = os.path.join(data_dir(), "vdd_off.log")
    try:
        script = _tmp_ps1(tag)
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(body.replace("__LOG__", _ps_single(log_path)))
    except OSError as e:
        return 1, "cannot write temp script: %s" % e
    try:
        code, text = _run_ps_file(script, (), log_path, tag, log=log,
                                  elevate=elevate, timeout=timeout)
        if code == "timeout":
            return 1, "timeout"
        if code is None:
            return 1, text
        return code, text
    finally:
        try:
            os.remove(script)
        except OSError:
            pass


def install(elevate=True, log=None):
    """Run tools/vdd_install.ps1 (elevating once via UAC if needed)."""
    log = log or (lambda m: None)
    if not stage_present():
        return False, i18n.t("驱动文件缺失（tools\\vdd\\vdd25\\VirtualDisplayDriver）",
                             "driver files missing (tools\\vdd\\vdd25\\VirtualDisplayDriver)")
    if not os.path.isfile(INSTALL_SCRIPT):
        return False, i18n.t("安装脚本缺失: %s", "install script missing: %s") % INSTALL_SCRIPT
    if not os.path.isfile(VDD_NEF):
        return False, i18n.t("nefcon 缺失: %s", "nefcon missing: %s") % VDD_NEF

    log_path = os.path.join(data_dir(), "vdd_install.log")
    args = ["-Src", VDD_SRC, "-Nef", VDD_NEF, "-Dest", VDD_SETTINGS_DIR, "-Log", log_path]
    code, text = _run_ps_file(INSTALL_SCRIPT, args, log_path, "install",
                              log=log, elevate=elevate, timeout=600)
    if code == "timeout":
        return False, i18n.t("安装超时", "the install timed out")
    if code is None:
        return False, i18n.t("安装启动失败: %s", "could not start the install: %s") % text

    log("安装脚本退出码 = %s" % code)
    if "canceled by the user" in text or code == 1223:
        return False, i18n.t("UAC 被取消 —— 需要点“是”才能安装虚拟显示器驱动。\n\n",
                             "The UAC prompt was cancelled -- you have to click "
                             "\"Yes\" to install the virtual display driver.\n\n") + text
    if code == 2:
        return False, i18n.t("安装脚本检测到没有管理员权限。\n\n",
                             "The install script found no administrator rights.\n\n") + text
    if code == 3:
        return False, i18n.t(
            "安装脚本找不到驱动文件或 nefcon。\n这通常意味着安装不完整，重装一次 DroidExtend 即可。\n\n",
            "The install script cannot find the driver files or nefcon.\n"
            "That usually means an incomplete install -- installing DroidExtend again fixes it.\n\n"
        ) + text

    done = "=== VDD install done ===" in text
    if not text.strip():
        return False, i18n.t(
            "安装脚本一行日志都没有留下（退出码 %s）—— 它根本没跑起来。\n\n"
            "常见的三种原因：\n"
            "  * UAC 窗口没有弹出来，或者被点了“否”；\n"
            "  * 安全软件（360、火绒、电脑管家…）拦下了提权的 PowerShell；\n"
            "  * 这台机器的 Windows PowerShell 组件缺失或损坏。\n\n%s",
            "The install script left no log at all (exit code %s) -- it never ran.\n\n"
            "The three usual reasons:\n"
            "  * the UAC prompt never appeared, or it was declined;\n"
            "  * a security suite (360, Huorong, PC Manager...) blocked the elevated PowerShell;\n"
            "  * this Windows image has a broken or missing PowerShell component.\n\n%s"
        ) % (code, ps.hint())

    ok = code == 0 and done
    if not ok and done and code in _NO_SCRIPT:
        ok = status()["state"] in ("ready", "node")

    if not ok:
        tail = "\n".join([l for l in text.strip().splitlines() if l.strip()][-12:])
        msg = i18n.t("驱动安装未成功（退出码 %s）。日志末尾：\n\n%s\n",
                     "The driver was not installed (exit code %s). End of the log:\n\n%s\n") % (code, tail)
        if code in _NO_SCRIPT:
            msg += "\n" + ps.hint()
        return False, msg
    return True, text


def uninstall(elevate=True, log=None):
    """Remove our device node and driver package while preserving user mode table."""
    log = log or (lambda m: None)
    if not os.path.isfile(UNINSTALL_SCRIPT):
        return False, i18n.t("卸载脚本缺失: %s", "uninstall script missing: %s") % UNINSTALL_SCRIPT
    if not os.path.isfile(VDD_NEF):
        return False, i18n.t("nefcon 缺失: %s", "nefcon missing: %s") % VDD_NEF

    log_path = os.path.join(data_dir(), "vdd_uninstall.log")
    code, text = _run_ps_file(UNINSTALL_SCRIPT, ["-Nef", VDD_NEF, "-Log", log_path],
                              log_path, "uninstall", log=log, elevate=elevate, timeout=300)
    if code == "timeout":
        return False, i18n.t("卸载超时", "the uninstall timed out")
    if code is None:
        return False, i18n.t("卸载启动失败: %s", "could not start the uninstall: %s") % text

    log("卸载脚本退出码 = %s" % code)
    if "canceled by the user" in text or code == 1223:
        return False, i18n.t("UAC 被取消 —— 需要点“是”才能卸载虚拟显示器驱动。\n\n",
                             "The UAC prompt was cancelled -- you have to click \"Yes\" to remove "
                             "the virtual display driver.\n\n") + text
    if code == 2 or "not running as administrator" in text:
        return False, i18n.t("卸载脚本检测到没有管理员权限。\n\n",
                             "The uninstall script found no administrator rights.\n\n") + text
    if code == 3:
        return False, i18n.t(
            "卸载脚本找不到 nefcon。\n这通常意味着安装不完整，重装一次 DroidExtend 即可。\n\n",
            "The uninstall script cannot find nefcon.\n"
            "That usually means an incomplete install -- installing DroidExtend again fixes it.\n\n"
        ) + text
    if code == 4:
        return False, i18n.t(
            "设备节点没能删掉（可能被别的程序占着）。先停掉投屏、关掉远程软件和"
            "虚拟机，或者重启一次再试。\n\n",
            "The device node could not be removed (something may be holding it). "
            "Stop streaming, close remote-desktop and virtual-machine software, or "
            "reboot and try again.\n\n") + text
    if code == 5:
        return False, i18n.t(
            "设备节点删掉了，但驱动包还在。重启一次电脑后再试，或者到设备管理器里"
            "手动卸载 MttVDD。\n\n",
            "The device node is gone but the driver package is still there. Reboot "
            "and try again, or remove MttVDD by hand in Device Manager.\n\n") + text

    done = "=== VDD uninstall done ===" in text
    if not text.strip() and code in _NO_SCRIPT:
        return False, i18n.t(
            "卸载脚本一行日志都没有留下（退出码 %s）—— 它根本没跑起来。\n\n%s",
            "The uninstall script left no log at all (exit code %s) -- it never ran.\n\n%s"
        ) % (code, ps.hint())

    if not ((code == 0) or done):
        tail = "\n".join([l for l in text.strip().splitlines() if l.strip()][-12:])
        return False, i18n.t("驱动没卸载干净（退出码 %s）。日志末尾：\n\n%s\n",
                             "The driver was not fully removed (exit code %s). End of the log:\n\n%s\n"
                             ) % (code, tail)
    log("驱动已卸载（%s 目录和里面的分辨率表都保留着）" % VDD_SETTINGS_DIR)
    return True, text


# ----------------------------------------------------------- mode table XML

def target_mode_count(text):
    if "</resolutions>" not in text:
        return None
    rows = re.findall(r"<resolution(?:\s[^>]*)?>.*?</resolution>", text, re.S)
    rates = re.findall(r"<g_refresh_rate>\s*(\d+)\s*</g_refresh_rate>", text)
    return len(rows) * max(1, len(rates))


def mode_room(text):
    rates = re.findall(r"<g_refresh_rate>\s*\d+\s*</g_refresh_rate>", text)
    per = max(1, len(rates))
    rows = len(re.findall(r"<resolution(?:\s[^>]*)?>.*?</resolution>", text, re.S))
    return max(0, MAX_TARGET_MODES // per - rows), per


def declared_modes():
    """Return (sorted [(w, h)], sorted [hz]) from vdd_settings.xml, or (None, None)."""
    path = settings_path()
    if not os.path.isfile(path):
        return None, None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None, None
    sizes = set()
    for row in re.findall(r"<resolution(?:\s[^>]*)?>(.*?)</resolution>", text, re.S):
        w = re.search(r"<width>\s*(\d+)", row)
        h = re.search(r"<height>\s*(\d+)", row)
        if w and h:
            sizes.add((int(w.group(1)), int(h.group(1))))
    rates = sorted({int(r) for r in re.findall(r"<g_refresh_rate>\s*(\d+)", text)})
    return (sorted(sizes), rates) if sizes else (None, None)


def add_resolution(width, height, hz=60):
    """Append (width, height, hz) to vdd_settings.xml while enforcing MAX_TARGET_MODES.

    Returns True if changed, False if already present, None if unwritable/full.
    """
    path = settings_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    if re.search(r"<width>\s*%d\s*</width>\s*<height>\s*%d\s*</height>" % (int(width), int(height)),
                 text):
        return False
    if "</resolutions>" not in text:
        return None

    room, _per = mode_room(text)
    while room <= 0:
        old = re.search(r'[ \t]*<resolution\s+auto="1"[^>]*>.*?</resolution>[ \t]*\n', text, re.S)
        if not old:
            return None
        text = text[:old.start()] + text[old.end():]
        room, _per = mode_room(text)

    row = ('        <resolution auto="1"><width>%d</width><height>%d</height>'
           '<refresh_rate>%d</refresh_rate></resolution>\n' % (int(width), int(height), int(hz)))
    text = text.replace("</resolutions>", row + "    </resolutions>", 1)
    if (target_mode_count(text) or 0) > MAX_TARGET_MODES:
        return None
    try:
        tmp = path + ".new"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        return None
    return True


# ----------------------------------------------------------- PnP device control

_PS_FIND_MTTVDD = r"""$ErrorActionPreference = 'Continue'
$log = __LOG__
function Say($m) { if ($log) { try { Add-Content -LiteralPath $log -Value $m -Encoding UTF8 } catch { } } }
Say 'begin'
$ids = @()
Get-PnpDevice -Class Display -ErrorAction SilentlyContinue | ForEach-Object {
    $h = Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName 'DEVPKEY_Device_HardwareIds' -ErrorAction SilentlyContinue
    $j = ''
    if ($h -and $h.Data) { $j = ($h.Data -join ';') }
    if ($j -match 'MttVDD') { $ids += $_.InstanceId }
}
if (-not $ids) { Say 'no-node'; exit 4 }
"""

_RELOAD_PS = _PS_FIND_MTTVDD + r"""foreach ($id in $ids) {
    Say ('node ' + $id)
    Disable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 700
    Enable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction SilentlyContinue
}
Say 'done'
exit 0
"""

_RESTART_PS = _PS_FIND_MTTVDD + r"""$bad = 0
foreach ($id in $ids) {
    Say ('node ' + $id)
    $out = & pnputil /restart-device $id 2>&1
    Say ('pnputil rc=' + $LASTEXITCODE + ' ' + ($out -join ' '))
    if ($LASTEXITCODE -ne 0) {
        Say 'fallback disable/enable'
        Disable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 700
        Enable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction SilentlyContinue
    }
    $d = Get-PnpDevice -InstanceId $id -ErrorAction SilentlyContinue
    if (-not $d -or $d.Status -ne 'OK') { $bad = 1; Say 'node not OK afterwards' }
}
if ($bad) { Say 'failed'; exit 5 }
Say 'done'
exit 0
"""

_TOGGLE_PS = _PS_FIND_MTTVDD + r"""$bad = 0
foreach ($id in $ids) {
    if ('__ACTION__' -eq 'disable') {
        Disable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction SilentlyContinue
    } else {
        Enable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 500
    $d = Get-PnpDevice -InstanceId $id -ErrorAction SilentlyContinue
    if ('__ACTION__' -eq 'disable') {
        if ($d -and $d.Status -eq 'OK') { $bad++ }
    } else {
        if (-not $d -or $d.Status -ne 'OK') { $bad++ }
    }
    if ($d) { Say ($id + '|' + $d.Status) } else { Say ($id + '|gone') }
}
if ($bad -gt 0) { exit 5 }
Say 'done'
exit 0
"""


def wait_adapter(timeout=25.0):
    """Poll until our adapter enumerates again. Returns adapter row or None."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        a = find_vdd_adapter()
        if a is not None:
            return a
        time.sleep(0.3)
    return None


def wait_gone(timeout=15.0):
    """Poll until our adapter is no longer enumerable. Returns (gone, seconds)."""
    t0 = time.monotonic()
    end = t0 + timeout
    while time.monotonic() < end:
        if find_vdd_adapter() is None:
            return True, time.monotonic() - t0
        time.sleep(0.3)
    return False, time.monotonic() - t0


def reload_modes(want=None, log=None, timeout=30.0):
    """Disable/enable the node so MttVDD re-reads vdd_settings.xml."""
    log = log or (lambda m: None)
    t0 = time.monotonic()
    code, _text = _run_ps1(_RELOAD_PS, "reload", log=log)
    if code == 1223:
        return False, None
    if code == 4:
        log(i18n.t("找不到虚拟屏的设备节点，驱动可能没装好",
                   "cannot find the virtual display's device node -- the driver may not be installed properly"))
        return False, None
    a = wait_adapter(timeout=timeout)
    if a is None:
        return False, None
    name = a.get("name")
    if want is None:
        log(i18n.t("驱动已重启，模式表重新读过了（%.1f 秒）",
                   "the driver was restarted and re-read its mode table (%.1f s)")
            % (time.monotonic() - t0))
        return True, name
    w, h = int(want[0]), int(want[1])
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            modes = wd.available_modes(name)
        except Exception:
            modes = []
        if any(m[0] == w and m[1] == h for m in modes):
            log(i18n.t("驱动已重启，现在真的能给出 %dx%d（%.1f 秒）",
                       "the driver restarted and now really offers %dx%d (%.1f s)")
                % (w, h, time.monotonic() - t0))
            return True, name
        a2 = find_vdd_adapter()
        if a2 and a2.get("name") and a2.get("name") != name:
            name = a2["name"]
        time.sleep(0.5)
    return False, name


def restart_device(log=None):
    """Restart our device node. Returns (ok, text)."""
    code, text = _run_ps1(_RESTART_PS, "restart", log=log)
    if code == 1223:
        return False, i18n.t(
            "UAC 被取消 —— 设备没有重启，改过的设置要等下次开机才生效。",
            "The UAC prompt was cancelled -- the device was not restarted, so the "
            "change waits for the next boot.")
    if code == 0:
        if not text:
            text = i18n.t(
                "设备已重启（退出码 0；提权进程的日志读不到，不影响结果）",
                "device restarted (exit code 0; the elevated child's log was not "
                "readable, which does not change the result)")
        return True, text
    return False, text


def set_enabled(on, log=None):
    """Enable or disable our device node via PowerShell (with UAC if needed)."""
    log = log or (lambda m: None)
    on = bool(on)
    body = _TOGGLE_PS.replace("__ACTION__", "enable" if on else "disable")
    code, text = _run_ps1(body, "toggle", log=log)
    if code == 1223:
        if on:
            return False, i18n.t(
                "UAC 被取消 —— 虚拟屏没有重新启用，投屏起不来。",
                "The UAC prompt was cancelled -- the virtual display was not switched "
                "back on, so streaming cannot start.")
        return False, i18n.t(
            "UAC 被取消 —— 虚拟屏没有关掉，它还在系统里。",
            "The UAC prompt was cancelled -- the virtual display is still there.")
    if code == 4:
        return False, i18n.t(
            "找不到虚拟屏的设备节点，可能驱动还没装好。",
            "Cannot find the virtual display's device node -- the driver may not be installed properly.")
    if code not in (0, 5):
        return False, text or i18n.t(
            "切换设备状态失败（退出码 %d）", "could not toggle the device (exit code %d)") % code
    if on:
        if wait_adapter(timeout=25.0) is None:
            return False, i18n.t(
                "设备已启用，但虚拟屏没有重新出现。",
                "The device was enabled but the virtual display did not come back.")
        log(i18n.t("虚拟屏已重新启用", "the virtual display is back on"))
        return True, text
    gone, secs = wait_gone(timeout=20.0)
    if not gone:
        if device_enabled() is False:
            log(i18n.t(
                "虚拟屏的设备节点已禁用；这块屏要等系统松手（或下次开机）才从列表里消失",
                "the device node is disabled; the screen stays in the list until the "
                "system lets go of it, and is not there at the next boot"))
            return True, text
        return False, i18n.t(
            "设备已禁用，但虚拟屏还在（%.0f 秒内没消失）。",
            "The device was disabled but the virtual display is still there after %.0f s.") % secs
    log(i18n.t("虚拟屏已彻底关闭（%.1f 秒）：设备节点已禁用，重启也不会自己回来",
               "the virtual display is switched off for real (%.1f s): the device "
               "node is disabled, so it will not come back at the next boot") % secs)
    return True, text


def pnputil(action, instance_id, timeout=15.0):
    """Run pnputil against one device node. Returns (returncode, output)."""
    try:
        p = subprocess.run([_pnputil_exe(), action, instance_id], capture_output=True,
                           timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return 1, str(e)
    out = _decode_text(p.stdout or b"") + _decode_text(p.stderr or b"")
    return p.returncode, out.strip()


def set_enabled_fast(on, wait=0.0, log=None, ids=None, allow_fallback=True):
    """Fast device toggle via pnputil (~30 ms disable, ~1 s enable)."""
    log = log or (lambda m: None)
    on = bool(on)
    if ids is None:
        ids = [r.get("id") for r in device_node_exists() if r.get("id")]
    ids = [i for i in ids if i]
    if not ids:
        if not allow_fallback:
            return False, "no MttVDD device node found"
        return set_enabled(on, log=log)
    action = "/enable-device" if on else "/disable-device"
    ok = True
    text = ""
    for iid in ids:
        rc, text = pnputil(action, iid, timeout=5.0 if not allow_fallback else 15.0)
        if rc != 0:
            ok = False
    if not ok:
        if not allow_fallback:
            return False, text
        log(i18n.t("pnputil 没能切换设备状态，改用 PowerShell 再试一次。",
                   "pnputil could not switch the device; trying PowerShell instead."))
        return set_enabled(on, log=log)
    if wait > 0:
        if on:
            if wait_adapter(timeout=wait) is None:
                return False, i18n.t("设备已启用，但虚拟屏没有重新出现。",
                                     "The device was enabled but the virtual display did not come back.")
        else:
            gone, _secs = wait_gone(timeout=wait)
            if not gone and device_enabled() is not False:
                return False, i18n.t("设备已禁用，但虚拟屏还在。",
                                     "The device was disabled but the virtual display is still there.")
    return True, text


def summary_line(st):
    return {
        "missing": i18n.t("未准备驱动文件", "driver files not staged"),
        "download": i18n.t("驱动文件就绪，尚未安装", "driver files ready, not installed yet"),
        "staged": i18n.t("已复制到 C:\\VirtualDisplayDriver，等待安装设备",
                         "copied to C:\\VirtualDisplayDriver, waiting for the device"),
        "node": i18n.t("设备节点存在，但屏幕未激活", "device node present, but the screen is not active"),
        "ready": i18n.t("虚拟显示器已就绪", "virtual display ready"),
    }.get(st["state"], st["state"])
