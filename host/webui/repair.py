"""Release the virtual display on shutdown, crash recovery, and the repair shortcut."""
import ctypes
import ctypes.wintypes as wt
import os

import i18n
import vdd as vd
import win_display as wd
import window as fx

TITLE = "DroidExtend"


def release_display(disable_node=True, fast=False, log=None):
    """Detach our virtual displays, then optionally disable the MttVDD device node."""
    notes = []

    def say(msg):
        notes.append(msg)
        if log:
            try:
                log(msg)
            except Exception:
                pass

    ok = True
    try:
        wd.set_dpi_aware()
    except Exception:
        pass

    adapters = []
    try:
        adapters = wd.enum_adapters()
        left = [m.get("name") for m in wd.active_virtual_displays(adapters) if m.get("name")]
    except Exception:
        left = []

    if left:
        say(i18n.t("桌面上挂着 %d 块虚拟屏：%s",
                   "%d virtual screen(s) are on the desktop: %s")
            % (len(left), i18n.t("、", ", ").join(left)))

    try:
        gone = wd.cleanup_orphans(log=say) or []
    except Exception as e:
        gone = []
        ok = False
        say(i18n.t("把虚拟屏从桌面上摘下来失败：%s",
                   "could not disconnect the virtual screen: %s") % e)

    if left and not gone:
        say(i18n.t("桌面上只剩虚拟屏，没有动它（摘掉就没有显示器了）。",
                   "the virtual screen is the only display left, so it was kept."))

    if disable_node:
        done = None
        text = ""
        try:
            # Always look up the actual MttVDD instance IDs via fast pnputil (~30 ms)
            # instead of hardcoding ROOT\DISPLAY\0001 (which may belong to Parsec/Oray).
            nodes = vd.device_node_exists()
            ids = [r.get("id") for r in nodes if r.get("id")]
            if ids:
                done, text = vd.set_enabled_fast(False, ids=ids, allow_fallback=not fast)
            elif any(wd.is_our_display(a) for a in adapters):
                done, text = vd.set_enabled_fast(False, allow_fallback=not fast)
        except Exception as e:
            done, text = False, str(e)

        if done is True:
            say(i18n.t("虚拟显示器的设备节点已禁用，下次开机不会被启动。",
                       "the virtual display's device node is disabled, so it is "
                       "not started at the next boot."))
        elif done is False:
            ok = False
            say(i18n.t("禁用虚拟显示器的设备节点失败：%s",
                       "could not disable the virtual display's device node: %s")
                % (text or "?"))
    return ok, notes


def _box(title, body, warn=False):
    if os.environ.get("DX_NO_BOX"):
        return
    try:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
        u32.MessageBoxW.restype = ctypes.c_int
        icon = 0x00000030 if warn else 0x00000040
        u32.MessageBoxW(None, body, title, icon | 0x00010000 | 0x00040000)
    except Exception:
        pass


def fix_display():
    """Repair shortcut entry point: return desktop to one screen and report status."""
    if fx.is_another_instance_running():
        fx.activate_existing(TITLE)
        _box(i18n.t("DroidExtend —— 屏幕修复", "DroidExtend -- screen repair"),
             i18n.t("DroidExtend 正在运行，先把它完全退出（托盘图标右键 → 完全退出），"
                    "再运行一次这个修复。",
                    "DroidExtend is running. Quit it completely first (right-click "
                    "the tray icon -> Quit), then run this repair again."),
             warn=True)
        return 1

    ok, notes = release_display(disable_node=True)
    body = [n for n in notes if n]
    if body:
        body.append("")
    if ok:
        body.append(i18n.t(
            "现在桌面应该已经回到一块屏。如果画面还停在「扩展」模式，"
            "按 Win+P，选「仅电脑屏幕」。\n"
            "下次点「开始投屏」会自动重新启用虚拟显示器。",
            "The desktop should be back to a single screen. If it still says "
            "Extend, press Win+P and choose PC screen only.\n"
            "Streaming again will switch the virtual display back on by itself."))
    else:
        body.append(i18n.t(
            "没能全部做完（见上面几行）。也可以直接去设备管理器，把「显示适配器」里的 "
            "Virtual Display Driver 右键禁用；那等于同样的事。",
            "Not everything could be done (see above). Disabling Virtual Display "
            "Driver under Display adapters in Device Manager has the same effect."))
    _box(i18n.t("DroidExtend —— 屏幕修复", "DroidExtend -- screen repair"),
         "\n".join(body), warn=not ok)
    return 0 if ok else 1
