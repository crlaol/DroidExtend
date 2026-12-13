package com.droidextend;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;

import java.util.ArrayList;
import java.util.Locale;

/**
 * Fullscreen MD3 overlay: calm waiting card before the first frame, translucent
 * tonal pill read-out during streaming, and a draggable settings FAB.
 *
 * Formatted text and wrapped lines are cached on state/size changes so onDraw()
 * performs zero string allocations or layout passes.
 */
public class HudView extends View {

    public interface Listener {
        void onGear();
        void onGearMoved(float fx, float fy);
    }

    public static final float[] GEAR_DP = {18f, 21f, 26f, 32f};
    private static final float[] GEAR_KNOBS = {0.35f, -0.25f, 0.2f};

    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint subPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint latPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint pillBgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint pillEdgePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint dotPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private final Paint gearPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint gearBgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint gearPressBg = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint gearEdgePaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private final Paint waitCanvasPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint waitCardPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint waitBadgePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint waitHintBgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint waitIconPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint centrePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint centreSubPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint centreHintPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private final RectF workRect = new RectF();
    private final RectF iconRect = new RectF();

    private final float d;
    private final float sd;
    private final int cText, cDim, cGood, cWarn, cBad;
    private final int cOnPrimaryContainer, cFabStroke, cFabStrokePressed;
    private final float dragSlop;

    private float gearDp = GEAR_DP[1];
    private Listener listener;
    private Stats stats = new Stats();
    private String note = "";
    private String status = "";
    private boolean streaming;
    private boolean panelWanted = true;
    private boolean gearShown = true;
    private boolean everConnected;

    // Cached readout strings & measured widths (zero allocations in onDraw).
    private String rHead = "";
    private String rRate = "— Mbps";
    private String rLat = "";
    private float rHeadW, rRateW, rLatW, rNoteW;

    // Cached waiting-card wrapped lines (rebuilt only on size change).
    private String[] waitSubLines = new String[0];
    private String[] waitHintLines = new String[0];
    private float waitHintMaxW;
    private int waitLayoutW;

    private float gearFx = 1f, gearFy = 0f;
    private float gearCx, gearCy, gearR;
    private float downX, downY, dragDx, dragDy;
    private boolean dragging, moved;

