"""Windows system toast notifications via WinRT (stdlib + PowerShell fallback)."""
import base64
import os
import subprocess
import winreg

import paths
import ps

APPID = "DroidExtend.App"
DISPLAY_NAME = "DroidExtend"
_KEY = r"Software\Classes\AppUserModelId\%s" % APPID

_SCRIPT = r"""
$ErrorActionPreference = "Stop"
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$title = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:DX_TITLE_B64))
$body = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:DX_BODY_B64))
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast><visual><binding template="ToastText02"><text id="1"></text><text id="2"></text></binding></visual></toast>')
$nodes = $xml.GetElementsByTagName("text")
$nodes.Item(0).AppendChild($xml.CreateTextNode($title)) | Out-Null
$nodes.Item(1).AppendChild($xml.CreateTextNode($body)) | Out-Null
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:DX_APPID).Show($toast)
Write-Output "SHOWN"
"""

_registered = None


def _icon_path():
    """Image path for HKCU AppUserModelId IconUri (must be an image, not .exe)."""
    for name in ("DroidExtend.ico", "icon.ico"):
        p = os.path.join(paths.ROOT, name)
        if os.path.isfile(p):
            return p
    return ""


def register(log=None):
    global _registered
    if _registered is not None:
        return _registered
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, DISPLAY_NAME)
            icon = _icon_path()
            if icon:
                winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, icon)
        _registered = True
    except Exception as e:
        _registered = False
        if log:
            log("注册系统通知身份失败：%s（通知照样能弹，只是署名不对）" % e)
    return _registered


def _b64(text):
    return base64.b64encode((text or "").encode("utf-8")).decode("ascii")


def toast(title, text, log=None, timeout=20):
    """Show a Windows toast notification. Never raises."""
    exe = ps.exe()
    if not exe:
        return False
    register(log)
    env = dict(os.environ)
    env["DX_APPID"] = APPID
    env["DX_TITLE_B64"] = _b64(title or DISPLAY_NAME)
    env["DX_BODY_B64"] = _b64(text or "")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = subprocess.run(
            [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", _SCRIPT],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
            env=env, creationflags=flags)
    except Exception as e:
        if log:
            log("系统通知没弹出来：%s" % e)
        return False
    if p.returncode == 0 and b"SHOWN" in (p.stdout or b""):
        return True
    if log:
        err = (p.stderr or b"").decode("mbcs", "replace").strip()[:300]
        log("系统通知没弹出来（退出码 %s）%s" % (p.returncode, ("：" + err) if err else ""))
    return False
