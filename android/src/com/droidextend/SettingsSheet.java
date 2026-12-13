package com.droidextend;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Typeface;
import android.util.DisplayMetrics;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/**
 * Pure-Android MD3 modal sheets extracted from MainActivity:
 * display settings, language picker, and non-dismissible privacy terms.
 */
final class SettingsSheet {

    interface Host {
        boolean isPortrait();
        void onHudToggle(boolean on);
        void onFillToggle(boolean on);
        void onOrientationChanged();
        void onGearSizeChanged(int level);
        void onGearReset();
        void onLanguageChanged(String code);
        void onPrivacyAccepted();
        void onPrivacyDeclined();
        void onSettingsVisibility(boolean visible);
    }

    private interface Pick {
        void onPick(int index);
    }

    private static final Typeface MEDIUM = Typeface.create("sans-serif-medium", Typeface.NORMAL);
    private static final Typeface REGULAR = Typeface.create("sans-serif", Typeface.NORMAL);

    private final Activity act;
    private final FrameLayout root;
    private final Prefs prefs;
    private final Host host;
    private final float d;

    private View sheet;
    private View langSheet;
    private View termsSheet;
    private TextView keepAliveBanner;

    SettingsSheet(Activity act, FrameLayout root, Prefs prefs, Host host) {
        this.act = act;
        this.root = root;
        this.prefs = prefs;
        this.host = host;
        this.d = act.getResources().getDisplayMetrics().density;
    }

    private float dp(float v) { return v * d; }
    private int dpx(float v) { return Math.round(v * d); }
    private int c(int resId) { return act.getResources().getColor(resId); }

    boolean isTermsShowing() {
        return termsSheet != null;
    }

    /** Handles back press; returns true if a modal consumed it. */
    boolean handleBack() {
        if (termsSheet != null) {
            return true;
        }
        if (langSheet != null) {
            hideLangPicker();
            return true;
        }
        if (sheet != null) {
            hideSettings();
            return true;
        }
        return false;
    }

    /** Dismiss settings/lang sheets on rotation and rebuild terms sheet if visible. */
    void onConfigChanged() {
        if (langSheet != null) {
            hideLangPicker();
        }
        if (sheet != null) {
            hideSettings();
        }
        if (termsSheet != null) {
            root.removeView(termsSheet);
            termsSheet = null;
            showPrivacy();
        }
    }

    /** Refresh battery restriction banner when returning from Android system settings. */
    void refreshKeepAlive() {
        if (keepAliveBanner != null && sheet != null) {
            styleKeepAliveBanner(keepAliveBanner);
        }
    }

    // ------------------------------------------------------------- display settings
    void showSettings() {
        if (sheet != null) {
            return;
        }
        host.onSettingsVisibility(true);
        DisplayMetrics dm = act.getResources().getDisplayMetrics();
        int sheetW = Math.min(dpx(540), dm.widthPixels - dpx(36));
        int maxScrollH = Math.max(dpx(180), dm.heightPixels - dpx(196));

        LinearLayout container = modalBox(R.color.md_surface_low);

        // Top handle pill
        View handle = new View(act);
        handle.setBackground(Md3Ui.roundBg(c(R.color.md_surface_highest), dp(2)));
        LinearLayout.LayoutParams hlp = new LinearLayout.LayoutParams(dpx(36), dpx(4));
        hlp.gravity = Gravity.CENTER_HORIZONTAL;
        hlp.topMargin = dpx(10);
        container.addView(handle, hlp);

        // Sticky header
        LinearLayout header = sheetHeader(Md3Ui.ICO_TUNE, Lang.t("显示设置", "Display settings"), true);
        header.setPadding(dpx(20), dpx(10), dpx(14), dpx(12));
        container.addView(header);

        LinearLayout content = new LinearLayout(act);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dpx(16), 0, dpx(16), dpx(8));

        // Card 1: Display
        content.addView(sectionHeader(Lang.t("常规与画面", "Display"), false));
        LinearLayout card1 = tonalCard();
        card1.addView(buildLangRow());
        card1.addView(cardDivider(true));
        card1.addView(switchRow(
                Md3Ui.ICO_HUD,
                Lang.t("状态浮窗", "Status overlay"),
                Lang.t("实时显示码率、帧率与上屏延迟", "Live bitrate, frame rate and latency"),
                prefs.showHud(), true,
                new Md3Ui.Md3Switch.OnChanged() {
                    @Override public void onChanged(boolean on) {
                        prefs.set(Prefs.SHOW_HUD, on);
                        host.onHudToggle(on);
                    }
                }));
        card1.addView(cardDivider(true));
        boolean inPortrait = host.isPortrait();
        card1.addView(switchRow(
                Md3Ui.ICO_FILL,
                Lang.t("画面铺满屏幕", "Fill the screen"),
                inPortrait
                        ? Lang.t("竖屏时始终整幅显示", "Portrait always shows the full picture")
                        : Lang.t("裁掉多余边缘以消除黑边", "Crop extra edges to remove letterboxing"),
                prefs.fill(), !inPortrait,
                new Md3Ui.Md3Switch.OnChanged() {
                    @Override public void onChanged(boolean on) {
                        prefs.set(Prefs.FILL, on);
                        host.onFillToggle(on);
                    }
                }));
        content.addView(card1);