    public HudView(Context ctx) {
        super(ctx);
        d = getResources().getDisplayMetrics().density;
        sd = getResources().getDisplayMetrics().scaledDensity;
        cText = getResources().getColor(R.color.md_on_surface);
        cDim = getResources().getColor(R.color.md_on_surface_variant);
        cGood = getResources().getColor(R.color.md_good);
        cWarn = getResources().getColor(R.color.md_warn);
        cBad = getResources().getColor(R.color.md_bad);
        cOnPrimaryContainer = getResources().getColor(R.color.md_on_primary_container);
        cFabStroke = getResources().getColor(R.color.hud_fab_stroke);
        cFabStrokePressed = getResources().getColor(R.color.hud_fab_stroke_pressed);

        Typeface medium = Typeface.create("sans-serif-medium", Typeface.NORMAL);

        textPaint.setColor(cText);
        textPaint.setTextSize(sp(11.5f));
        textPaint.setTypeface(medium);

        subPaint.setColor(cDim);
        subPaint.setTextSize(sp(10.5f));

        latPaint.setColor(cGood);
        latPaint.setTextSize(sp(10.5f));
        latPaint.setTypeface(medium);

        pillBgPaint.setColor(getResources().getColor(R.color.hud_pill_bg));
        pillBgPaint.setStyle(Paint.Style.FILL);
        pillEdgePaint.setColor(getResources().getColor(R.color.hud_pill_stroke));
        pillEdgePaint.setStyle(Paint.Style.STROKE);
        pillEdgePaint.setStrokeWidth(dp(1f));

        dotPaint.setStyle(Paint.Style.FILL);

        gearPaint.setColor(cText);
        gearPaint.setStyle(Paint.Style.STROKE);
        gearPaint.setStrokeCap(Paint.Cap.ROUND);
        gearPaint.setStrokeJoin(Paint.Join.ROUND);

        gearBgPaint.setColor(getResources().getColor(R.color.hud_fab_bg));
        gearBgPaint.setStyle(Paint.Style.FILL);
        gearPressBg.setColor(getResources().getColor(R.color.hud_fab_pressed));
        gearPressBg.setStyle(Paint.Style.FILL);
        gearEdgePaint.setStyle(Paint.Style.STROKE);
        gearEdgePaint.setStrokeWidth(dp(1f));

        waitCanvasPaint.setColor(getResources().getColor(R.color.md_surface));
        waitCanvasPaint.setStyle(Paint.Style.FILL);
        waitCardPaint.setColor(getResources().getColor(R.color.md_surface_low));
        waitCardPaint.setStyle(Paint.Style.FILL);
        waitBadgePaint.setColor(getResources().getColor(R.color.md_primary_container));
        waitBadgePaint.setStyle(Paint.Style.FILL);
        waitHintBgPaint.setColor(getResources().getColor(R.color.md_surface_container));
        waitHintBgPaint.setStyle(Paint.Style.FILL);

        waitIconPaint.setColor(cOnPrimaryContainer);
        waitIconPaint.setStyle(Paint.Style.STROKE);
        waitIconPaint.setStrokeCap(Paint.Cap.ROUND);
        waitIconPaint.setStrokeJoin(Paint.Join.ROUND);
        waitIconPaint.setStrokeWidth(dp(1.9f));

        centrePaint.setColor(cText);
        centrePaint.setTextSize(sp(18f));
        centrePaint.setTypeface(medium);
        centrePaint.setTextAlign(Paint.Align.CENTER);

        centreSubPaint.setColor(cDim);
        centreSubPaint.setTextSize(sp(13f));
        centreSubPaint.setTextAlign(Paint.Align.CENTER);

        centreHintPaint.setColor(cDim);
        centreHintPaint.setTextSize(sp(11.5f));
        centreHintPaint.setTextAlign(Paint.Align.CENTER);

        dragSlop = Math.max(dp(8f), ViewConfiguration.get(ctx).getScaledTouchSlop());
        rebuildReadoutCache();
    }

    private float dp(float v) { return v * d; }
    private float sp(float v) { return v * sd; }

    public void setListener(Listener l) { listener = l; }

    public void setGearSize(int level) {
        int i = Math.max(0, Math.min(GEAR_DP.length - 1, level));
        gearDp = GEAR_DP[i];
        gearR = dp(gearDp);
        layoutGear();
        invalidate();
    }

    public void setPanelWanted(boolean on) {
        if (panelWanted != on) {
            panelWanted = on;
            invalidate();
        }
    }

    public void setGearShown(boolean on) {
        if (gearShown != on) {
            gearShown = on;
            invalidate();
        }
    }

    public void setGearFraction(float fx, float fy) {
        gearFx = clamp01(fx);
        gearFy = clamp01(fy);
        layoutGear();
        invalidate();
    }

    private static float clamp01(float v) {
        return v < 0f ? 0f : (v > 1f ? 1f : v);
    }

    public void setStatus(String s, boolean isStreaming) {
        status = s == null ? "" : s;
        streaming = isStreaming;
        if (isStreaming) {
            everConnected = true;
        }
        rebuildReadoutCache();
        invalidate();
    }

    public void setNote(String n) {
        note = n == null ? "" : n;
        rNoteW = note.isEmpty() ? 0f : subPaint.measureText(note);
        invalidate();
    }

    public void setStats(Stats s) {
        stats = s != null ? s : new Stats();
        rebuildReadoutCache();
        invalidate();
    }

