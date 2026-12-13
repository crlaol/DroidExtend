package com.droidextend;

import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ActivityInfo;
import android.content.res.Configuration;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.Display;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.FrameLayout;

/**
 * DroidExtend Android receiver: renders the PC's extended desktop and forwards
 * single/multi-finger gestures over adb reverse.
 */
public class MainActivity extends Activity implements SurfaceHolder.Callback {

    private static final int PORT = 27183;
    private static final long TAP_MS = 300;
    private static final long LONG_PRESS_MS = 500;

    private VideoSurface surfaceView;
    private HudView hud;
    private SettingsSheet sheets;
    private VideoDecoder decoder;
    private StreamClient client;
    private InputClient input;
    private Prefs prefs;
    private FrameLayout root;
    private BroadcastReceiver screenReceiver;

    private boolean started;
    private boolean privacyAsking;
    private boolean recreatingForLang;
    private int streamFps;
    private volatile double cachedPanelHz;

    // Touch gesture state
    private int gesture; // 0 idle, 1 one finger, 2 two fingers
    private float lastCx, lastCy, startCx, startCy;
    private long gestureStart;
    private float downX, downY;
    private boolean dragging;
    private boolean longPressed;
    private int touchSlop;
    private float tapSlopPx;

    private static final class VideoSurface extends SurfaceView {
        private float aspect = 16f / 9f;
        private boolean fill = true;

        VideoSurface(Context c) {
            super(c);
        }

        void setAspect(float a) {
            if (a > 0.05f && Math.abs(a - aspect) > 0.001f) {
                aspect = a;
                requestLayout();
            }
        }

        float getAspect() {
            return aspect;
        }

        void setFill(boolean on) {
            if (fill != on) {
                fill = on;
                requestLayout();
            }
        }

        @Override
        protected void onMeasure(int widthSpec, int heightSpec) {
            int w = MeasureSpec.getSize(widthSpec);
            int h = MeasureSpec.getSize(heightSpec);
            if (w > 0 && h > 0 && aspect > 0f) {
                if (fill) {
                    if (w / (float) h > aspect) h = Math.round(w / aspect);
                    else w = Math.round(h * aspect);
                } else {
                    if (w / (float) h > aspect) w = Math.round(h * aspect);
                    else h = Math.round(w / aspect);
                }
            }
            setMeasuredDimension(Math.max(1, w), Math.max(1, h));
        }
    }

    /** Isolated API 23+ helper so API 21-22 devices never fail class verification on Display.Mode. */
    private static final class Api23 {
        static Display.Mode pickMode(Display d, int fps) {
            Display.Mode[] modes = d.getSupportedModes();
            if (modes == null || modes.length == 0) {
                return null;
            }
            Display.Mode best = modes[0];
            for (int i = 1; i < modes.length; i++) {
                float a = Math.abs(modes[i].getRefreshRate() - fps);
                float b = Math.abs(best.getRefreshRate() - fps);
                if (a < b - 0.01f
                        || (Math.abs(a - b) <= 0.01f && modes[i].getRefreshRate() > best.getRefreshRate())) {
                    best = modes[i];
                }
            }
            return best;
        }