        // Card 2: Orientation & Floating Button
        content.addView(sectionHeader(Lang.t("方向与悬浮按钮", "Orientation & button"), true));
        LinearLayout card2 = tonalCard();
        final String[] orientVals = {Prefs.ORIENT_AUTO, Prefs.ORIENT_LANDSCAPE, Prefs.ORIENT_PORTRAIT};
        String[] orientNames = {Lang.t("跟随平板", "Follow"), Lang.t("一直横屏", "Landscape"), Lang.t("一直竖屏", "Portrait")};
        int orientAt = 0;
        for (int i = 0; i < orientVals.length; i++) {
            if (orientVals[i].equals(prefs.orientation())) orientAt = i;
        }
        card2.addView(segmentBlock(Md3Ui.ICO_ROTATE, Lang.t("屏幕方向", "Screen direction"),
                orientNames, orientAt, new Pick() {
                    @Override public void onPick(int i) {
                        prefs.setOrientation(orientVals[i]);
                        AppLog.i("ui    屏幕方向 -> " + orientVals[i]);
                        host.onOrientationChanged();
                        hideSettings();
                    }
                }));
        card2.addView(cardDivider(false));
        String[] gearNames = {Lang.t("小", "Small"), Lang.t("中", "Medium"), Lang.t("大", "Large"), Lang.t("特大", "XL")};
        card2.addView(segmentBlock(Md3Ui.ICO_SIZE, Lang.t("设置按钮大小", "Settings button size"),
                gearNames, prefs.gearSize(), new Pick() {
                    @Override public void onPick(int i) {
                        prefs.setGearSize(i);
                        host.onGearSizeChanged(i);
                        AppLog.i("ui    按钮大小 -> " + i);
                    }
                }));
        card2.addView(cardDivider(false));
        card2.addView(buildResetButtonRow());
        content.addView(card2);

        // Card 3: Touch Cheat-Sheet
        content.addView(sectionHeader(Lang.t("触摸操作", "Touch controls"), true));
        content.addView(buildTouchCard());

        // Card 4: Keep-Alive, Logging & Animation
        content.addView(sectionHeader(Lang.t("后台保活与系统", "System & keep-alive"), true));
        content.addView(buildSystemCard());

        TextView hint = new TextView(act);
        hint.setText(Lang.t(
                "浮窗仅占用左上角，悬浮按钮可拖动并随时打开设置；其它区域点按直达电脑。",
                "The overlay stays in the top-left corner and the draggable button opens settings; taps anywhere else go straight to the PC."));
        hint.setTextColor(c(R.color.md_on_surface_muted));
        hint.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        hint.setLineSpacing(0f, 1.4f);
        hint.setPadding(dpx(6), dpx(12), dpx(6), dpx(4));
        content.addView(hint);

        MaxHeightScrollView scroll = new MaxHeightScrollView(act, maxScrollH);
        scroll.addView(content);
        container.addView(scroll, matchWrap());

