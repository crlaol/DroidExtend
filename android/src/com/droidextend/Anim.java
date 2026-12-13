package com.droidextend;

import android.app.ActivityManager;
import android.content.Context;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.View;
import android.view.animation.DecelerateInterpolator;
import android.view.animation.Interpolator;

/** Subtle MD3 motion helpers that honour user, low-RAM, and system animation settings. */
public final class Anim {

    private static final int MAX_MS = 200;
    private static final Interpolator EASE = new DecelerateInterpolator(1.6f);

    private static Boolean lowRam;

    private Anim() {
    }

    public static boolean allowed(Context ctx, Prefs p) {
        if (p == null || !p.anim()) {
            return false;
        }
        return !lowRam(ctx) && systemScale(ctx) > 0f;
    }

    public static int ms(Context ctx, int base) {
        float f = systemScale(ctx);
        if (f <= 0f) {
            return 0;
        }
        return Math.min(Math.round(base * f), MAX_MS);
    }

    private static boolean lowRam(Context ctx) {
        if (lowRam == null) {
            boolean v = false;
            try {
                ActivityManager am = (ActivityManager) ctx.getApplicationContext()
                        .getSystemService(Context.ACTIVITY_SERVICE);
                v = am != null && am.isLowRamDevice();
            } catch (Throwable ignored) { }
            lowRam = Boolean.valueOf(v);
        }
        return lowRam.booleanValue();
    }

    private static float systemScale(Context ctx) {
        try {
            float f = Settings.Global.getFloat(ctx.getContentResolver(),
                    Settings.Global.ANIMATOR_DURATION_SCALE, 1f);
            return f < 0f ? 1f : f;
        } catch (Throwable t) {
            return 1f;
        }
    }

    public static void in(View v, Context ctx, Prefs p) {
        if (v == null) {
            return;
        }
        v.animate().cancel();
        if (!allowed(ctx, p)) {
            v.setAlpha(1f);
            v.setTranslationY(0f);
            return;
        }
        v.setAlpha(0f);
        v.setTranslationY(dp(ctx, 14));
        v.animate()
                .alpha(1f)
                .translationY(0f)
                .setDuration(ms(ctx, 150))
                .setInterpolator(EASE)
                .start();
    }

    public static void out(final View v, Context ctx, Prefs p, final Runnable after) {
        if (v == null || !allowed(ctx, p)) {
            if (after != null) {
                after.run();
            }
            return;
        }
        v.animate().cancel();
        v.animate()
                .alpha(0f)
                .translationY(dp(ctx, 10))
                .setDuration(ms(ctx, 110))
                .setInterpolator(EASE)
                .withEndAction(after)
                .start();
    }

    public static void tap(final View v, final Context ctx, Prefs p) {
        if (v == null || !allowed(ctx, p)) {
            return;
        }
        v.animate().cancel();
        v.setScaleX(1f);
        v.setScaleY(1f);
        v.animate()
                .scaleX(0.96f).scaleY(0.96f)
                .setDuration(ms(ctx, 55))
                .withEndAction(new Runnable() {
                    @Override public void run() {
                        v.animate().scaleX(1f).scaleY(1f).setDuration(ms(ctx, 85)).start();
                    }
                })
                .start();
    }

    private static float dp(Context ctx, float v) {
        return TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v,
                ctx.getResources().getDisplayMetrics());
    }
}
