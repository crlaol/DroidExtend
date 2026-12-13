package com.droidextend;

import android.content.Context;
import android.util.Log;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Optional file logger (Logcat is always written; file logging is user-toggled).
 * All formatting and I/O run on a single background thread with a 2 MB size cap.
 */
public final class AppLog {

    private static final String TAG = "DroidExtend";
    private static final String NAME = "DroidExtend.log";
    private static final long MAX_BYTES = 2L * 1024 * 1024;
    private static final ExecutorService IO = Executors.newSingleThreadExecutor();

    // Accessed strictly on the single IO executor thread.
    private static SimpleDateFormat stamp;
    private static BufferedWriter writer;
    private static File openFile;

    private static volatile boolean enabled = false;
    private static volatile File file;

    private AppLog() {
    }

    public static void init(Context ctx) {
        try {
            File dir = ctx.getApplicationContext().getExternalFilesDir(null);
            if (dir != null) {
                file = new File(dir, NAME);
            }
        } catch (Exception ignored) { }
    }

    public static synchronized void setEnabled(boolean on) {
        if (on == enabled) {
            return;
        }
        if (on) {
            enabled = true;
            enqueue("=== logging enabled ===");
        } else {
            enqueue("=== logging disabled ===");
            enabled = false;
            IO.execute(new Runnable() {
                @Override public void run() {
                    closeWriter();
                }
            });
        }
    }

    public static boolean enabled() {
        return enabled;
    }

    public static String path() {
        File f = file;
        return f == null ? "" : f.getAbsolutePath();
    }

    public static void clear() {
        final File f = file;
        if (f == null) {
            return;
        }
        IO.execute(new Runnable() {
            @Override public void run() {
                closeWriter();
                try {
                    new FileWriter(f, false).close();
                } catch (Exception ignored) { }
            }
        });
    }

    public static void i(String msg) {
        Log.i(TAG, msg);
        if (enabled) {
            enqueue(msg);
        }
    }

    public static void w(String msg) {
        Log.w(TAG, msg);
        if (enabled) {
            enqueue(msg);
        }
    }

    public static void w(String msg, Throwable t) {
        Log.w(TAG, msg, t);
        if (enabled) {
            enqueue(msg + " : " + t);
        }
    }

    private static void enqueue(final String msg) {
        final File f = file;
        if (f == null) {
            return;
        }
        final long when = System.currentTimeMillis();
        IO.execute(new Runnable() {
            @Override public void run() {
                try {
                    if (stamp == null) {
                        stamp = new SimpleDateFormat("MM-dd HH:mm:ss.SSS", Locale.US);
                    }
                    if (writer == null || !f.equals(openFile)) {
                        closeWriter();
                        boolean append = !(f.exists() && f.length() >= MAX_BYTES);
                        writer = new BufferedWriter(new FileWriter(f, append), 4096);
                        openFile = f;
                    } else if (f.length() >= MAX_BYTES) {
                        closeWriter();
                        writer = new BufferedWriter(new FileWriter(f, false), 4096);
                        openFile = f;
                    }
                    writer.write(stamp.format(new Date(when)));
                    writer.write("  ");
                    writer.write(msg);
                    writer.write('\n');
                    writer.flush();
                } catch (Exception ignored) {
                    closeWriter();
                }
            }
        });
    }

    private static void closeWriter() {
        if (writer != null) {
            try { writer.close(); } catch (IOException ignored) { }
            writer = null;
        }
        openFile = null;
    }
}