        static boolean applyMode(WindowManager.LayoutParams lp, Display.Mode want) {
            boolean changed = false;
            if (lp.preferredDisplayModeId != want.getModeId()) {
                lp.preferredDisplayModeId = want.getModeId();
                changed = true;
            }
            if (Math.abs(lp.preferredRefreshRate - want.getRefreshRate()) > 0.01f) {
                lp.preferredRefreshRate = want.getRefreshRate();
                changed = true;
            }
            return changed;
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = new Prefs(this);
        Lang.set(Lang.resolve(prefs.lang(), getResources().getConfiguration().locale));
        AppLog.init(this);
        AppLog.setEnabled(prefs.logging());

        ensureAwake();
        hideSystemUi();
        applyOrientation();
        refreshPanelHz();

        float density = getResources().getDisplayMetrics().density;
        touchSlop = ViewConfiguration.get(this).getScaledTouchSlop();
        tapSlopPx = Math.max(12f * density, touchSlop);

        root = new FrameLayout(this);
        root.setBackgroundColor(getResources().getColor(R.color.md_surface));

        surfaceView = new VideoSurface(this);
        surfaceView.setFill(videoFill());
        surfaceView.getHolder().addCallback(this);
        surfaceView.setOnTouchListener(new View.OnTouchListener() {
            @Override public boolean onTouch(View v, MotionEvent e) {
                return handleTouch(e);
            }
        });
        FrameLayout.LayoutParams vp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
        vp.gravity = Gravity.CENTER;
        root.addView(surfaceView, vp);

        hud = new HudView(this);
        hud.setPanelWanted(prefs.showHud());
        hud.setGearFraction(prefs.gearX(), prefs.gearY());
        hud.setGearSize(prefs.gearSize());
        hud.setListener(new HudView.Listener() {
            @Override public void onGear() { sheets.showSettings(); }
            @Override public void onGearMoved(float fx, float fy) { prefs.setGear(fx, fy); }
        });
        root.addView(hud, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        sheets = new SettingsSheet(this, root, prefs, new SettingsSheet.Host() {
            @Override public boolean isPortrait() { return portraitNow(); }
            @Override public void onHudToggle(boolean on) { hud.setPanelWanted(on); }
            @Override public void onFillToggle(boolean on) { syncFill(); }
            @Override public void onOrientationChanged() { applyOrientation(); syncFill(); }
            @Override public void onGearSizeChanged(int level) { hud.setGearSize(level); }
            @Override public void onGearReset() { hud.setGearFraction(1f, 0f); }
            @Override public void onLanguageChanged(String code) {
                prefs.setLang(code);
                AppLog.i("lang  语言切换到 " + code);
                recreatingForLang = true;
                recreate();
            }
            @Override public void onPrivacyAccepted() {
                privacyAsking = false;
                startClientOnce();
            }
            @Override public void onPrivacyDeclined() {
                AppLog.i("没有同意使用条款，退出。");
                finish();
            }
            @Override public void onSettingsVisibility(boolean visible) {
                if (hud != null) hud.setGearShown(!visible);
            }
        });

        setContentView(root);

        decoder = new VideoDecoder();
        decoder.setSink(new VideoDecoder.Sink() {
            @Override public void onEvent(String msg) {
                StreamClient c = client;
                if (c != null) c.note(msg);
            }
            @Override public void onNeedKeyframe() {
                StreamClient c = client;
                if (c != null) c.requestKeyframe();
            }
        });
        input = new InputClient("127.0.0.1", InputClient.PORT);
        registerScreenReceiver();

        AppLog.i("main  启动 v" + versionName() + "  fill=" + prefs.fill()
                + " hud=" + prefs.showHud() + " orient=" + prefs.orientation()
                + " portrait=" + portraitNow());
    }

    private String versionName() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Exception e) {
            return "?";
        }
    }

    private void hideSystemUi() {
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
    }

    private void applyOrientation() {
        String mode = prefs.orientation();
        int want;
        if (Prefs.ORIENT_PORTRAIT.equals(mode)) {
            want = ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT;
        } else if (Prefs.ORIENT_LANDSCAPE.equals(mode)) {
            want = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE;
        } else {
            want = ActivityInfo.SCREEN_ORIENTATION_FULL_USER;
        }
        try {
            if (getRequestedOrientation() != want) {
                setRequestedOrientation(want);
            }
        } catch (Throwable t) {
            AppLog.i("main  设置方向失败: " + t);
        }
    }

    private boolean portraitNow() {
        return getResources().getConfiguration().orientation == Configuration.ORIENTATION_PORTRAIT;
    }

    private boolean videoFill() {
        return !portraitNow() && prefs.fill();
    }