    private void rebuildReadoutCache() {
        if (streaming) {
            StringBuilder sb = new StringBuilder(36);
            if (stats.width > 0) {
                sb.append(stats.width).append(" × ").append(stats.height);
            } else {
                sb.append("—");
            }
            double shown = stats.shownFps > 0 ? stats.shownFps : stats.streamFps;
            if (shown > 0) {
                sb.append(" · ").append(Math.round(shown)).append(" fps");
            }
            if (stats.streamFps > shown + 1.0) {
                sb.append(Lang.t("（收 ", " (in "))
                        .append(Math.round(stats.streamFps))
                        .append(Lang.t("）", ")"));
            }
            if (stats.screenHz > 0) {
                sb.append(Lang.t(" · 屏 ", " · panel "))
                        .append(Math.round(stats.screenHz)).append(" Hz");
            }
            rHead = sb.toString();
        } else {
            rHead = status.isEmpty() ? Lang.t("正在重连…", "Reconnecting…") : status;
        }
        rRate = stats.mbps > 0
                ? String.format(Locale.US, "%.2f Mbps", stats.mbps) : "— Mbps";
        rLat = stats.latencyMs >= 0
                ? (" · " + Math.round(stats.latencyMs) + " ms") : "";

        rHeadW = textPaint.measureText(rHead);
        rRateW = subPaint.measureText(rRate);
        rLatW = rLat.isEmpty() ? 0f : latPaint.measureText(rLat);
    }

    private void rebuildWaitingLayout(int viewW) {
        waitLayoutW = viewW;
        float maxCardW = Math.min(dp(420f), viewW - dp(40f));
        float innerW = Math.max(dp(120f), maxCardW - dp(48f));
        String sub = Lang.t("用数据线连上电脑，然后在电脑端点「开始投屏」",
                "Connect this device to your PC with a USB cable, then tap Start on the PC.");
        String hint = Lang.t("拖动右上角按钮可移动 · 点按打开设置",
                "Drag the top-right button to move · Tap for settings");
        waitSubLines = wrapLines(sub, centreSubPaint, innerW);
        waitHintLines = wrapLines(hint, centreHintPaint, innerW - dp(24f));
        float maxW = 0f;
        for (String line : waitHintLines) {
            maxW = Math.max(maxW, centreHintPaint.measureText(line));
        }
        waitHintMaxW = maxW;
    }

    private int latencyColor() {
        if (stats.latencyMs < 0) return cDim;
        if (stats.latencyMs <= 18) return cGood;
        if (stats.latencyMs <= 40) return cWarn;
        return cBad;
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
        gearR = dp(gearDp);
        layoutGear();
        if (w > 0 && w != waitLayoutW) {
            rebuildWaitingLayout(w);
        }
    }

    private void layoutGear() {
        float m = dp(12) + gearR;
        gearCx = m + clamp01(gearFx) * Math.max(0f, getWidth() - 2 * m);
        gearCy = m + clamp01(gearFy) * Math.max(0f, getHeight() - 2 * m);
    }

    @Override
    protected void onDraw(Canvas c) {
        super.onDraw(c);
        if (streaming || everConnected) {
            if (panelWanted) {
                drawReadout(c);
            }
        } else {
            drawWaiting(c);
        }
        if (gearShown) {
            drawGear(c);
        }
    }

    private void drawReadout(Canvas c) {
        boolean hasNote = !note.isEmpty();
        float dotR = dp(3.3f);
        float dotSpan = dotR * 2f + dp(7f) + (streaming && stats.catchingUp ? dp(9f) : 0f);
        float contentW = Math.max(dotSpan + rHeadW,
                Math.max(dotSpan + rRateW + rLatW, hasNote ? dotSpan + rNoteW : 0f));

        float padX = dp(12f);
        float padY = dp(8f);
        float gap = Math.max(dp(15.5f), subPaint.getFontSpacing());
        float lineH = textPaint.getTextSize();
        float totalH = padY * 2f + lineH + gap + (hasNote ? gap : 0f) + dp(2f);

        float left = dp(12f);
        float top = dp(12f);
        float maxW = Math.max(dp(120f), getWidth() - left * 2f);
        float pillW = Math.min(maxW, padX * 2f + contentW);
        float rad = dp(14f);

        workRect.set(left, top, left + pillW, top + totalH);
        c.drawRoundRect(workRect, rad, rad, pillBgPaint);
        c.drawRoundRect(workRect, rad, rad, pillEdgePaint);

        c.save();
        c.clipRect(workRect);

        float tx = left + padX;
        float base1 = top + padY + lineH * 0.88f;
        int col = streaming ? latencyColor() : cWarn;
        dotPaint.setColor(col);
        float dotCy = base1 - lineH * 0.32f;
        c.drawCircle(tx + dotR, dotCy, dotR, dotPaint);
        if (streaming && stats.catchingUp) {
            dotPaint.setColor(cWarn);
            c.drawCircle(tx + dp(9f) + dotR, dotCy, dotR, dotPaint);
        }

        float textX = tx + dotSpan;
        c.drawText(rHead, textX, base1, textPaint);

        float base2 = base1 + gap;
        c.drawText(rRate, textX, base2, subPaint);
        if (!rLat.isEmpty()) {
            latPaint.setColor(col);
            c.drawText(rLat, textX + rRateW, base2, latPaint);
        }
        if (hasNote) {
            c.drawText(note, textX, base2 + gap, subPaint);
        }
        c.restore();
    }

