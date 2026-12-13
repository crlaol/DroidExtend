package com.droidextend;

import java.util.Locale;

/** Two-language string selector for the Android receiver. */
public final class Lang {

    public static final String ZH = "zh";
    public static final String EN = "en";
    public static final String AUTO = "auto";

    private static volatile String current = ZH;

    private Lang() {
    }

    public static String fromSystem(Locale loc) {
        return (loc != null && "en".equalsIgnoreCase(loc.getLanguage())) ? EN : ZH;
    }

    public static String resolve(String setting, Locale system) {
        if (ZH.equals(setting) || EN.equals(setting)) {
            return setting;
        }
        return fromSystem(system);
    }

    public static void set(String code) {
        current = EN.equals(code) ? EN : ZH;
    }

    public static String get() {
        return current;
    }

    public static boolean en() {
        return EN.equals(current);
    }

    public static String t(String zh, String english) {
        return en() ? english : zh;
    }

    public static String label(String code) {
        if (ZH.equals(code)) {
            return "中文";
        }
        if (EN.equals(code)) {
            return "English";
        }
        return t("跟随系统", "Follow system");
    }

    public static String[] choices() {
        return new String[]{AUTO, ZH, EN};
    }
}