    private void syncFill() {
        if (surfaceView != null) {
            surfaceView.setFill(videoFill());
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (sheets != null) {
            sheets.refreshKeepAlive();
        }
    }

    @Override
    public void onConfigurationChanged(Configuration cfg) {
        super.onConfigurationChanged(cfg);
        syncFill();
        refreshPanelHz();
        if (sheets != null) {
            sheets.onConfigChanged();
        }
        StreamClient c = client;
        if (c != null) {
            c.setPortrait(cfg.orientation == Configuration.ORIENTATION_PORTRAIT);
        }
        if (streamFps > 0) {
            requestFrameRate(streamFps);
        }
        AppLog.i("main  旋转后 orientation=" + cfg.orientation
                + " fill=" + videoFill() + " " + cfg.screenWidthDp + "x" + cfg.screenHeightDp);
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            hideSystemUi();
            if (streamFps > 0) {
                requestFrameRate(streamFps);
            }
        }
    }

    // ------------------------------------------------------------- touch -> PC
    private float nx(float viewX) { return viewX / Math.max(surfaceView.getWidth(), 1); }
    private float ny(float viewY) { return viewY / Math.max(surfaceView.getHeight(), 1); }
    private float tapUpX(MotionEvent e) { return nx(dragging ? e.getX() : downX); }
    private float tapUpY(MotionEvent e) { return ny(dragging ? e.getY() : downY); }
    private float twoX(MotionEvent e) { return (e.getX(0) + e.getX(1)) * 0.5f * surfaceView.getAspect(); }
    private float twoY(MotionEvent e) { return (e.getY(0) + e.getY(1)) * 0.5f; }

    private final Runnable longPress = new Runnable() {
        @Override public void run() {
            if (gesture != 1 || dragging || longPressed || input == null || !started) {
                return;
            }
            longPressed = true;
            input.touch(InputClient.UP, nx(downX), ny(downY));
            input.touch(InputClient.RCLICK, nx(downX), ny(downY));
            if (AppLog.enabled()) {
                AppLog.i("touch long press -> right click at " + downX + "," + downY);
            }
        }
    };

    private void switchToTwoFinger(MotionEvent e) {
        surfaceView.removeCallbacks(longPress);
        if (gesture == 1 && !longPressed) {
            input.touch(InputClient.UP, tapUpX(e), tapUpY(e));
        }
        gesture = 2;
        lastCx = twoX(e);
        lastCy = twoY(e);
        startCx = lastCx;
        startCy = lastCy;
        gestureStart = SystemClock.elapsedRealtime();
    }

