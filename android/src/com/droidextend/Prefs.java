package com.droidextend;

import android.content.Context;
import android.content.SharedPreferences;

/** Persistent phone-side receiver preferences (holds application context only). */
public final class Prefs {

    private static final String FILE = "droidextend";

    public static final String SHOW_HUD = "show_hud";
    public static final String LOGGING = "logging";
    public static final String FILL = "fill";
    public static final String GEAR_X = "gear_x";
    public static final String GEAR_Y = "gear_y";
    public static final String LANG = "lang";
    public static final String PRIVACY = "privacy";
    public static final String ANIM = "anim";
    public static final String GEAR_SIZE = "gear_size";
    public static final String ORIENTATION = "orientation";

    public static final String ORIENT_AUTO = "auto";
    public static final String ORIENT_LANDSCAPE = "landscape";
    public static final String ORIENT_PORTRAIT = "portrait";

    private final SharedPreferences sp;
    private final Context appCtx;

    public Prefs(Context ctx) {
        appCtx = ctx.getApplicationContext();
        sp = appCtx.getSharedPreferences(FILE, Context.MODE_PRIVATE);
    }

    public boolean showHud() {
        return sp.getBoolean(SHOW_HUD, true);
    }

    public boolean fill() {
        return sp.getBoolean(FILL, true);
    }

    public boolean logging() {
        return sp.getBoolean(LOGGING, false);
    }

    public boolean anim() {
        return sp.getBoolean(ANIM, true);
    }

    public void set(String key, boolean value) {
        sp.edit().putBoolean(key, value).apply();
    }

    public float gearX() {
        return sp.getFloat(GEAR_X, 1f);
    }

    public float gearY() {
        return sp.getFloat(GEAR_Y, 0f);
    }

    public void setGear(float fx, float fy) {
        sp.edit().putFloat(GEAR_X, fx).putFloat(GEAR_Y, fy).apply();
    }

    public int gearSize() {
        return sp.getInt(GEAR_SIZE, 1);
    }

    public void setGearSize(int level) {
        sp.edit().putInt(GEAR_SIZE, Math.max(0, Math.min(HudView.GEAR_DP.length - 1, level)))
                .apply();
    }

    public String orientation() {
        String v = sp.getString(ORIENTATION, null);
        if (v != null && v.length() > 0) {
            return v;
        }
        boolean tablet = appCtx.getResources().getConfiguration().smallestScreenWidthDp >= 600;
        return tablet ? ORIENT_AUTO : ORIENT_LANDSCAPE;
    }

    public void setOrientation(String value) {
        sp.edit().putString(ORIENTATION, value).apply();
    }

    public String lang() {
        return sp.getString(LANG, Lang.AUTO);
    }

    public void setLang(String code) {
        sp.edit().putString(LANG, code).apply();
    }

    public String privacy() {
        return sp.getString(PRIVACY, "");
    }

    public void setPrivacy(String version) {
        sp.edit().putString(PRIVACY, version).apply();
    }
}
