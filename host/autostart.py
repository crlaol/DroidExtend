"""Windows autostart via elevated Scheduled Task (HKCU Run key fallback)."""
import os
import subprocess
import sys

try:
    import winreg
except ImportError:
    winreg = None

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "DroidExtend"
TASK_NAME = "DroidExtend"
CNW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _host_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _quote_arg(s):
    s = str(s)
    if not s or any(ch in s for ch in ' \t"'):
        return '"%s"' % s.replace('"', '\\"')
    return s


def command(extra=None):
    """Command line written to Scheduled Task / HKCU Run."""
    args = [str(a) for a in (extra or [])]
    if getattr(sys, "frozen", False):
        parts = [os.path.abspath(sys.executable)] + args
    else:
        exe = sys.executable or "python.exe"
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(pyw):
            exe = pyw
        parts = [exe, os.path.join(_host_dir(), "webui", "main.py")] + args
    # Always quote executable/script path; keep flags unquoted unless spaced.
    out = ['"%s"' % parts[0]]
    for i, a in enumerate(parts[1:], 1):
        out.append('"%s"' % a if (i == 1 and not getattr(sys, "frozen", False)) else _quote_arg(a))
    return " ".join(out)


def _run(args, timeout=15):
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=CNW)
        return p.returncode, (p.stdout + p.stderr).decode("mbcs", "replace")
    except Exception as e:
        return -1, "%s: %s" % (type(e).__name__, e)


def task_exists():
    code, _ = _run(["schtasks", "/Query", "/TN", TASK_NAME])
    return code == 0


def _write_task(extra=None):
    cmd = command(extra)
    code, out = _run(["schtasks", "/Create", "/F", "/SC", "ONLOGON",
                      "/TN", TASK_NAME, "/RL", "HIGHEST", "/TR", cmd])
    return (cmd, out) if code == 0 else (None, out)


def read():
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, VALUE_NAME)
            return val or None
    except OSError:
        return None


def _write_run(extra=None):
    if winreg is None:
        raise OSError("这个系统没有注册表，无法设置开机启动")
    cmd = command(extra)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, VALUE_NAME, 0, winreg.REG_SZ, cmd)
    return cmd


def _remove_run():
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VALUE_NAME)
        return True
    except OSError:
        return False


def enabled():
    return task_exists() or read() is not None


def write(extra=None):
    cmd, _ = _write_task(extra)
    if cmd:
        _remove_run()
        return cmd
    return _write_run(extra)


def remove():
    code, _ = _run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME])
    gone = (code == 0)
    if _remove_run():
        gone = True
    return gone