    private void drawWaiting(Canvas c) {
        int w = getWidth();
        int h = getHeight();
        if (w <= 0 || h <= 0) {
            return;
        }
        if (w != waitLayoutW) {
            rebuildWaitingLayout(w);
        }
        c.drawRect(0f, 0f, w, h, waitCanvasPaint);

        float maxCardW = Math.min(dp(420f), w - dp(40f));
        float padY = dp(24f);
        float innerW = Math.max(dp(120f), maxCardW - dp(48f));
        String head = status.isEmpty() ? Lang.t("正在查找电脑端…", "Looking for the PC…") : status;

        float badgeD = dp(54f);
        float headGap = dp(18f);
        float headH = centrePaint.getTextSize();
        float subGap = dp(10f);
        float subStep = Math.max(sp(19f), centreSubPaint.getFontSpacing());
        float hintGap = dp(18f);
        float hintStep = Math.max(sp(16f), centreHintPaint.getFontSpacing());
        float hintPadY = dp(8f);
        float hintPillH = waitHintLines.length * hintStep + hintPadY * 2f;

        float cardH = padY * 2f + badgeD + headGap + headH + subGap
                + waitSubLines.length * subStep + hintGap + hintPillH;
        float cx = w * 0.5f;
        float cardL = cx - maxCardW * 0.5f;
        float cardT = h * 0.5f - cardH * 0.5f;

        workRect.set(cardL, cardT, cardL + maxCardW, cardT + cardH);
        c.drawRoundRect(workRect, dp(28f), dp(28f), waitCardPaint);

        float badgeCy = cardT + padY + badgeD * 0.5f;
        c.drawCircle(cx, badgeCy, badgeD * 0.5f, waitBadgePaint);
        drawLinkGlyph(c, cx, badgeCy, dp(26f));

        float headY = badgeCy + badgeD * 0.5f + headGap + headH * 0.85f;
        c.drawText(head, cx, headY, centrePaint);

        float subY = headY + subGap + sp(12f);
        for (int i = 0; i < waitSubLines.length; i++) {
            c.drawText(waitSubLines[i], cx, subY + i * subStep, centreSubPaint);
        }

        float pillW = Math.min(innerW, waitHintMaxW + dp(28f));
        float pillT = subY + Math.max(0, waitSubLines.length - 1) * subStep + hintGap;
        workRect.set(cx - pillW * 0.5f, pillT, cx + pillW * 0.5f, pillT + hintPillH);
        c.drawRoundRect(workRect, hintPillH * 0.5f, hintPillH * 0.5f, waitHintBgPaint);

        float hintTextY = pillT + hintPadY + sp(12.2f);
        for (int i = 0; i < waitHintLines.length; i++) {
            c.drawText(waitHintLines[i], cx, hintTextY + i * hintStep, centreHintPaint);
        }
    }

    private void drawLinkGlyph(Canvas c, float cx, float cy, float size) {
        float u = size / 24f;
        float ox = cx - 12f * u;
        float oy = cy - 12f * u;
        iconRect.set(ox + 2f * u, oy + 4.5f * u, ox + 15.5f * u, oy + 15f * u);
        c.drawRoundRect(iconRect, 2.2f * u, 2.2f * u, waitIconPaint);
        c.drawLine(ox + 6.5f * u, oy + 18.5f * u, ox + 11.5f * u, oy + 18.5f * u, waitIconPaint);
        c.drawLine(ox + 8.8f * u, oy + 15f * u, ox + 8.8f * u, oy + 18.5f * u, waitIconPaint);

        iconRect.set(ox + 15f * u, oy + 8.5f * u, ox + 22f * u, oy + 19.5f * u);
        c.drawRoundRect(iconRect, 2f * u, 2f * u, waitBadgePaint);
        c.drawRoundRect(iconRect, 2f * u, 2f * u, waitIconPaint);
        c.drawLine(ox + 17.5f * u, oy + 17f * u, ox + 19.5f * u, oy + 17f * u, waitIconPaint);
    }

