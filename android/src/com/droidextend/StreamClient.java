package com.droidextend;

import android.os.SystemClock;
import android.util.Log;

import java.io.DataInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.Locale;
import java.util.concurrent.ArrayBlockingQueue;

/** Connects to the PC through `adb reverse`, reads DXS3 handshake, and pumps access units. */
public class StreamClient extends Thread {

    private static final String TAG = "DroidExtend";
    private static final int MAX_UNIT = 8 * 1024 * 1024;
    private static final long DRIFT_MIN_US = 50;
    private static final long DRIFT_CAP_US = 1500;
    private static final long STALE_SKIP_US = 120000;
    private static final long FEED_RETRY_MS = 100;
    private static final long IDLE_RELEASE_MS = 60000;
    private static final String STOP_SENTINEL = "";

    public interface Listener {
        void onStatus(String text, boolean streaming);
        void onVideoSize(int width, int height, int fps);
        void onStats(Stats stats);
        void onNote(String note);
        void onDisconnected();
    }

    private final String host;
    private final int port;
    private final int panelMaxHz;
    private final VideoDecoder decoder;
    private final Listener listener;

    private volatile boolean portrait;
    private volatile boolean running = true;
    private volatile Socket socket;
    private volatile OutputStream control;
    private volatile boolean everConnected;

    private final ArrayBlockingQueue<String> upQueue = new ArrayBlockingQueue<String>(64);
    private final Object keyLock = new Object();
    private long lastKeyAskMs;
    private long clockSkewUs;
    private Thread upThread;

    private String lastStatusText;
    private boolean lastStatusStreaming;

    public StreamClient(String host, int port, VideoDecoder decoder, Listener listener, int panelMaxHz) {
        this.host = host;
        this.port = port;
        this.decoder = decoder;
        this.listener = listener;
        this.panelMaxHz = panelMaxHz;
        setName("droid-extend-stream");
    }

    /** Update orientation and send DXP1 immediately on the async uplink if connected. */
    public void setPortrait(boolean upright) {
        boolean changed = (portrait != upright);
        portrait = upright;
        if (changed && control != null) {
            up("DXP1 " + (upright ? 1 : 0));
        }
    }

    public void note(String text) {
        up("DXL1 " + text);
    }

    public void requestKeyframe() {
        long now = SystemClock.elapsedRealtime();
        synchronized (keyLock) {
            if (now - lastKeyAskMs < 250) {
                return;
            }
            lastKeyAskMs = now;
        }
        up("DXK1");
    }

    private void up(String line) {
        if (!running || control == null || line == null || line.length() == 0) {
            return;
        }
        if (!upQueue.offer(line)) {
            upQueue.poll();
            upQueue.offer(line);
        }
    }

    public void shutdown() {
        running = false;
        upQueue.clear();
        upQueue.offer(STOP_SENTINEL);
        Socket s = socket;
        if (s != null) {
            try { s.close(); } catch (IOException ignored) { }
        }
        interrupt();
        Thread ut = upThread;
        if (ut != null) {
            ut.interrupt();
        }
    }

