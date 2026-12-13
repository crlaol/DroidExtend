package com.droidextend;

import android.animation.ValueAnimator;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.view.View;
import android.view.animation.DecelerateInterpolator;
import android.view.animation.Interpolator;

/** Pure-Android Material Design 3 UI primitives (API 21+, zero external libs). */
public final class Md3Ui {

    public static final int ICO_TUNE = 1;
    public static final int ICO_CLOSE = 2;
    public static final int ICO_LANG = 3;
    public static final int ICO_HUD = 4;
    public static final int ICO_FILL = 5;
    public static final int ICO_ROTATE = 6;
    public static final int ICO_RESET = 7;
    public static final int ICO_BATTERY = 8;
    public static final int ICO_LOG = 9;
    public static final int ICO_ANIM = 10;
    public static final int ICO_CHEVRON = 11;
    public static final int ICO_CHECK = 12;
    public static final int ICO_SHIELD = 13;
    public static final int ICO_SIZE = 14;

    private static final Interpolator EASE = new DecelerateInterpolator(1.6f);

    private Md3Ui() {
    }

    public static GradientDrawable roundBg(int fillColor, float radiusPx) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(fillColor);
        g.setCornerRadius(radiusPx);
        return g;
    }

    public static Drawable rippleRound(int fillColor, int rippleColor, float radiusPx) {
        return new RippleDrawable(ColorStateList.valueOf(rippleColor),
                roundBg(fillColor, radiusPx), roundBg(0xFFFFFFFF, radiusPx));
    }

    public static Drawable rippleBorderlessRound(int rippleColor, float radiusPx) {
        return new RippleDrawable(ColorStateList.valueOf(rippleColor),
                null, roundBg(0xFFFFFFFF, radiusPx));
    }

    /** Minimalist 24-unit linear vector icon view matching the desktop WebUI. */
    public static final class IconView extends View {
        private final int kind;
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path path = new Path();
        private final RectF rect = new RectF();

        public IconView(Context ctx, int kind, int color) {
            this(ctx, kind, color, 1.8f);
        }

        public IconView(Context ctx, int kind, int color, float strokeDp) {
            super(ctx);
            this.kind = kind;
            p.setColor(color);
            p.setStyle(Paint.Style.STROKE);
            p.setStrokeCap(Paint.Cap.ROUND);
            p.setStrokeJoin(Paint.Join.ROUND);
            p.setStrokeWidth(strokeDp * ctx.getResources().getDisplayMetrics().density);
        }

        @Override
        protected void onDraw(Canvas c) {
            super.onDraw(c);
            float w = getWidth();
            float h = getHeight();
            float s = Math.min(w, h) / 24f;
            c.save();
            c.translate((w - 24f * s) * 0.5f, (h - 24f * s) * 0.5f);

            switch (kind) {
                case ICO_TUNE:
                    c.drawLine(4f * s, 7f * s, 13.5f * s, 7f * s, p);
                    c.drawLine(18.5f * s, 7f * s, 20f * s, 7f * s, p);
                    c.drawCircle(16f * s, 7f * s, 2.2f * s, p);
                    c.drawLine(4f * s, 12f * s, 7.5f * s, 12f * s, p);
                    c.drawLine(12.5f * s, 12f * s, 20f * s, 12f * s, p);
                    c.drawCircle(10f * s, 12f * s, 2.2f * s, p);
                    c.drawLine(4f * s, 17f * s, 15.5f * s, 17f * s, p);
                    c.drawCircle(18f * s, 17f * s, 2.2f * s, p);
                    break;
                case ICO_CLOSE:
                    c.drawLine(6.5f * s, 6.5f * s, 17.5f * s, 17.5f * s, p);
                    c.drawLine(17.5f * s, 6.5f * s, 6.5f * s, 17.5f * s, p);
                    break;
                case ICO_LANG:
                    c.drawCircle(12f * s, 12f * s, 8.5f * s, p);
                    c.drawLine(3.8f * s, 12f * s, 20.2f * s, 12f * s, p);
                    rect.set(8.2f * s, 3.5f * s, 15.8f * s, 20.5f * s);
                    c.drawOval(rect, p);
                    break;
                case ICO_HUD:
                    path.reset();
                    path.moveTo(3f * s, 12.5f * s);
                    path.lineTo(7f * s, 12.5f * s);
                    path.lineTo(9.5f * s, 6.5f * s);
                    path.lineTo(13.5f * s, 17.5f * s);
                    path.lineTo(16.5f * s, 12.5f * s);
                    path.lineTo(21f * s, 12.5f * s);
                    c.drawPath(path, p);
                    break;
                case ICO_FILL:
                    path.reset();
                    path.moveTo(4.5f * s, 9.5f * s);
                    path.lineTo(4.5f * s, 5.5f * s);
                    path.lineTo(8.5f * s, 5.5f * s);
                    path.moveTo(15.5f * s, 5.5f * s);
                    path.lineTo(19.5f * s, 5.5f * s);
                    path.lineTo(19.5f * s, 9.5f * s);
                    path.moveTo(19.5f * s, 14.5f * s);
                    path.lineTo(19.5f * s, 18.5f * s);
                    path.lineTo(15.5f * s, 18.5f * s);
                    path.moveTo(8.5f * s, 18.5f * s);
                    path.lineTo(4.5f * s, 18.5f * s);
                    path.lineTo(4.5f * s, 14.5f * s);
                    c.drawPath(path, p);
                    break;
                case ICO_ROTATE:
                    rect.set(5f * s, 3.5f * s, 15.5f * s, 19.5f * s);
                    c.drawRoundRect(rect, 2.2f * s, 2.2f * s, p);
                    path.reset();
                    path.moveTo(18.5f * s, 8f * s);
                    path.lineTo(20.5f * s, 10f * s);
                    path.lineTo(18.5f * s, 12f * s);
                    c.drawPath(path, p);
                    c.drawLine(15.5f * s, 10f * s, 20f * s, 10f * s, p);
                    break;
                case ICO_SIZE:
                    rect.set(4f * s, 4f * s, 20f * s, 20f * s);
                    c.drawRoundRect(rect, 4f * s, 4f * s, p);
                    c.drawLine(9f * s, 15f * s, 15f * s, 9f * s, p);
                    path.reset();
                    path.moveTo(11f * s, 9f * s);
                    path.lineTo(15f * s, 9f * s);
                    path.lineTo(15f * s, 13f * s);
                    c.drawPath(path, p);
                    break;
                case ICO_RESET:
                    rect.set(5f * s, 5f * s, 19f * s, 19f * s);
                    c.drawArc(rect, -45f, 275f, false, p);
                    path.reset();
                    path.moveTo(15f * s, 4.5f * s);
                    path.lineTo(18.5f * s, 6.5f * s);
                    path.lineTo(16f * s, 10f * s);
                    c.drawPath(path, p);
                    break;
                case ICO_BATTERY:
                    rect.set(4f * s, 7f * s, 18.5f * s, 17f * s);
                    c.drawRoundRect(rect, 2.2f * s, 2.2f * s, p);
                    c.drawLine(20.5f * s, 10.2f * s, 20.5f * s, 13.8f * s, p);
                    path.reset();
                    path.moveTo(11.8f * s, 9.4f * s);
                    path.lineTo(9.8f * s, 12.2f * s);
                    path.lineTo(12.2f * s, 12.2f * s);
                    path.lineTo(10.5f * s, 14.8f * s);
                    c.drawPath(path, p);
                    break;
                case ICO_LOG:
                    path.reset();
                    path.moveTo(5f * s, 7.5f * s);
                    path.lineTo(9.5f * s, 12f * s);
                    path.lineTo(5f * s, 16.5f * s);
                    c.drawPath(path, p);
                    c.drawLine(11.5f * s, 16.5f * s, 19.5f * s, 16.5f * s, p);
                    break;
                case ICO_ANIM:
                    path.reset();
                    path.moveTo(4f * s, 16.5f * s);
                    path.cubicTo(8.5f * s, 16.5f * s, 9.5f * s, 7.5f * s, 14.5f * s, 7.5f * s);
                    path.lineTo(20f * s, 7.5f * s);
                    c.drawPath(path, p);
                    c.drawCircle(19.5f * s, 7.5f * s, 1.4f * s, p);
                    break;
                case ICO_CHEVRON:
                    path.reset();
                    path.moveTo(9.5f * s, 6.5f * s);
                    path.lineTo(15f * s, 12f * s);
                    path.lineTo(9.5f * s, 17.5f * s);
                    c.drawPath(path, p);
                    break;
                case ICO_CHECK:
                    path.reset();
                    path.moveTo(5.5f * s, 12.5f * s);
                    path.lineTo(10f * s, 17f * s);
                    path.lineTo(18.5f * s, 7.5f * s);
                    c.drawPath(path, p);
                    break;
                case ICO_SHIELD:
                    path.reset();
                    path.moveTo(12f * s, 3.5f * s);
                    path.lineTo(19f * s, 6.5f * s);
                    path.lineTo(19f * s, 12f * s);
                    path.cubicTo(19f * s, 16.5f * s, 15.8f * s, 19.4f * s, 12f * s, 20.8f * s);
                    path.cubicTo(8.2f * s, 19.4f * s, 5f * s, 16.5f * s, 5f * s, 12f * s);
                    path.lineTo(5f * s, 6.5f * s);
                    path.close();
                    c.drawPath(path, p);
                    path.reset();
                    path.moveTo(9f * s, 12.2f * s);
                    path.lineTo(11.2f * s, 14.4f * s);
                    path.lineTo(15.5f * s, 9.8f * s);
                    c.drawPath(path, p);
                    break;
                default:
                    break;
            }
            c.restore();
        }
    }

    /** Material Design 3 pill toggle switch with morphing thumb and check mark. */
    public static final class Md3Switch extends View {

        public interface OnChanged {
            void onChanged(boolean checked);
        }

        private final Paint trackPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint strokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint thumbPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint checkPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF trackRect = new RectF();
        private final Path checkPath = new Path();

        private final float d;
        private final int cTrackOff, cTrackOn, cOutline, cThumbOff, cThumbOn;
        private final Prefs prefs;

        private boolean checked;
        private float progress;
        private ValueAnimator anim;
        private OnChanged listener;

        public Md3Switch(Context ctx, Prefs prefs, boolean initial) {
            super(ctx);
            this.prefs = prefs;
            this.checked = initial;
            this.progress = initial ? 1f : 0f;
            d = ctx.getResources().getDisplayMetrics().density;

            cTrackOff = ctx.getResources().getColor(R.color.md_surface_highest);
            cTrackOn = ctx.getResources().getColor(R.color.md_primary);
            cOutline = ctx.getResources().getColor(R.color.md_outline);
            cThumbOff = ctx.getResources().getColor(R.color.md_outline);
            cThumbOn = ctx.getResources().getColor(R.color.md_on_primary);

            trackPaint.setStyle(Paint.Style.FILL);
            strokePaint.setStyle(Paint.Style.STROKE);
            strokePaint.setStrokeWidth(1.5f * d);
            thumbPaint.setStyle(Paint.Style.FILL);
            checkPaint.setStyle(Paint.Style.STROKE);
            checkPaint.setStrokeCap(Paint.Cap.ROUND);
            checkPaint.setStrokeJoin(Paint.Join.ROUND);
            checkPaint.setStrokeWidth(1.8f * d);
            checkPaint.setColor(cTrackOn);
        }

        public void setOnChanged(OnChanged l) {
            listener = l;
        }

        public void toggle() {
            if (!isEnabled()) {
                return;
            }
            setChecked(!checked, true);
        }

        public void setChecked(boolean on, boolean notify) {
            if (checked == on) {
                return;
            }
            checked = on;
            float target = on ? 1f : 0f;
            if (anim != null) {
                anim.cancel();
                anim = null;
            }
            if (Anim.allowed(getContext(), prefs)) {
                anim = ValueAnimator.ofFloat(progress, target);
                anim.setDuration(Anim.ms(getContext(), 160));
                anim.setInterpolator(EASE);
                anim.addUpdateListener(new ValueAnimator.AnimatorUpdateListener() {
                    @Override public void onAnimationUpdate(ValueAnimator a) {
                        progress = ((Float) a.getAnimatedValue()).floatValue();
                        invalidate();
                    }
                });
                anim.start();
            } else {
                progress = target;
                invalidate();
            }
            if (notify && listener != null) {
                listener.onChanged(checked);
            }
        }

        @Override
        protected void onDetachedFromWindow() {
            if (anim != null) {
                anim.cancel();
                anim = null;
            }
            super.onDetachedFromWindow();
        }

        @Override
        protected void onMeasure(int widthSpec, int heightSpec) {
            setMeasuredDimension(Math.round(48f * d), Math.round(28f * d));
        }

        @Override
        protected void onDraw(Canvas c) {
            super.onDraw(c);
            float w = getWidth();
            float h = getHeight();
            float pad = d;
            trackRect.set(pad, pad, w - pad, h - pad);
            float r = (h - 2f * pad) * 0.5f;

            trackPaint.setColor(lerpColor(cTrackOff, cTrackOn, progress));
            c.drawRoundRect(trackRect, r, r, trackPaint);

            if (progress < 0.99f) {
                int strokeAlpha = Math.round((1f - progress) * 255f);
                strokePaint.setColor((cOutline & 0x00FFFFFF) | (strokeAlpha << 24));
                c.drawRoundRect(trackRect, r, r, strokePaint);
            }

            float thumbR = (7.2f + 3.0f * progress) * d;
            float leftCx = pad + r;
            float rightCx = w - pad - r;
            float cx = leftCx + (rightCx - leftCx) * progress;
            float cy = h * 0.5f;

            thumbPaint.setColor(lerpColor(cThumbOff, cThumbOn, progress));
            c.drawCircle(cx, cy, thumbR, thumbPaint);

            if (progress > 0.45f) {
                float alpha = Math.min(1f, (progress - 0.45f) / 0.55f);
                checkPaint.setAlpha(Math.round(alpha * 255f));
                float u = thumbR * 0.46f;
                checkPath.reset();
                checkPath.moveTo(cx - u * 0.95f, cy + u * 0.05f);
                checkPath.lineTo(cx - u * 0.15f, cy + u * 0.85f);
                checkPath.lineTo(cx + u * 1.05f, cy - u * 0.65f);
                c.drawPath(checkPath, checkPaint);
            }
        }

        private static int lerpColor(int a, int b, float t) {
            int aa = (a >>> 24) & 0xFF, ab = (b >>> 24) & 0xFF;
            int ar = (a >>> 16) & 0xFF, br = (b >>> 16) & 0xFF;
            int ag = (a >>> 8) & 0xFF, bg = (b >>> 8) & 0xFF;
            int ab2 = a & 0xFF, bb2 = b & 0xFF;
            return (Math.round(aa + (ab - aa) * t) << 24)
                    | (Math.round(ar + (br - ar) * t) << 16)
                    | (Math.round(ag + (bg - ag) * t) << 8)
                    | Math.round(ab2 + (bb2 - ab2) * t);
        }
    }
}
