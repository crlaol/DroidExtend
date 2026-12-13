package com.droidextend;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.PowerManager;
import android.provider.Settings;

import java.util.Locale;

/** Helpers for battery optimization whitelist and OEM auto-start managers. */
public final class KeepAlive {

    private KeepAlive() {
    }

    public static boolean supportsBatteryWhitelist() {
        return Build.VERSION.SDK_INT >= 23;
    }

    public static boolean batteryRestricted(Context c) {
        if (Build.VERSION.SDK_INT < 23) {
            return false;
        }
        try {
            PowerManager pm = (PowerManager) c.getSystemService(Context.POWER_SERVICE);
            return pm != null && !pm.isIgnoringBatteryOptimizations(c.getPackageName());
        } catch (Throwable t) {
            return false;
        }
    }

    public static Intent batteryIntent(Context c) {
        Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
        i.setData(Uri.parse("package:" + c.getPackageName()));
        return i;
    }

    public static Intent detailsIntent(Context c) {
        Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
        i.setData(Uri.parse("package:" + c.getPackageName()));
        return i;
    }

    private static final String[][] AUTOSTART = {
            {"com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity"},
            {"com.huawei.systemmanager", "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity"},
            {"com.huawei.systemmanager", "com.huawei.systemmanager.optimize.process.ProtectActivity"},
            {"com.honor.systemmanager", "com.honor.systemmanager.startupmgr.ui.StartupNormalAppListActivity"},
            {"com.coloros.safecenter", "com.coloros.safecenter.permission.startup.StartupAppListActivity"},
            {"com.coloros.safecenter", "com.coloros.safecenter.startupapp.StartupAppListActivity"},
            {"com.oppo.safe", "com.oppo.safe.permission.startup.StartupAppListActivity"},
            {"com.vivo.permissionmanager", "com.vivo.permissionmanager.activity.BgStartUpManagerActivity"},
            {"com.iqoo.secure", "com.iqoo.secure.ui.phoneoptimize.AddWhiteListActivity"},
            {"com.samsung.android.lool", "com.samsung.android.sm.ui.battery.BatteryActivity"},
            {"com.letv.android.letvsafe", "com.letv.android.letvsafe.AutobootManageActivity"},
            {"com.lenovo.security", "com.lenovo.security.optimize.AutoStartupActivity"},
    };

    public static Intent autostartIntent(Context c) {
        for (String[] pair : AUTOSTART) {
            try {
                Intent i = new Intent();
                i.setComponent(new ComponentName(pair[0], pair[1]));
                if (c.getPackageManager().resolveActivity(i, 0) != null) {
                    return i;
                }
            } catch (Throwable ignored) { }
        }
        // Meizu exposes app security via an action intent rather than a component class.
        try {
            Intent meizu = new Intent("com.meizu.safe.security.SHOW_APPSEC");
            meizu.setPackage("com.meizu.safe");
            meizu.putExtra("packageName", c.getPackageName());
            if (c.getPackageManager().resolveActivity(meizu, 0) != null) {
                return meizu;
            }
        } catch (Throwable ignored) { }
        return null;
    }

    public static boolean isStrictVendor() {
        String m = (Build.MANUFACTURER == null ? "" : Build.MANUFACTURER).toLowerCase(Locale.ROOT);
        return m.contains("xiaomi") || m.contains("redmi") || m.contains("huawei")
                || m.contains("honor") || m.contains("oppo") || m.contains("realme")
                || m.contains("vivo") || m.contains("iqoo") || m.contains("oneplus")
                || m.contains("meizu") || m.contains("samsung") || m.contains("transsion")
                || m.contains("tecno") || m.contains("infinix");
    }

    public static String stateText(Context c) {
        if (!batteryRestricted(c)) {
            return Lang.t("省电限制：已关闭（后台不会被系统杀掉）",
                    "Battery limits: off (Android will not kill us in the background)");
        }
        return Lang.t("省电限制：还开着，后台随时可能被杀",
                "Battery limits: still on, we can be killed in the background at any time");
    }
}
