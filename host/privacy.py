"""Terms of use and privacy notice shown before first use.

Kept data-only (no UI toolkit imports) so the WebUI shell never pulls Tkinter
into memory or into the frozen bundle.
"""
from i18n import t
import paths

# Bump whenever wording changes so existing users re-accept.
VERSION = "1"


def needs_accept(settings):
    """True when the terms have not been accepted at the current version."""
    return str(settings.get("privacy_accepted", "") or "") != VERSION


def accept(settings):
    """Record acceptance in-memory; caller saves settings.json."""
    settings["privacy_accepted"] = VERSION
    return settings


def title():
    return t("使用条款与隐私说明", "Terms of use and privacy")


def _lines():
    """(tag, text) pairs; tag is 'h' heading, 'p' body, 'w' final notice."""
    where = paths.data_dir()
    return [
        ("h", t("一、这个程序做什么", "1. What this program does")),
        ("p", t(
            "DroidExtend 用一根 USB 数据线，把安卓手机或平板变成 Windows 的第二块显示器，"
            "并让手机的触摸屏反过来控制 Windows。它全程只在你自己的电脑与手机之间工作，"
            "不连接任何服务器。",
            "DroidExtend turns an Android phone or tablet into a second Windows monitor "
            "over a single USB cable, and lets the phone's touchscreen drive Windows in "
            "return. It works only between your own PC and your own phone, and it never "
            "connects to any server.")),
        ("h", t("二、它不收集任何东西", "2. It collects nothing")),
        ("p", t("· 不收集、不上传、不分享任何个人信息、使用数据或屏幕内容。",
                "· No personal information, usage data or screen content is collected, "
                "uploaded or shared.")),
        ("p", t("· 画面和触摸数据只经 USB 线在电脑与手机之间传输，不出这台机器。",
                "· Video and touch data travel only between the PC and the phone over the "
                "USB cable. They do not leave the machine.")),
        ("p", t("· 手机端只在手机本地保存自己的偏好设置。",
                "· The phone app stores its preferences locally on the phone only.")),
        ("p", t("· 电脑端唯一写盘的是设置文件和日志，位置：%s" % where,
                "· The only files written on the PC are the settings file and the log, in: "
                "%s" % where)),
        ("h", t("三、手机端需要的能力", "3. What the phone app needs")),
        ("p", t("· 视频解码与全屏显示：通过 USB 接收电脑端虚拟屏视频流并在手机上硬件解码呈现。",
                "· Video decoding & fullscreen display: receives the PC virtual display "
                "stream over USB and hardware-decodes it on the phone.")),
        ("p", t("· 输入注入：把你在手机上的点击、拖动、滚动送到电脑。这是本程序的核心功能。",
                "· Input injection: sends your taps, drags and scrolls to the PC. This is "
                "the core feature, not a side effect.")),
        ("p", t("· 保持屏幕常亮：在你使用期间防止系统息屏导致连接中断。",
                "· Keep screen awake: prevents the screen from sleeping while streaming.")),
        ("h", t("四、风险与免责", "4. Risk and disclaimer")),
        ("p", t("· 本程序按「现状」提供，不附带任何明示或暗示的担保。",
                "· This program is provided \"as is\", without warranty of any kind, express "
                "or implied.")),
        ("p", t("· 虚拟显示器会改动系统显示配置。正常退出时会尽量恢复；异常退出"
                "（断电、强制结束进程）可能留下多余的虚拟屏，在「设置 → 设备 →"
                " 诊断与工具 → 清理残留的虚拟屏」里处理。",
                "· The virtual display changes your display configuration. A normal exit "
                "restores it; an abnormal one (power loss, force-kill) can leave an extra "
                "virtual screen behind -- clear it in Settings -> Devices -> "
                "Diagnosis and tools -> \"Clean up leftover virtual screens\".")),
        ("p", t("· 本程序会安装或卸载显示驱动、修改显示模式，请自行确认这些操作在你的设备上是"
                "被允许的。",
                "· The program installs or removes a display driver and changes display "
                "modes. Make sure that is allowed on your device.")),
        ("p", t("· 因使用或无法使用本程序造成的任何损失，作者不承担责任。",
                "· The author is not liable for any loss caused by using, or being unable "
                "to use, this program.")),
        ("p", t("· 请只在你本人拥有、或已获明确授权的设备上使用。未经许可远程控制他人设备"
                "是违法的。",
                "· Use it only on devices you own or are explicitly authorised to use. "
                "Controlling someone else's device without permission is illegal.")),
        ("h", t("五、许可", "5. Licence")),
        ("p", t("本程序以 MIT 许可开源。第三方组件许可见安装目录下的「第三方组件许可.txt」。",
                "This program is open source under the MIT licence. Third-party notices are "
                "in 第三方组件许可.txt next to the program.")),
        ("w", t("点「同意并继续」表示你已阅读、理解并接受以上全部内容。",
                "Choosing \"Agree and continue\" means you have read, understood and accept "
                "all of the above.")),
    ]


def body():
    out = []
    for tag, line in _lines():
        if tag == "h" and out:
            out.append("")
        out.append(line)
    return "\n".join(out)