    private boolean handleTouch(MotionEvent e) {
        if (input == null || !started) {
            return true;
        }
        int action = e.getActionMasked();
        if (AppLog.enabled() && (action == MotionEvent.ACTION_DOWN
                || action == MotionEvent.ACTION_POINTER_DOWN
                || action == MotionEvent.ACTION_UP
                || action == MotionEvent.ACTION_POINTER_UP)) {
            AppLog.i("touch action=" + action + " ptrs=" + e.getPointerCount()
                    + " at " + e.getX() + "," + e.getY());
        }
        switch (action) {
            case MotionEvent.ACTION_DOWN:
                gesture = 1;
                dragging = false;
                longPressed = false;
                downX = e.getX();
                downY = e.getY();
                input.touch(InputClient.DOWN, nx(downX), ny(downY));
                surfaceView.postDelayed(longPress, LONG_PRESS_MS);
                return true;

            case MotionEvent.ACTION_POINTER_DOWN:
                switchToTwoFinger(e);
                return true;

            case MotionEvent.ACTION_MOVE:
                if (e.getPointerCount() >= 2) {
                    if (gesture != 2) {
                        switchToTwoFinger(e);
                        return true;
                    }
                    float mx = twoX(e), my = twoY(e);
                    float dx = mx - lastCx, dy = my - lastCy;
                    lastCx = mx;
                    lastCy = my;
                    if (Math.abs(dx) > 0.5f || Math.abs(dy) > 0.5f) {
                        input.scroll(dx, dy);
                    }
                } else if (gesture == 1) {
                    if (!dragging) {
                        if (Math.hypot(e.getX() - downX, e.getY() - downY) <= touchSlop) {
                            return true;
                        }
                        dragging = true;
                        surfaceView.removeCallbacks(longPress);
                    }
                    if (!longPressed) {
                        input.touch(InputClient.MOVE, nx(e.getX()), ny(e.getY()));
                    }
                }
                return true;

            case MotionEvent.ACTION_POINTER_UP:
                if (gesture == 2) {
                    long ms = SystemClock.elapsedRealtime() - gestureStart;
                    float moved = Math.abs(lastCx - startCx) + Math.abs(lastCy - startCy);
                    if (ms < TAP_MS && moved < tapSlopPx) {
                        input.touch(InputClient.RCLICK, nx(e.getX(0)), ny(e.getY(0)));
                    }
                    gesture = 0;
                }
                return true;

            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                surfaceView.removeCallbacks(longPress);
                if (gesture == 1 && !longPressed) {
                    input.touch(InputClient.UP, tapUpX(e), tapUpY(e));
                }
                gesture = 0;
                dragging = false;
                longPressed = false;
                return true;

            default:
                return true;
        }
    }

    // ------------------------------------------------------------- surface & stream
    @Override
    public void surfaceCreated(SurfaceHolder holder) {
        decoder.setSurface(holder.getSurface());
        noteSurface(holder, "created");
        startClientOnce();
        if (streamFps > 0) {
            requestFrameRate(streamFps);
        }
    }

    @Override
    public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {
        decoder.setSurface(holder.getSurface());
        noteSurface(holder, "changed to " + width + "x" + height);
        startClientOnce();
    }

    @Override
    public void surfaceDestroyed(SurfaceHolder holder) {
        noteSurface(holder, "destroyed");
        decoder.setSurface(null);
    }

    private void noteSurface(SurfaceHolder holder, String what) {
        String msg = "surface " + what;
        try {
            android.graphics.Rect f = holder.getSurfaceFrame();
            if (f != null) msg += " frame=" + f.width() + "x" + f.height();
            Surface s = holder.getSurface();
            msg += " valid=" + (s != null && s.isValid());
        } catch (Throwable ignored) { }
        AppLog.i(msg);
        if (decoder != null) {
            decoder.logEvent(msg);
        }
    }