    private static String[] wrapLines(String text, Paint p, float maxW) {
        if (text == null || text.isEmpty() || maxW <= 0f) {
            return new String[]{""};
        }
        if (p.measureText(text) <= maxW) {
            return new String[]{text};
        }
        ArrayList<String> out = new ArrayList<String>(3);
        int start = 0, len = text.length();
        while (start < len && out.size() < 4) {
            int count = p.breakText(text, start, len, true, maxW, null);
            if (count <= 0) break;
            int end = start + count;
            if (end < len) {
                int spIdx = text.lastIndexOf(' ', end);
                if (spIdx > start + count / 2) {
                    end = spIdx + 1;
                }
            }
            out.add(text.substring(start, end).trim());
            start = end;
        }
        return out.toArray(new String[out.size()]);
    }

    private void drawGear(Canvas c) {
        float half = gearR * (dragging ? 1.05f : 1f);
        float rad = Math.min(half * 0.62f, dp(16f));
        workRect.set(gearCx - half, gearCy - half, gearCx + half, gearCy + half);
        c.drawRoundRect(workRect, rad, rad, dragging ? gearPressBg : gearBgPaint);
        gearEdgePaint.setColor(dragging ? cFabStrokePressed : cFabStroke);
        c.drawRoundRect(workRect, rad, rad, gearEdgePaint);

        gearPaint.setStrokeWidth(dp(1.85f));
        gearPaint.setColor(dragging ? cOnPrimaryContainer : cText);
        float span = gearR * 0.48f;
        float knobR = dp(2.3f);
        for (int i = 0; i < 3; i++) {
            float row = gearCy + gearR * (i - 1) * 0.34f;
            float kx = gearCx + span * GEAR_KNOBS[i];
            if (kx - knobR > gearCx - span) {
                c.drawLine(gearCx - span, row, kx - knobR, row, gearPaint);
            }
            if (kx + knobR < gearCx + span) {
                c.drawLine(kx + knobR, row, gearCx + span, row, gearPaint);
            }
            c.drawCircle(kx, row, knobR, gearPaint);
        }
    }

    private boolean onGear(MotionEvent e) {
        float half = Math.max(gearR * 1.25f, dp(22f));
        return Math.abs(e.getX() - gearCx) <= half && Math.abs(e.getY() - gearCy) <= half;
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                if (!gearShown || !onGear(e)) return false;
                dragging = true;
                moved = false;
                downX = e.getX();
                downY = e.getY();
                dragDx = downX - gearCx;
                dragDy = downY - gearCy;
                invalidate();
                return true;
            case MotionEvent.ACTION_MOVE:
                if (!dragging) return false;
                if (!moved && Math.abs(e.getX() - downX) + Math.abs(e.getY() - downY) > dragSlop) {
                    moved = true;
                }
                if (moved) {
                    float m = dp(12) + gearR;
                    gearCx = Math.max(m, Math.min(getWidth() - m, e.getX() - dragDx));
                    gearCy = Math.max(m, Math.min(getHeight() - m, e.getY() - dragDy));
                    gearFx = clamp01((gearCx - m) / Math.max(1f, getWidth() - 2 * m));
                    gearFy = clamp01((gearCy - m) / Math.max(1f, getHeight() - 2 * m));
                    invalidate();
                }
                return true;
            case MotionEvent.ACTION_UP:
                if (!dragging) return false;
                dragging = false;
                invalidate();
                if (moved) {
                    if (listener != null) listener.onGearMoved(gearFx, gearFy);
                } else if (onGear(e) && listener != null) {
                    listener.onGear();
                }
                return true;
            case MotionEvent.ACTION_CANCEL:
                if (!dragging) return false;
                dragging = false;
                invalidate();
                return true;
            default:
                return dragging;
        }
    }
}