    private void startUplinkThread() {
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                while (running) {
                    String line;
                    try {
                        line = upQueue.take();
                    } catch (InterruptedException e) {
                        if (!running) {
                            break;
                        }
                        continue;
                    }
                    if (!running || line.length() == 0) {
                        continue;
                    }
                    OutputStream os = control;
                    if (os == null) {
                        continue;
                    }
                    try {
                        os.write((line + "\n").getBytes("UTF-8"));
                        os.flush();
                    } catch (Throwable ignored) { }
                }
            }
        }, "droid-extend-uplink");
        t.setDaemon(true);
        upThread = t;
        t.start();
    }

    private void status(String s, boolean streaming) {
        if (listener == null) {
            return;
        }
        if (streaming == lastStatusStreaming && s != null && s.equals(lastStatusText)) {
            return;
        }
        lastStatusText = s;
        lastStatusStreaming = streaming;
        listener.onStatus(s, streaming);
    }

    @Override
    public void run() {
        try {
            android.os.Process.setThreadPriority(
                    android.os.Process.THREAD_PRIORITY_URGENT_DISPLAY);
        } catch (Throwable ignored) { }

        startUplinkThread();
        byte[] unit = new byte[512 * 1024];
        byte[] hdr = new byte[12];
        long deadSince = 0;
        boolean toldIdle = false;
        int fails = 0;
        long backoffMs = 700;

        while (running) {
            try {
                connectAndStream(unit, hdr);
                deadSince = 0;
                toldIdle = false;
                fails = 0;
                backoffMs = 700;
            } catch (Throwable t) {
                if (running) {
                    if (everConnected) {
                        status(Lang.t("和电脑端的连接断了，插回数据线会自动恢复",
                                "Link to the PC is down -- replug the cable and it comes back"), false);
                        long now = SystemClock.elapsedRealtime();
                        if (deadSince == 0) {
                            deadSince = now;
                        } else if (!toldIdle && now - deadSince >= IDLE_RELEASE_MS) {
                            toldIdle = true;
                            if (listener != null) {
                                listener.onDisconnected();
                            }
                        }
                    } else {
                        status(Lang.t("等待电脑端…", "Waiting for the PC…"), false);
                    }
                    if (fails == 0 || fails % 30 == 0) {
                        Log.w(TAG, "stream ended: " + t + (fails > 0 ? " (retry " + fails + ")" : ""));
                    }
                    fails++;
                    backoffMs = fails < 4 ? 700 : (fails < 12 ? 1200 : 2000);
                }
            } finally {
                decoder.reset();
                closeQuietly();
            }
            if (!running) {
                break;
            }
            try { Thread.sleep(backoffMs); } catch (InterruptedException ignored) { }
        }
        status(Lang.t("已停止", "Stopped"), false);
    }

    private void closeQuietly() {
        control = null;
        upQueue.clear();
        Socket s = socket;
        socket = null;
        if (s != null) {
            try { s.close(); } catch (IOException ignored) { }
        }
    }

    private void connectAndStream(byte[] unit, byte[] hdr) throws IOException {
        if (!everConnected) {
            status(Lang.t("连接 ", "Connecting to ") + host + ":" + port + " …", false);
        }
        Socket s = new Socket();
        try {
            s.setTcpNoDelay(true);
            s.setReceiveBufferSize(1024 * 1024);
            s.connect(new InetSocketAddress(host, port), 3000);
        } catch (IOException e) {
            try { s.close(); } catch (IOException ignored) { }
            throw e;
        }
        socket = s;
        OutputStream out = s.getOutputStream();
        control = out;

        String helloLine = panelMaxHz > 0 ? ("DXH1 " + panelMaxHz) : null;
        String facingLine = "DXP1 " + (portrait ? 1 : 0);
        if (helloLine != null) {
            up(helloLine);
        }
        up(facingLine);

        DataInputStream in = new DataInputStream(s.getInputStream());
        byte[] magic = new byte[4];
        in.readFully(magic);
        if (magic[0] != 'D' || magic[1] != 'X' || magic[2] != 'S'
                || (magic[3] != '2' && magic[3] != '3')) {
            throw new IOException("bad handshake " + new String(magic));
        }
        byte[] hs = new byte[20];
        in.readFully(hs);
        int w = leInt(hs, 0);
        int h = leInt(hs, 4);
        int fps = leInt(hs, 8);
        long hostNowUs = leLong(hs, 12);

        String note = "";
        if (magic[3] == '3') {
            int n = in.read();
            if (n < 0) {
                throw new IOException("eof reading note length");
            }
            if (n > 0) {
                byte[] nb = new byte[n];
                in.readFully(nb);
                note = new String(nb, "UTF-8");
            }
        }

        clockSkewUs = SystemClock.elapsedRealtimeNanos() / 1000L - hostNowUs;
        if (helloLine != null) {
            up(helloLine);
        }
        up(facingLine);

        decoder.setClockSkew(clockSkewUs);
        int kind = VideoDecoder.CODEC_AVC;
        if (note.contains("AV1")) {
            kind = VideoDecoder.CODEC_AV1;
        } else if (note.contains("HEVC") || note.contains("x265")) {
            kind = VideoDecoder.CODEC_HEVC;
        }
        decoder.setCodec(kind);
        decoder.setFormat(w, h, fps);
        if (listener != null) {
            listener.onVideoSize(w, h, fps);
            listener.onNote(note);
        }
        everConnected = true;
        status(w + "x" + h + " @" + fps + "fps  " + Lang.t("已连接", "connected"), true);
        Log.i(TAG, "handshake " + w + "x" + h + "@" + fps + " skew=" + clockSkewUs + "us note=" + note);

        long dropPrev = decoder.droppedOutputFrames();
        long shownPrev = decoder.renderedFrames();
        long frames = 0;
        long bytes = 0;
        long lastReport = SystemClock.elapsedRealtime();
        int reportCount = 0;
        long latSum = 0;
        int latCount = 0;
        long latMin = Long.MAX_VALUE;
        long latMinAll = Long.MAX_VALUE;
        boolean clockFixed = false;
        long latFloorUs = Long.MIN_VALUE;

        while (running) {
            // Single readFully for the 12-byte frame header (length + timestamp).
            in.readFully(hdr, 0, 12);
            int len = leInt(hdr, 0);
            if (len <= 0 || len > MAX_UNIT) {
                throw new IOException("bad frame length " + len);
            }
            long stampUs = leLong(hdr, 4);
            if (len > unit.length) {
                unit = new byte[len];
            }
            in.readFully(unit, 0, len);
            bytes += len + 12;

            long recvUs = SystemClock.elapsedRealtimeNanos() / 1000L - clockSkewUs;
            long latUs = recvUs - stampUs;
            if (latUs > STALE_SKIP_US) {
                decoder.skipToNextKey("behind by " + (latUs / 1000) + " ms");
            }

            long retryUntil = SystemClock.elapsedRealtime() + FEED_RETRY_MS;
            while (running) {
                int res = decoder.feed(unit, 0, len, stampUs, recvUs);
                if (res != VideoDecoder.FEED_BUSY) {
                    break;
                }
                if (SystemClock.elapsedRealtime() >= retryUntil) {
                    decoder.skipToNextKey("decoder busy");
                    break;
                }
                SystemClock.sleep(1);
            }

            frames++;
            if (latUs > -1000000L && latUs < 5000000L) {
                latSum += latUs > 0 ? latUs : 0;
                latCount++;
                if (latUs > 0 && latUs < latMin) {
                    latMin = latUs;
                }
                if (latUs < latMinAll) {
                    latMinAll = latUs;
                }
            }

            long now = SystemClock.elapsedRealtime();
            boolean earlyFix = !clockFixed && frames % 10 == 0 && frames <= 120
                    && latMinAll != Long.MAX_VALUE && latMinAll < -3000L;
            boolean windowDue = (now - lastReport >= 2000);

            if (earlyFix || (windowDue && latMinAll != Long.MAX_VALUE && latMinAll < -3000L)) {
                long fix = Math.max(latMinAll, -2000000L);
                clockSkewUs += fix;
                decoder.setClockSkew(clockSkewUs);
                decoder.clearLatency();
                clockFixed = true;
                Log.i(TAG, "clock fix" + (earlyFix ? " (early)" : "") + ": offset " + (fix / 1000.0) + " ms");
                latMinAll = Long.MAX_VALUE;
                latFloorUs = Long.MIN_VALUE;
                latMin = Long.MAX_VALUE;
                latSum = 0;
                latCount = 0;
                frames = 0;
                bytes = 0;
                shownPrev = decoder.renderedFrames();
                dropPrev = decoder.droppedOutputFrames();
                lastReport = now;
                continue;
            }

            if (windowDue) {
                long secs = Math.max(now - lastReport, 1);
                if (latMin != Long.MAX_VALUE) {
                    if (latFloorUs == Long.MIN_VALUE) {
                        latFloorUs = latMin;
                    } else {
                        long excess = latMin - latFloorUs;
                        if (Math.abs(excess) > DRIFT_CAP_US) {
                            latFloorUs = latMin;
                        } else if (Math.abs(excess) > DRIFT_MIN_US) {
                            clockSkewUs += excess;
                            decoder.setClockSkew(clockSkewUs);
                            Log.i(TAG, "clock resync: " + (excess / 1000.0) + " ms");
                        }
                    }
                }
                Stats st = new Stats();
                st.width = w;
                st.height = h;
                st.fps = fps;
                st.streaming = true;
                st.streamFps = frames * 1000.0 / secs;
                long shownNow = decoder.renderedFrames();
                st.shownFps = (shownNow - shownPrev) * 1000.0 / secs;
                shownPrev = shownNow;
                st.mbps = bytes * 8.0 / 1000.0 / secs;
                double shownMs = decoder.latencyP50Ms();
                st.latencyMs = shownMs >= 0 ? shownMs
                        : (latCount > 0 ? latSum / (double) latCount / 1000.0 : -1);
                st.latencyMaxMs = decoder.takeShownLatencyMaxMs();
                st.frames = frames;
                st.bytes = bytes;
                long dropNow = decoder.droppedOutputFrames();
                boolean dropping = dropNow > dropPrev;
                dropPrev = dropNow;
                st.catchingUp = dropping;

                reportCount++;
                if (reportCount % 5 == 0 || dropping) {
                    Log.i(TAG, "perf fps=" + Math.round(st.streamFps)
                            + " mbps=" + String.format(Locale.US, "%.2f", st.mbps)
                            + " p50=" + Math.round(st.latencyMs)
                            + " p90=" + Math.round(decoder.latencyP90Ms())
                            + " max=" + Math.round(st.latencyMaxMs)
                            + " drop=" + dropNow
                            + " skip=" + decoder.skipped()
                            + " net=" + Math.round(decoder.transferMs())
                            + " dec=" + Math.round(decoder.decodeMs())
                            + " iq=" + Math.round(decoder.inputWaitMs())
                            + " codec=" + Math.round(decoder.codecMs()));
                }
                if (listener != null) {
                    listener.onStats(st);
                }
                up("DXU1 " + Math.round(st.streamFps)
                        + " " + Math.round(st.shownFps)
                        + " " + Math.round(st.mbps * 1000)
                        + " " + Math.round(Math.max(st.latencyMs, 0)));
                status(w + "x" + h + "  " + Math.round(st.streamFps) + " fps", true);
                frames = 0;
                bytes = 0;
                latSum = 0;
                latCount = 0;
                latMin = Long.MAX_VALUE;
                lastReport = now;
            }
        }
    }

    private static int leInt(byte[] b, int o) {
        return (b[o] & 0xFF)
                | ((b[o + 1] & 0xFF) << 8)
                | ((b[o + 2] & 0xFF) << 16)
                | ((b[o + 3] & 0xFF) << 24);
    }

    private static long leLong(byte[] b, int o) {
        long lo = leInt(b, o) & 0xFFFFFFFFL;
        long hi = leInt(b, o + 4) & 0xFFFFFFFFL;
        return lo | (hi << 32);
    }
}