    /** Keep display awake using standard Window flag (releases automatically in background). */
    private void ensureAwake() {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    /** Allow the display to dim after 60 s of disconnect while keeping reconnect alive. */
    private void releaseWake() {
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    private void startClientOnce() {
        if (started) {
            return;
        }
        if (Terms.needsAccept(prefs.privacy())) {
            if (!privacyAsking) {
                privacyAsking = true;
                sheets.showPrivacy();
            }
            return;
        }
        started = true;
        ensureAwake();
        if (input != null) {
            input.start();
        }
        client = new StreamClient("127.0.0.1", PORT, decoder, new StreamClient.Listener() {
            @Override public void onStatus(final String text, final boolean streaming) {
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        if (streaming) ensureAwake();
                        if (hud != null) hud.setStatus(text, streaming);
                    }
                });
            }

            @Override public void onVideoSize(final int w, final int h, final int fps) {
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        if (surfaceView != null && w > 0 && h > 0) {
                            surfaceView.setAspect(w / (float) h);
                        }
                        requestFrameRate(fps);
                    }
                });
            }

            @Override public void onStats(final Stats s) {
                if (s.screenHz <= 0) {
                    s.screenHz = cachedPanelHz;
                }
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        if (hud != null) hud.setStats(s);
                    }
                });
            }

            @Override public void onNote(final String note) {
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        if (hud != null) hud.setNote(note);
                    }
                });
            }

            @Override public void onDisconnected() {
                runOnUiThread(new Runnable() {
                    @Override public void run() {
                        AppLog.i("和电脑端的连接断了一会儿了，先松开屏幕，继续等它回来");
                        releaseWake();
                    }
                });
            }
        }, currentPanelHz());
        client.setPortrait(portraitNow());
        client.start();
        AppLog.i("client started");
    }

    private void requestFrameRate(int fps) {
        if (fps <= 0) {
            return;
        }
        streamFps = fps;
        try {
            Display d = getWindowManager().getDefaultDisplay();
            WindowManager.LayoutParams lp = getWindow().getAttributes();
            boolean changed = false;
            String modeNote = "?";
            if (Build.VERSION.SDK_INT >= 23) {
                Display.Mode want = Api23.pickMode(d, fps);
                if (want != null) {
                    changed = Api23.applyMode(lp, want);
                    modeNote = want.getModeId() + "@" + Math.round(want.getRefreshRate())
                            + (changed ? " requested" : " already set");
                }
            }
            if (changed) {
                getWindow().setAttributes(lp);
            }
            if (Build.VERSION.SDK_INT >= 30 && surfaceView != null) {
                Surface s = surfaceView.getHolder().getSurface();
                if (s != null && s.isValid()) {
                    s.setFrameRate(fps, Surface.FRAME_RATE_COMPATIBILITY_FIXED_SOURCE);
                }
            }
            refreshPanelHz();
            AppLog.i("display " + fps + "fps -> mode " + modeNote
                    + ", panel now " + Math.round(cachedPanelHz) + "Hz");
        } catch (Throwable t) {
            AppLog.w("request frame rate failed: " + t);
        }
    }

    private void refreshPanelHz() {
        try {
            Display d = getWindowManager().getDefaultDisplay();
            if (d != null) {
                cachedPanelHz = d.getRefreshRate();
            }
        } catch (Throwable ignored) { }
    }

    private int currentPanelHz() {
        int hz = (int) Math.round(cachedPanelHz);
        return hz >= 24 && hz <= 300 ? hz : 0;
    }

    private void registerScreenReceiver() {
        screenReceiver = new BroadcastReceiver() {
            @Override public void onReceive(Context context, Intent intent) {
                if (input == null || intent == null) return;
                String action = intent.getAction();
                if (Intent.ACTION_SCREEN_OFF.equals(action)) {
                    input.notice(InputClient.SCREEN_OFF);
                } else if (Intent.ACTION_SCREEN_ON.equals(action)) {
                    input.notice(InputClient.SCREEN_ON);
                }
            }
        };
        IntentFilter filter = new IntentFilter();
        filter.addAction(Intent.ACTION_SCREEN_OFF);
        filter.addAction(Intent.ACTION_SCREEN_ON);
        registerReceiver(screenReceiver, filter);
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (isFinishing() && !recreatingForLang) {
            stopStream(true);
        }
    }

    @Override
    protected void onDestroy() {
        if (screenReceiver != null) {
            try { unregisterReceiver(screenReceiver); } catch (Throwable ignored) { }
            screenReceiver = null;
        }
        stopStream(!recreatingForLang);
        super.onDestroy();
    }

    private void stopStream(boolean notifyPcGone) {
        if (surfaceView != null) {
            surfaceView.removeCallbacks(longPress);
        }
        boolean wasStarted = started;
        started = false;
        if (client != null) {
            client.shutdown();
            client = null;
        }
        if (input != null) {
            if (wasStarted && notifyPcGone) {
                input.notice(InputClient.APP_GONE);
                input.flush(400);
            }
            input.stop();
        }
        if (decoder != null) {
            decoder.reset();
        }
        releaseWake();
    }

    @Override
    public void onBackPressed() {
        if (sheets != null && sheets.handleBack()) {
            return;
        }
        stopStream(true);
        super.onBackPressed();
    }
}
