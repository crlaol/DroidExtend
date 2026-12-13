package com.droidextend;

/** Terms and privacy notice (mirrors host/privacy.py). */
public final class Terms {

    public static final String VERSION = "1";

    private Terms() {
    }

    public static boolean needsAccept(String accepted) {
        return accepted == null || !VERSION.equals(accepted.trim());
    }

    public static String title() {
        return Lang.t("使用条款与隐私说明", "Terms of use and privacy");
    }

    public static String agree() {
        return Lang.t("同意并继续", "Agree and continue");
    }

    public static String decline() {
        return Lang.t("不同意，退出", "Decline and quit");
    }

    public static String body() {
        StringBuilder b = new StringBuilder();
        for (String line : lines()) {
            b.append(line).append('\n');
        }
        return b.toString();
    }

    static String[] lines() {
        return new String[]{
            Lang.t("一、这个程序做什么", "1. What this app does"),
            Lang.t(
                "DroidExtend 用一根 USB 数据线，把安卓手机或平板变成 Windows 的第二块显示器，"
                + "并让手机的触摸屏反过来控制 Windows。它全程只在你自己的电脑与手机之间工作，"
                + "不连接任何服务器。",
                "DroidExtend turns this phone or tablet into a second Windows monitor over a "
                + "single USB cable, and lets the touchscreen drive Windows in return. It "
                + "works only between your own PC and your own phone, and never connects "
                + "to any server."),

            Lang.t("二、它不收集任何东西", "2. It collects nothing"),
            Lang.t("· 不收集、不上传、不分享任何个人信息、使用数据或屏幕内容。",
                   "· No personal information, usage data or screen content is collected, "
                   + "uploaded or shared."),
            Lang.t("· 电脑画面与触摸输入只经本机 USB 隧道传输，不离开你的设备。",
                   "· Video frames and touch input travel only over the local USB tunnel "
                   + "between your PC and this device."),
            Lang.t("· 手机端只在本地保存自己的偏好设置。",
                   "· This app stores its preferences locally on this device only."),

            Lang.t("三、手机端需要的能力", "3. What this app needs"),
            Lang.t("· 本机网络回环（127.0.0.1）：通过 adb 端口转发接收电脑画面并回传触摸事件，不访问互联网。",
                   "· Local loopback socket (127.0.0.1): receives video and sends touch over "
                   + "adb reverse; no internet access."),
            Lang.t("· 触摸转发：把你在屏幕上的点击、拖动与滚动送到电脑。这是本程序的核心功能。",
                   "· Touch forwarding: sends your taps, drags and scrolls to the PC."),
            Lang.t("· 保持屏幕常亮：在使用期间防止系统息屏，避免画面中断。",
                   "· Keep screen awake: stops the display from sleeping while streaming."),

            Lang.t("四、风险与免责", "4. Risk and disclaimer"),
            Lang.t("· 本程序按「现状」提供，不附带任何明示或暗示的担保。",
                   "· This app is provided \"as is\", without warranty of any kind."),
            Lang.t("· 电脑端会创建虚拟显示器并修改显示配置，请确认这些操作在你的设备上被允许。",
                   "· The PC side creates a virtual display and changes display configuration; "
                   + "make sure that is permitted on your machine."),
            Lang.t("· 因使用或无法使用本程序造成的任何损失，作者不承担责任。",
                   "· The author is not liable for any loss caused by using, or being unable "
                   + "to use, this app."),
            Lang.t("· 请只在你本人拥有、或已获明确授权的设备上使用。",
                   "· Use it only on devices you own or are explicitly authorised to use."),

            Lang.t("五、许可", "5. Licence"),
            Lang.t("本程序以 MIT 许可开源。第三方组件许可见电脑端程序目录下的「第三方组件许可.txt」。",
                   "This app is open source under the MIT licence. Third-party notices are in "
                   + "第三方组件许可.txt in the PC program's folder."),

            Lang.t("点「同意并继续」表示你已阅读、理解并接受以上全部内容。",
                   "Choosing \"Agree and continue\" means you have read, understood and accept "
                   + "all of the above."),
        };
    }
}