        // Sticky footer button
        FrameLayout footer = new FrameLayout(act);
        footer.setPadding(dpx(16), dpx(10), dpx(16), dpx(16));
        TextView close = primaryButton(Lang.t("完成", "Done"), new View.OnClickListener() {
            @Override public void onClick(View v) { hideSettings(); }
        });
        footer.addView(close, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dpx(46)));
        container.addView(footer);

        sheet = presentScrim(container, sheetW, new Runnable() {
            @Override public void run() { hideSettings(); }
        });
        AppLog.i("ui    打开显示设置");
    }

    void hideSettings() {
        if (langSheet != null) {
            hideLangPicker();
        }
        if (sheet == null) {
            return;
        }
        View gone = sheet;
        sheet = null;
        keepAliveBanner = null;
        host.onSettingsVisibility(false);
        dismissView(gone);
    }

    // ------------------------------------------------------------- language picker
    private void showLangPicker() {
        if (langSheet != null) {
            return;
        }
        DisplayMetrics dm = act.getResources().getDisplayMetrics();
        int dlgW = Math.min(dpx(340), dm.widthPixels - dpx(48));

        LinearLayout box = modalBox(R.color.md_surface_high);
        box.setPadding(dpx(16), dpx(20), dpx(16), dpx(16));

        TextView ttl = new TextView(act);
        ttl.setText(Lang.t("选择语言", "Choose language"));
        ttl.setTextColor(c(R.color.md_on_surface));
        ttl.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16.5f);
        ttl.setTypeface(MEDIUM);
        ttl.setPadding(dpx(8), 0, dpx(8), dpx(12));
        box.addView(ttl);

        String[] codes = Lang.choices();
        String cur = prefs.lang();
        for (int i = 0; i < codes.length; i++) {
            final String code = codes[i];
            boolean on = code.equals(cur);
            LinearLayout row = new LinearLayout(act);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setMinimumHeight(dpx(48));
            row.setPadding(dpx(14), dpx(10), dpx(14), dpx(10));
            row.setBackground(Md3Ui.rippleRound(
                    on ? c(R.color.md_primary_container) : 0x00000000, c(R.color.md_ripple), dp(14)));
            LinearLayout.LayoutParams rlp = matchWrap();
            if (i > 0) rlp.topMargin = dpx(4);

            TextView name = new TextView(act);
            name.setText(Lang.label(code));
            name.setTextColor(on ? c(R.color.md_on_primary_container) : c(R.color.md_on_surface));
            name.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f);
            name.setTypeface(on ? MEDIUM : REGULAR);
            row.addView(name, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            if (on) {
                row.addView(new Md3Ui.IconView(act, Md3Ui.ICO_CHECK, c(R.color.md_on_primary_container), 2.1f),
                        new LinearLayout.LayoutParams(dpx(18), dpx(18)));
            }
            row.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) {
                    hideLangPicker();
                    if (!code.equals(prefs.lang())) {
                        host.onLanguageChanged(code);
                    }
                }
            });
            box.addView(row, rlp);
        }

        TextView cancel = new TextView(act);
        cancel.setText(Lang.t("取消", "Cancel"));
        cancel.setGravity(Gravity.CENTER);
        cancel.setTextColor(c(R.color.md_primary));
        cancel.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f);
        cancel.setTypeface(MEDIUM);
        cancel.setBackground(Md3Ui.rippleBorderlessRound(c(R.color.md_ripple), dp(20)));
        cancel.setPadding(dpx(16), 0, dpx(16), 0);
        cancel.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { hideLangPicker(); }
        });
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dpx(40));
        clp.gravity = Gravity.END;
        clp.topMargin = dpx(10);
        box.addView(cancel, clp);

        langSheet = presentScrim(box, dlgW, new Runnable() {
            @Override public void run() { hideLangPicker(); }
        });
    }

    private void hideLangPicker() {
        if (langSheet == null) return;
        View gone = langSheet;
        langSheet = null;
        dismissView(gone);
    }

    // ------------------------------------------------------------- privacy terms
    void showPrivacy() {
        if (termsSheet != null) {
            return;
        }
        DisplayMetrics dm = act.getResources().getDisplayMetrics();
        int dlgW = Math.min(dpx(520), dm.widthPixels - dpx(36));
        int maxBodyH = Math.max(dpx(150), dm.heightPixels - dpx(240));

        LinearLayout box = modalBox(R.color.md_surface_low);
        box.setPadding(dpx(20), dpx(20), dpx(20), dpx(18));
        box.addView(sheetHeader(Md3Ui.ICO_SHIELD, Terms.title(), false));

        MaxHeightScrollView scroll = new MaxHeightScrollView(act, maxBodyH);
        scroll.setBackground(Md3Ui.roundBg(c(R.color.md_log_bg), dp(16)));
        TextView body = new TextView(act);
        body.setText(Terms.body());
        body.setTextColor(c(R.color.md_on_surface_variant));
        body.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        body.setLineSpacing(0f, 1.48f);
        body.setPadding(dpx(14), dpx(12), dpx(14), dpx(12));
        scroll.addView(body);
        LinearLayout.LayoutParams slp = matchWrap();
        slp.topMargin = dpx(14);
        box.addView(scroll, slp);

        LinearLayout acts = new LinearLayout(act);
        acts.setOrientation(LinearLayout.HORIZONTAL);
        acts.setGravity(Gravity.END | Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams alp = matchWrap();
        alp.topMargin = dpx(16);

        TextView no = new TextView(act);
        no.setText(Terms.decline());
        no.setGravity(Gravity.CENTER);
        no.setTextColor(c(R.color.md_on_surface_variant));
        no.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f);
        no.setTypeface(MEDIUM);
        no.setBackground(Md3Ui.rippleBorderlessRound(c(R.color.md_ripple), dp(22)));
        no.setPadding(dpx(16), 0, dpx(16), 0);
        no.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { host.onPrivacyDeclined(); }
        });
        LinearLayout.LayoutParams nlp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dpx(42));
        nlp.rightMargin = dpx(8);
        acts.addView(no, nlp);

        TextView yes = primaryButton(Terms.agree(), new View.OnClickListener() {
            @Override public void onClick(View v) {
                prefs.setPrivacy(Terms.VERSION);
                View gone = termsSheet;
                termsSheet = null;
                dismissView(gone);
                AppLog.i("已接受使用条款与隐私说明 v" + Terms.VERSION);
                host.onPrivacyAccepted();
            }
        });
        yes.setPadding(dpx(20), 0, dpx(20), 0);
        yes.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f);
        acts.addView(yes, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dpx(42)));
        box.addView(acts, alp);

        termsSheet = presentScrim(box, dlgW, null);
    }

    // ------------------------------------------------------------- card builders
    private LinearLayout buildLangRow() {
        LinearLayout row = new LinearLayout(act);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dpx(54));
        row.setPadding(dpx(16), dpx(12), dpx(14), dpx(12));
        row.setBackground(Md3Ui.rippleBorderlessRound(c(R.color.md_ripple), dp(14)));
        row.addView(rowIcon(Md3Ui.ICO_LANG));

        TextView title = new TextView(act);
        title.setText(Lang.t("语言", "Language"));
        title.setTextColor(c(R.color.md_on_surface));
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f);
        title.setTypeface(MEDIUM);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        tlp.leftMargin = dpx(14);
        row.addView(title, tlp);

        TextView val = new TextView(act);
        val.setText(Lang.label(prefs.lang()));
        val.setTextColor(c(R.color.md_on_primary_container));
        val.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        val.setBackground(Md3Ui.roundBg(c(R.color.md_primary_container), dp(99)));
        val.setPadding(dpx(11), dpx(4), dpx(11), dpx(4));
        row.addView(val);

        LinearLayout.LayoutParams chlp = new LinearLayout.LayoutParams(dpx(18), dpx(18));
        chlp.leftMargin = dpx(6);
        row.addView(new Md3Ui.IconView(act, Md3Ui.ICO_CHEVRON, c(R.color.md_on_surface_variant)), chlp);
        row.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { showLangPicker(); }
        });
        return row;
    }

    private LinearLayout buildResetButtonRow() {
        LinearLayout row = new LinearLayout(act);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dpx(50));
        row.setPadding(dpx(16), dpx(11), dpx(14), dpx(11));
        row.setBackground(Md3Ui.rippleBorderlessRound(c(R.color.md_ripple), dp(14)));
        row.addView(rowIcon(Md3Ui.ICO_RESET));
        TextView lbl = new TextView(act);
        lbl.setText(Lang.t("把悬浮按钮放回右上角", "Reset button to top-right corner"));
        lbl.setTextColor(c(R.color.md_primary));
        lbl.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f);
        lbl.setTypeface(MEDIUM);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp.leftMargin = dpx(14);
        row.addView(lbl, lp);
        row.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                prefs.setGear(1f, 0f);
                host.onGearReset();
                AppLog.i("ui    按钮位置复位");
                Toast.makeText(act, Lang.t("按钮已回到右上角", "Button reset to top-right"), Toast.LENGTH_SHORT).show();
            }
        });
        return row;
    }

    private LinearLayout buildTouchCard() {
        LinearLayout card = tonalCard();
        LinearLayout wrap = new LinearLayout(act);
        wrap.setOrientation(LinearLayout.VERTICAL);
        wrap.setPadding(dpx(16), dpx(14), dpx(16), dpx(14));

        String[][] gestures = {
                {Lang.t("单指点击", "1-finger tap"), Lang.t("单击左键", "Left click")},
                {Lang.t("单指连点两下", "1-finger double tap"), Lang.t("双击左键", "Left double-click")},
                {Lang.t("单指拖动", "1-finger drag"), Lang.t("按住左键拖动", "Left drag / select")},
                {Lang.t("单指长按 0.5 秒", "1-finger hold 0.5s"), Lang.t("单击右键", "Right click")},
                {Lang.t("双指上下滑动", "2-finger slide"), Lang.t("滚轮滚动", "Mouse wheel")},
                {Lang.t("双指快速轻点", "2-finger tap"), Lang.t("单击右键", "Right click")},
        };
        for (int i = 0; i < gestures.length; i++) {
            LinearLayout gRow = new LinearLayout(act);
            gRow.setOrientation(LinearLayout.HORIZONTAL);
            gRow.setGravity(Gravity.CENTER_VERTICAL);
            LinearLayout.LayoutParams glp = matchWrap();
            if (i > 0) glp.topMargin = dpx(7);

            TextView key = new TextView(act);
            key.setText(gestures[i][0]);
            key.setTextColor(c(R.color.md_on_surface));
            key.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
            key.setBackground(Md3Ui.roundBg(c(R.color.md_surface_high), dp(99)));
            key.setPadding(dpx(10), dpx(4), dpx(10), dpx(4));
            gRow.addView(key);

            TextView val = new TextView(act);
            val.setText(gestures[i][1]);
            val.setTextColor(c(R.color.md_on_surface_variant));
            val.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
            val.setGravity(Gravity.END);
            LinearLayout.LayoutParams vlp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            vlp.leftMargin = dpx(10);
            gRow.addView(val, vlp);
            wrap.addView(gRow, glp);
        }

        TextView foot = new TextView(act);
        foot.setText(Lang.t(
                "轻触抖动不会误触发拖动；双击自动对齐首落点；拖动按约 60 fps 发送最新坐标。",
                "Tap wobble is filtered out, double-taps snap to the first point, and drags stream at ~60 fps."));
        foot.setTextColor(c(R.color.md_on_surface_muted));
        foot.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        foot.setLineSpacing(0f, 1.4f);
        LinearLayout.LayoutParams flp = matchWrap();
        flp.topMargin = dpx(11);
        wrap.addView(foot, flp);
        card.addView(wrap);
        return card;
    }

    private LinearLayout buildSystemCard() {
        LinearLayout card = tonalCard();
        LinearLayout kaWrap = new LinearLayout(act);
        kaWrap.setOrientation(LinearLayout.VERTICAL);
        kaWrap.setPadding(dpx(16), dpx(14), dpx(16), dpx(14));
        kaWrap.addView(subRowHeader(Md3Ui.ICO_BATTERY, Lang.t("后台保活", "Staying alive in background")));

        keepAliveBanner = new TextView(act);
        keepAliveBanner.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        keepAliveBanner.setPadding(dpx(12), dpx(8), dpx(12), dpx(8));
        styleKeepAliveBanner(keepAliveBanner);
        LinearLayout.LayoutParams kslp = matchWrap();
        kslp.topMargin = dpx(10);
        kaWrap.addView(keepAliveBanner, kslp);

        LinearLayout kaBtns = new LinearLayout(act);
        kaBtns.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams kblp = matchWrap();
        kblp.topMargin = dpx(10);

        if (KeepAlive.supportsBatteryWhitelist()) {
            TextView kaBat = tonalPillButton(Lang.t("关掉省电限制", "Battery whitelist"), true);
            kaBat.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { openExternalSettings(KeepAlive.batteryIntent(act)); }
            });
            LinearLayout.LayoutParams b1 = new LinearLayout.LayoutParams(0, dpx(40), 1f);
            b1.rightMargin = dpx(4);
            kaBtns.addView(kaBat, b1);
        }

        final Intent vendor = KeepAlive.autostartIntent(act);
        TextView kaAuto = tonalPillButton(
                vendor != null ? Lang.t("自启动管理", "Auto-start") : Lang.t("应用信息", "App info"), false);
        kaAuto.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                openExternalSettings(vendor != null ? vendor : KeepAlive.detailsIntent(act));
            }
        });
        LinearLayout.LayoutParams b2 = new LinearLayout.LayoutParams(0, dpx(40), 1f);
        if (KeepAlive.supportsBatteryWhitelist()) b2.leftMargin = dpx(4);
        kaBtns.addView(kaAuto, b2);
        kaWrap.addView(kaBtns, kblp);

        TextView kaHint = new TextView(act);
        String lock = Lang.t(
                "在「最近任务」里把本应用下拉锁定，按「清理全部」时才不会被一起清掉。",
                "Lock this app in recents (pull its card down) so \"clear all\" spares it.");
        kaHint.setText(KeepAlive.isStrictVendor()
                ? Lang.t("这台手机的系统对后台管得比较严，建议同时把本应用加进自启动白名单。",
                         "This device aggressively kills background apps -- add us to its auto-start whitelist.")
                  + "\n" + lock
                : lock);
        kaHint.setTextColor(c(R.color.md_on_surface_muted));
        kaHint.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        kaHint.setLineSpacing(0f, 1.4f);
        LinearLayout.LayoutParams khlp = matchWrap();
        khlp.topMargin = dpx(9);
        kaWrap.addView(kaHint, khlp);
        card.addView(kaWrap);

        card.addView(cardDivider(false));

        final LinearLayout logBox = new LinearLayout(act);
        logBox.setOrientation(LinearLayout.VERTICAL);
        logBox.setBackground(Md3Ui.roundBg(c(R.color.md_log_bg), dp(14)));
        logBox.setPadding(dpx(12), dpx(10), dpx(12), dpx(10));
        LinearLayout.LayoutParams lblp = matchWrap();
        lblp.leftMargin = dpx(16);
        lblp.rightMargin = dpx(16);
        lblp.bottomMargin = dpx(12);
        logBox.setLayoutParams(lblp);
        logBox.setVisibility(prefs.logging() ? View.VISIBLE : View.GONE);

        TextView logPath = new TextView(act);
        logPath.setText(Lang.t("日志文件：", "Log file: ") + "\n" + AppLog.path());
        logPath.setTextColor(c(R.color.md_on_surface_variant));
        logPath.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        logPath.setTypeface(Typeface.MONOSPACE);
        logPath.setTextIsSelectable(true);
        logBox.addView(logPath);

        TextView clear = tonalPillButton(Lang.t("清空日志", "Clear log"), false);
        clear.setPadding(dpx(16), 0, dpx(16), 0);
        clear.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                AppLog.clear();
                AppLog.i("log   用户清空了日志文件");
                Toast.makeText(act, Lang.t("已清空日志", "Log cleared"), Toast.LENGTH_SHORT).show();
            }
        });
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dpx(36));
        clp.topMargin = dpx(8);
        logBox.addView(clear, clp);

        card.addView(switchRow(
                Md3Ui.ICO_LOG,
                Lang.t("把日志写到文件", "Write log to file"),
                Lang.t("默认关闭，仅在排查问题时开启", "Off by default; enable for diagnostics"),
                prefs.logging(), true,
                new Md3Ui.Md3Switch.OnChanged() {
                    @Override public void onChanged(boolean on) {
                        prefs.set(Prefs.LOGGING, on);
                        AppLog.setEnabled(on);
                        logBox.setVisibility(on ? View.VISIBLE : View.GONE);
                    }
                }));
        card.addView(logBox);

        card.addView(cardDivider(true));
        card.addView(switchRow(
                Md3Ui.ICO_ANIM,
                Lang.t("界面动画", "Interface animation"),
                Lang.t("面板展开与轻触过渡效果", "Sheet transitions and press feedback"),
                prefs.anim(), true,
                new Md3Ui.Md3Switch.OnChanged() {
                    @Override public void onChanged(boolean on) {
                        prefs.set(Prefs.ANIM, on);
                    }
                }));
        return card;
    }

    private void styleKeepAliveBanner(TextView tv) {
        boolean r = KeepAlive.batteryRestricted(act);
        tv.setText(KeepAlive.stateText(act));
        tv.setTextColor(r ? c(R.color.md_on_warn_container) : c(R.color.md_on_good_container));
        tv.setBackground(Md3Ui.roundBg(
                r ? c(R.color.md_warn_container) : c(R.color.md_good_container), dp(12)));
    }

    // ------------------------------------------------------------- shared MD3 helpers
    private LinearLayout modalBox(int bgColorRes) {
        LinearLayout box = new LinearLayout(act);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(Md3Ui.roundBg(c(bgColorRes), dp(28)));
        box.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { }
        });
        return box;
    }

    private FrameLayout presentScrim(View content, int widthPx, final Runnable onDismiss) {
        FrameLayout scrim = new FrameLayout(act);
        scrim.setBackgroundColor(c(R.color.md_scrim));
        scrim.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                if (onDismiss != null) onDismiss.run();
            }
        });
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(widthPx, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.gravity = Gravity.CENTER;
        scrim.addView(content, lp);
        root.addView(scrim, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        Anim.in(scrim, act, prefs);
        return scrim;
    }

    private void dismissView(final View v) {
        if (v == null) return;
        Anim.out(v, act, prefs, new Runnable() {
            @Override public void run() { root.removeView(v); }
        });
    }

    private LinearLayout sheetHeader(int iconKind, String titleText, boolean showClose) {
        LinearLayout head = new LinearLayout(act);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);

        FrameLayout badge = new FrameLayout(act);
        badge.setBackground(Md3Ui.roundBg(c(R.color.md_primary_container), dp(18)));
        FrameLayout.LayoutParams ip = new FrameLayout.LayoutParams(dpx(18), dpx(18));
        ip.gravity = Gravity.CENTER;
        badge.addView(new Md3Ui.IconView(act, iconKind, c(R.color.md_on_primary_container)), ip);
        head.addView(badge, new LinearLayout.LayoutParams(dpx(36), dpx(36)));

        TextView ttl = new TextView(act);
        ttl.setText(titleText);
        ttl.setTextColor(c(R.color.md_on_surface));
        ttl.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f);
        ttl.setTypeface(MEDIUM);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        tlp.leftMargin = dpx(12);
        head.addView(ttl, tlp);

        if (showClose) {
            FrameLayout closeBtn = new FrameLayout(act);
            closeBtn.setBackground(Md3Ui.rippleRound(c(R.color.md_surface_container), c(R.color.md_ripple), dp(20)));
            closeBtn.setContentDescription(Lang.t("关闭", "Close"));
            FrameLayout.LayoutParams xp = new FrameLayout.LayoutParams(dpx(18), dpx(18));
            xp.gravity = Gravity.CENTER;
            closeBtn.addView(new Md3Ui.IconView(act, Md3Ui.ICO_CLOSE, c(R.color.md_on_surface_variant)), xp);
            closeBtn.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { hideSettings(); }
            });
            head.addView(closeBtn, new LinearLayout.LayoutParams(dpx(40), dpx(40)));
        }
        return head;
    }

    private TextView sectionHeader(String text, boolean topSpace) {
        TextView t = new TextView(act);
        t.setText(text);
        t.setTextColor(c(R.color.md_primary));
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        t.setTypeface(MEDIUM);
        t.setPadding(dpx(8), topSpace ? dpx(14) : dpx(2), dpx(8), dpx(6));
        return t;
    }

    private LinearLayout tonalCard() {
        LinearLayout card = new LinearLayout(act);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(Md3Ui.roundBg(c(R.color.md_surface_container), dp(20)));
        return card;
    }

    private View cardDivider(boolean insetForIcon) {
        View line = new View(act);
        line.setBackgroundColor(c(R.color.md_outline_variant));
        line.setAlpha(0.6f);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, dpx(0.8f)));
        lp.leftMargin = dpx(insetForIcon ? 50 : 16);
        lp.rightMargin = dpx(16);
        line.setLayoutParams(lp);
        return line;
    }

    private View rowIcon(int kind) {
        Md3Ui.IconView iv = new Md3Ui.IconView(act, kind, c(R.color.md_on_surface_variant));
        iv.setLayoutParams(new LinearLayout.LayoutParams(dpx(20), dpx(20)));
        return iv;
    }

    private LinearLayout subRowHeader(int iconKind, String label) {
        LinearLayout row = new LinearLayout(act);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.addView(rowIcon(iconKind));
        TextView t = new TextView(act);
        t.setText(label);
        t.setTextColor(c(R.color.md_on_surface));
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f);
        t.setTypeface(MEDIUM);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = dpx(12);
        row.addView(t, lp);
        return row;
    }

    private LinearLayout switchRow(int iconKind, String title, String subtitle,
                                   boolean initial, boolean enabled,
                                   Md3Ui.Md3Switch.OnChanged listener) {
        LinearLayout row = new LinearLayout(act);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dpx(58));
        row.setPadding(dpx(16), dpx(11), dpx(16), dpx(11));
        if (enabled) {
            row.setBackground(Md3Ui.rippleBorderlessRound(c(R.color.md_ripple), dp(14)));
        } else {
            row.setAlpha(0.45f);
        }
        row.addView(rowIcon(iconKind));

        LinearLayout txt = new LinearLayout(act);
        txt.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        tlp.leftMargin = dpx(14);
        tlp.rightMargin = dpx(12);

        TextView tvTitle = new TextView(act);
        tvTitle.setText(title);
        tvTitle.setTextColor(c(R.color.md_on_surface));
        tvTitle.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f);
        tvTitle.setTypeface(MEDIUM);
        txt.addView(tvTitle);

        if (subtitle != null && !subtitle.isEmpty()) {
            TextView tvSub = new TextView(act);
            tvSub.setText(subtitle);
            tvSub.setTextColor(c(R.color.md_on_surface_variant));
            tvSub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
            tvSub.setPadding(0, dpx(2), 0, 0);
            txt.addView(tvSub);
        }
        row.addView(txt, tlp);

        final Md3Ui.Md3Switch sw = new Md3Ui.Md3Switch(act, prefs, initial);
        sw.setEnabled(enabled);
        sw.setOnChanged(listener);
        row.addView(sw);
        if (enabled) {
            row.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { sw.toggle(); }
            });
        }
        return row;
    }

    private LinearLayout segmentBlock(int iconKind, String label, String[] names, int checked, Pick pick) {
        LinearLayout blk = new LinearLayout(act);
        blk.setOrientation(LinearLayout.VERTICAL);
        blk.setPadding(dpx(16), dpx(13), dpx(16), dpx(14));
        blk.addView(subRowHeader(iconKind, label));
        LinearLayout.LayoutParams lp = matchWrap();
        lp.topMargin = dpx(10);
        blk.addView(segment(names, checked, pick), lp);
        return blk;
    }

    private LinearLayout segment(String[] labels, int checked, final Pick pick) {
        LinearLayout row = new LinearLayout(act);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setBackground(Md3Ui.roundBg(c(R.color.md_surface_high), dp(22)));
        int pad = dpx(4);
        row.setPadding(pad, pad, pad, pad);

        final TextView[] cells = new TextView[labels.length];
        final int[] at = {Math.max(0, Math.min(labels.length - 1, checked))};
        for (int i = 0; i < labels.length; i++) {
            final int idx = i;
            TextView cell = new TextView(act);
            cell.setText(labels[i]);
            cell.setGravity(Gravity.CENTER);
            cell.setSingleLine(true);
            cell.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
            cell.setPadding(dpx(4), dpx(9), dpx(4), dpx(9));
            cell.setLayoutParams(new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            cell.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) {
                    if (at[0] == idx) return;
                    at[0] = idx;
                    paintSegments(cells, idx);
                    pick.onPick(idx);
                }
            });
            cells[i] = cell;
            row.addView(cell);
        }
        paintSegments(cells, at[0]);
        return row;
    }

    private void paintSegments(TextView[] cells, int checked) {
        for (int i = 0; i < cells.length; i++) {
            boolean on = i == checked;
            cells[i].setBackground(Md3Ui.rippleRound(
                    on ? c(R.color.md_primary_container) : 0x00000000, c(R.color.md_ripple), dp(18)));
            cells[i].setTextColor(on ? c(R.color.md_on_primary_container) : c(R.color.md_on_surface_variant));
            cells[i].setTypeface(on ? MEDIUM : REGULAR);
        }
    }

    private TextView tonalPillButton(String text, boolean accentTonal) {
        TextView b = new TextView(act);
        b.setText(text);
        b.setGravity(Gravity.CENTER);
        b.setSingleLine(true);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
        b.setTypeface(MEDIUM);
        b.setTextColor(accentTonal ? c(R.color.md_on_primary_container) : c(R.color.md_on_surface));
        b.setBackground(Md3Ui.rippleRound(
                accentTonal ? c(R.color.md_primary_container) : c(R.color.md_surface_high),
                c(R.color.md_ripple), dp(20)));
        feel(b);
        return b;
    }

    private TextView primaryButton(String text, View.OnClickListener onClick) {
        TextView b = new TextView(act);
        b.setText(text);
        b.setGravity(Gravity.CENTER);
        b.setTextColor(c(R.color.md_on_primary));
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f);
        b.setTypeface(MEDIUM);
        b.setBackground(Md3Ui.rippleRound(c(R.color.md_primary), 0x260B2F4F, dp(24)));
        b.setOnClickListener(onClick);
        feel(b);
        return b;
    }

    private void feel(View v) {
        v.setOnTouchListener(new View.OnTouchListener() {
            @Override public boolean onTouch(View view, MotionEvent e) {
                if (e.getActionMasked() == MotionEvent.ACTION_DOWN) {
                    Anim.tap(view, act, prefs);
                }
                return false;
            }
        });
    }

    private void openExternalSettings(Intent i) {
        try {
            act.startActivity(i);
        } catch (Throwable t) {
            AppLog.w("ui    打不开设置页", t);
            Toast.makeText(act, Lang.t("这台手机没有这个设置页", "This phone has no such settings page"),
                    Toast.LENGTH_SHORT).show();
        }
    }

    private static LinearLayout.LayoutParams matchWrap() {
        return new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
    }

    private static final class MaxHeightScrollView extends ScrollView {
        private final int maxHeightPx;

        MaxHeightScrollView(Context ctx, int maxHeightPx) {
            super(ctx);
            this.maxHeightPx = maxHeightPx;
            setVerticalScrollBarEnabled(false);
            setOverScrollMode(OVER_SCROLL_IF_CONTENT_SCROLLS);
        }

        @Override
        protected void onMeasure(int widthSpec, int heightSpec) {
            super.onMeasure(widthSpec, MeasureSpec.makeMeasureSpec(maxHeightPx, MeasureSpec.AT_MOST));
        }
    }
}
