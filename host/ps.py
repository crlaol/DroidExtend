"""Probe and cache a usable PowerShell executable (5.1 or pwsh 7 fallback)."""
import os
import subprocess
import threading

import i18n

_PROBE = "$PSVersionTable.PSVersion.Major"
_LOCK = threading.Lock()
_CACHE = None
_PROBED = False


def _candidates():
    root = os.environ.get("SystemRoot", r"C:\Windows")
    yield os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    yield "powershell.exe"
    yield "pwsh.exe"
    yield "pwsh"


def _probe(exe):
    if os.path.isabs(exe) and not os.path.exists(exe):
        return ""
    try:
        p = subprocess.run(
            [exe, "-NoProfile", "-NonInteractive", "-Command", _PROBE],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return ""
    if p.returncode != 0:
        return ""
    return (p.stdout or b"").decode("utf-8", "replace").strip()


def exe(refresh=False):
    """Path (or bare name) of a PowerShell that runs here, or None."""
    global _CACHE, _PROBED
    if _PROBED and not refresh:
        return _CACHE
    with _LOCK:
        if _PROBED and not refresh:
            return _CACHE
        found = None
        for cand in _candidates():
            if _probe(cand):
                found = cand
                break
        _CACHE = found
        _PROBED = True
        return _CACHE


def hint():
    """One line for the log when no PowerShell works at all."""
    return i18n.t(
        "这台机器上没有可用的 PowerShell（powershell.exe 启动失败，也没装 pwsh）。"
        "驱动安装、虚拟屏开关、USB 模式检查、程序自带更新都依赖它 —— "
        "请在管理员命令提示符里运行 sfc /scannow 与 "
        "DISM /Online /Cleanup-Image /RestoreHealth 修好组件，"
        "或安装 PowerShell 7（https://aka.ms/powershell）后再试。",
        "There is no usable PowerShell on this machine (powershell.exe fails to "
        "start and pwsh is not installed). Driver install, display toggling, the "
        "USB-mode check and the built-in updater all need it -- repair the "
        "component with sfc /scannow "
        "and DISM /Online /Cleanup-Image /RestoreHealth in an elevated command "
        "prompt, or install PowerShell 7 (https://aka.ms/powershell), then retry.")
