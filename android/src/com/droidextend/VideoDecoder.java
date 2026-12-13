package com.droidextend;

import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaCodecList;
import android.media.MediaFormat;
import android.os.Build;
import android.os.SystemClock;
import android.util.Log;
import android.view.Surface;

import java.nio.ByteBuffer;
import java.util.Arrays;
import java.util.Locale;

/**
 * Low-latency H.264 / HEVC / AV1 MediaCodec decoder rendering directly onto a Surface.
 *
 * Locking discipline:
 *   - codecLock: codec lifecycle, configuration, drain thread start/stop, and input queueing.
 *   - statsLock: primitive timestamp ring buffers and rolling latency windows (never calls
 *                MediaCodec or Thread.join, so drainThread can never deadlock with reset/flush).
 */
public class VideoDecoder {

    private static final String TAG = "DroidExtend";

    public static final int CODEC_AVC = 0;
    public static final int CODEC_HEVC = 1;
    public static final int CODEC_AV1 = 2;

    /** feed() outcomes so StreamClient only backpressures on real codec congestion. */
    public static final int FEED_OK = 0;
    public static final int FEED_BUSY = 1;
    public static final int FEED_SKIPPED = 2;

    private static final long DEQ_TIMEOUT_US = 1000L;
    private static final long DEQ_OUTPUT_US = 5000L;
    private static final long QUEUE_WAIT_MS = 2L;

    // Power-of-two primitive ring buffer: zero boxing allocations on the 120 fps hot path.
    private static final int RING_CAP = 512;
    private static final int RING_MASK = RING_CAP - 1;
    private static final int LAT_WINDOW = 256;
    private static final int SPLIT_WINDOW = 128;

    public interface Sink {
        void onEvent(String msg);
        void onNeedKeyframe();
    }

    private final Object codecLock = new Object();
    private final Object statsLock = new Object();

    private volatile MediaCodec codec;
    private volatile long clockSkewUs;
    private volatile Sink sink;
    private volatile boolean draining;

    private Surface surface;
    private boolean configured;
    private int width, height, fps;
    private int codecKind = CODEC_AVC;
    private long frameIndex;
    private boolean awaitKey;
    private int queueFullRun;
    private boolean warnedNoCsd, warnedNoSurface, warnedQueueFull, warnedOversize;
    private Thread drainThread;

    // Guarded strictly by statsLock
    private final long[] stampRing = new long[RING_CAP];
    private final long[] recvRing = new long[RING_CAP];
    private final long[] handRing = new long[RING_CAP];
    private int ringHead;
    private int ringCount;

    private final long[] latWin = new long[LAT_WINDOW];
    private int latWinN;
    private final long[] iqWin = new long[SPLIT_WINDOW];
    private int iqN;
    private final long[] pipeWin = new long[SPLIT_WINDOW];
    private int pipeN;
    private final long[] sortScratch = new long[LAT_WINDOW];

    private long rendered;
    private long droppedOutput;
    private long skippedUnits;
    private long shownLatencyUs = -1;
    private long netUs = -1;
    private long decodeUs = -1;
    private long shownLatencyMaxUs;
    private boolean warnedFirstFrame;

    public void setSink(Sink s) {
        sink = s;
    }

    public void setClockSkew(long skewUs) {
        clockSkewUs = skewUs;
    }

    public void setCodec(int kind) {
        synchronized (codecLock) {
            if (codecKind == kind) {
                return;
            }
            codecKind = kind;
            resetLocked();
        }
    }

    public void setCodec(boolean isHevc) {
        setCodec(isHevc ? CODEC_HEVC : CODEC_AVC);
    }

    public void setFormat(int w, int h, int f) {
        synchronized (codecLock) {
            if (w != width || h != height) {
                width = w;
                height = h;
                resetLocked();
            }
            fps = f;
        }
    }

    public void setSurface(Surface s) {
        synchronized (codecLock) {
            if (s == null) {
                resetLocked();
                surface = null;
                return;
            }
            if (s == surface) {
                return;
            }
            surface = s;
            MediaCodec c = codec;
            if (configured && c != null) {
                if (Build.VERSION.SDK_INT >= 23) {
                    try {
                        c.setOutputSurface(s);
                        event("decoder surface replaced, still " + width + "x" + height);
                        return;
                    } catch (Throwable t) {
                        event("setOutputSurface failed, reconfiguring: " + oneLine(t));
                    }
                }
                resetLocked();
            }
        }
    }

    public void reset() {
        synchronized (codecLock) {
            resetLocked();
        }
    }

    private void resetLocked() {
        stopDrainLocked();
        MediaCodec c = codec;
        codec = null;
        if (c != null) {
            try { c.stop(); } catch (Throwable ignored) { }
            try { c.release(); } catch (Throwable ignored) { }
        }
        configured = false;
        frameIndex = 0;
        awaitKey = false;
        queueFullRun = 0;
        warnedNoCsd = false;
        warnedNoSurface = false;
        warnedQueueFull = false;
        warnedOversize = false;
        synchronized (statsLock) {
            ringHead = 0;
            ringCount = 0;
            rendered = 0;
            latWinN = 0;
            iqN = 0;
            pipeN = 0;
            shownLatencyUs = -1;
            netUs = -1;
            decodeUs = -1;
            shownLatencyMaxUs = 0;
            warnedFirstFrame = false;
        }
    }

    public void skipToNextKey(String why) {
        synchronized (codecLock) {
            if (awaitKey) {
                return;
            }
            awaitKey = true;
            MediaCodec c = codec;
            if (c != null) {
                // Stop drain thread BEFORE flush() so MediaCodec is never accessed concurrently.
                stopDrainLocked();
                try {
                    c.flush();
                } catch (Throwable t) {
                    Log.w(TAG, "flush after falling behind failed, resetting: " + oneLine(t));
                    resetLocked();
                    c = null;
                }
            }
            synchronized (statsLock) {
                ringHead = 0;
                ringCount = 0;
                latWinN = 0;
                shownLatencyUs = -1;
            }
            if (c != null && configured) {
                startDrainLocked(c);
            }
        }
        event("behind (" + why + "), asking the host for a keyframe");
        askKeyframe();
    }

    public void clearLatency() {
        synchronized (statsLock) {
            latWinN = 0;
            shownLatencyUs = -1;
            shownLatencyMaxUs = 0;
        }
    }

    public int feed(byte[] data, int offset, int length, long hostStampUs, long recvUs) {
        synchronized (codecLock) {
            if (!configured) {
                byte[] found = null;
                if (codecKind != CODEC_AV1) {
                    found = scanCsd(data, offset, length);
                    if (found == null) {
                        if (!warnedNoCsd) {
                            warnedNoCsd = true;
                            event("first access unit has no SPS/PPS yet, asking for a keyframe");
                        }
                        askKeyframe();
                        return FEED_SKIPPED;
                    }
                } else if (!isKeyUnit(data, offset, length)) {
                    if (!warnedNoCsd) {
                        warnedNoCsd = true;
                        event("first AV1 unit has no sequence header yet, asking for a keyframe");
                    }
                    askKeyframe();
                    return FEED_SKIPPED;
                }
                if (surface == null) {
                    if (!warnedNoSurface) {
                        warnedNoSurface = true;
                        event("no surface yet, dropping frames");
                    }
                    return FEED_SKIPPED;
                }
                configureLocked(found);
            }
            return queueLocked(data, offset, length, hostStampUs, recvUs);
        }
    }

    private int queueLocked(byte[] data, int offset, int length, long hostStampUs, long recvUs) {
        if (awaitKey) {
            if (!isKeyUnit(data, offset, length)) {
                synchronized (statsLock) {
                    skippedUnits++;
                }
                return FEED_OK;
            }
            awaitKey = false;
            queueFullRun = 0;
        }
        MediaCodec c = codec;
        if (c == null) {
            return FEED_SKIPPED;
        }
        try {
            int idx = -1;
            long deadline = SystemClock.elapsedRealtime() + QUEUE_WAIT_MS;
            while (idx < 0) {
                idx = c.dequeueInputBuffer(DEQ_TIMEOUT_US);
                if (idx >= 0 || SystemClock.elapsedRealtime() >= deadline) {
                    break;
                }
            }
            if (idx < 0) {
                if (!warnedQueueFull) {
                    warnedQueueFull = true;
                    event("decoder input queue full, waiting for it to drain");
                }
                if (++queueFullRun >= 3) {
                    queueFullRun = 0;
                    skipToNextKey("input queue full");
                    return FEED_OK;
                }
                return FEED_BUSY;
            }
            ByteBuffer buf = c.getInputBuffer(idx);
            if (buf == null) {
                return FEED_BUSY;
            }
            if (length > buf.capacity()) {
                c.queueInputBuffer(idx, 0, 0, 0, 0);
                if (!warnedOversize) {
                    warnedOversize = true;
                    event("unit " + length + "B exceeds codec buffer " + buf.capacity() + "B");
                }
                skipToNextKey("oversize unit");
                return FEED_OK;
            }
            buf.clear();
            buf.put(data, offset, length);
            long pts = frameIndex * 1000000L / Math.max(fps, 1);
            c.queueInputBuffer(idx, 0, length, pts, 0);
            queueFullRun = 0;
            frameIndex++;
            long handUs = SystemClock.elapsedRealtimeNanos() / 1000L - clockSkewUs;
            synchronized (statsLock) {
                if (ringCount >= 480) {
                    ringHead = 0;
                    ringCount = 0;
                }
                int slot = (ringHead + ringCount) & RING_MASK;
                stampRing[slot] = hostStampUs;
                recvRing[slot] = recvUs;
                handRing[slot] = handUs;
                ringCount++;
            }
            return FEED_OK;
        } catch (Throwable t) {
            Log.e(TAG, "queue failed", t);
            resetLocked();
            return FEED_SKIPPED;
        }
    }

    private void configureLocked(byte[] csdData) {
        String m = mime();
        for (int attempt = 0; attempt < 2; attempt++) {
            MediaCodec c = null;
            try {
                MediaFormat fmt = MediaFormat.createVideoFormat(m, width, height);
                if (csdData != null) {
                    fmt.setByteBuffer("csd-0", ByteBuffer.wrap(csdData));
                }
                fmt.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 4 * 1024 * 1024);
                if (fps > 0) {
                    try { fmt.setFloat(MediaFormat.KEY_FRAME_RATE, fps); } catch (Throwable ignored) { }
                    try { fmt.setInteger("operating-rate", fps); } catch (Throwable ignored) { }
                }
                try { fmt.setInteger(MediaFormat.KEY_PRIORITY, 0); } catch (Throwable ignored) { }
                if (attempt == 0) {
                    try { fmt.setInteger("low-latency", 1); } catch (Throwable ignored) { }
                    try { fmt.setInteger("latency", 1); } catch (Throwable ignored) { }
                }
                c = openDecoder(m);
                c.configure(fmt, surface, null, 0);
                c.start();
                codec = c;
                configured = true;
                startDrainLocked(c);
                event("decoder configured " + m + " " + width + "x" + height
                        + " lowLatency=" + (attempt == 0)
                        + " csd=" + (csdData == null ? 0 : csdData.length));
                return;
            } catch (Throwable t) {
                if (c != null) {
                    try { c.release(); } catch (Throwable ignored) { }
                }
                if (attempt == 0) {
                    Log.w(TAG, "configure with low latency failed, retrying plain: " + t);
                } else {
                    Log.e(TAG, "configure failed", t);
                    event("decoder configure FAILED for " + width + "x" + height + ": " + oneLine(t));
                    resetLocked();
                    throw new RuntimeException(t);
                }
            }
        }
    }

    private String mime() {
        if (codecKind == CODEC_HEVC) {
            return "video/hevc";
        }
        if (codecKind == CODEC_AV1) {
            return "video/av01";
        }
        return "video/avc";
    }

    private MediaCodec openDecoder(String m) {
        try {
            MediaCodecList list = new MediaCodecList(MediaCodecList.REGULAR_CODECS);
            StringBuilder hard = new StringBuilder();
            String pick = null;
            for (MediaCodecInfo info : list.getCodecInfos()) {
                if (info.isEncoder()) {
                    continue;
                }
                boolean supported = false;
                for (String t : info.getSupportedTypes()) {
                    if (t.equalsIgnoreCase(m)) {
                        supported = true;
                        break;
                    }
                }
                if (!supported || looksSoftware(info.getName())) {
                    continue;
                }
                String name = info.getName();
                if (hard.length() > 0) {
                    hard.append(", ");
                }
                hard.append(name);
                if (pick == null) {
                    pick = name;
                }
            }
            if (hard.length() > 0) {
                event("decoder candidates: " + hard);
            }
            if (pick != null) {
                MediaCodec c = MediaCodec.createByCodecName(pick);
                event("decoder uses hardware codec " + pick);
                return c;
            }
        } catch (Throwable t) {
            Log.w(TAG, "hardware decoder scan failed: " + oneLine(t));
        }
        try {
            MediaCodec c = MediaCodec.createDecoderByType(m);
            event("decoder uses default codec " + c.getName());
            return c;
        } catch (java.io.IOException e) {
            throw new RuntimeException(e);
        }
    }

    private static boolean looksSoftware(String name) {
        String n = name.toLowerCase(Locale.US);
        return n.startsWith("c2.android.") || n.startsWith("omx.google.");
    }

    private void stopDrainLocked() {
        draining = false;
        Thread t = drainThread;
        drainThread = null;
        if (t != null && t != Thread.currentThread() && t.isAlive()) {
            try {
                t.join(250);
            } catch (InterruptedException ignored) { }
        }
    }

    private void startDrainLocked(final MediaCodec target) {
        stopDrainLocked();
        draining = true;
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    android.os.Process.setThreadPriority(
                            android.os.Process.THREAD_PRIORITY_URGENT_DISPLAY);
                } catch (Throwable ignored) { }
                drainLoop(target);
            }
        }, "droidextend-drain");
        t.setDaemon(true);
        drainThread = t;
        t.start();
    }

    private void drainLoop(MediaCodec c) {
        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        MediaCodec.BufferInfo spare = new MediaCodec.BufferInfo();
        while (draining && c == codec) {
            int idx;
            try {
                idx = c.dequeueOutputBuffer(info, DEQ_OUTPUT_US);
            } catch (Throwable t) {
                if (draining) {
                    Log.w(TAG, "dequeueOutputBuffer stopped: " + oneLine(t));
                }
                break;
            }
            if (idx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                try {
                    event("decoder output format: " + c.getOutputFormat());
                } catch (Throwable ignored) { }
                continue;
            }
            if (idx < 0) {
                continue;
            }
            int newest = idx;
            while (draining) {
                int extra;
                try {
                    extra = c.dequeueOutputBuffer(spare, 0);
                } catch (Throwable t) {
                    break;
                }
                if (extra == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    continue;
                }
                if (extra < 0) {
                    break;
                }
                showOne(c, newest, false);
                newest = extra;
            }
            if (showOne(c, newest, true)) {
                event("first frame rendered to the surface");
            }
        }
    }

    /** Returns true once when the first picture lands on the surface. */
    private boolean showOne(MediaCodec c, int idx, boolean render) {
        long nowUs = SystemClock.elapsedRealtimeNanos() / 1000L - clockSkewUs;
        try {
            c.releaseOutputBuffer(idx, render);
        } catch (Throwable ignored) {
            return false;
        }
        boolean first = false;
        synchronized (statsLock) {
            long stamp = 0L, recv = 0L, hand = 0L;
            if (ringCount > 0) {
                stamp = stampRing[ringHead];
                recv = recvRing[ringHead];
                hand = handRing[ringHead];
                ringHead = (ringHead + 1) & RING_MASK;
                ringCount--;
            }
            if (render) {
                rendered++;
                if (rendered == 1 && !warnedFirstFrame) {
                    warnedFirstFrame = true;
                    first = true;
                }
                recordShownLocked(stamp, recv, hand, nowUs);
            } else {
                droppedOutput++;
            }
        }
        return first;
    }

    private void recordShownLocked(long hostStampUs, long recvUs, long handUs, long nowUs) {
        if (hostStampUs > 0) {
            long lat = nowUs - hostStampUs;
            if (lat >= -2000L && lat <= 10L * 1000 * 1000) {
                if (lat < 0) {
                    lat = 0;
                }
                shownLatencyUs = lat;
                if (lat > 0) {
                    latWin[latWinN % LAT_WINDOW] = lat;
                    latWinN++;
                }
                if (lat > shownLatencyMaxUs) {
                    shownLatencyMaxUs = lat;
                }
                if (recvUs > 0) {
                    netUs = Math.max(recvUs - hostStampUs, 0);
                    decodeUs = Math.max(nowUs - recvUs, 0);
                }
            }
        }
        if (recvUs > 0 && handUs >= recvUs && nowUs >= handUs) {
            iqWin[iqN % SPLIT_WINDOW] = handUs - recvUs;
            iqN++;
            pipeWin[pipeN % SPLIT_WINDOW] = nowUs - handUs;
            pipeN++;
        }
    }

    // -------------------------------------------------------------- stats
    public long renderedFrames() {
        synchronized (statsLock) { return rendered; }
    }

    public long skipped() {
        synchronized (statsLock) { return skippedUnits; }
    }

    public long droppedOutputFrames() {
        synchronized (statsLock) { return droppedOutput; }
    }

    public double latencyP50Ms() {
        synchronized (statsLock) { return percentileLocked(latWin, latWinN, LAT_WINDOW, 50, true); }
    }

    public double latencyP90Ms() {
        synchronized (statsLock) { return percentileLocked(latWin, latWinN, LAT_WINDOW, 90, true); }
    }

    public double inputWaitMs() {
        synchronized (statsLock) { return percentileLocked(iqWin, iqN, SPLIT_WINDOW, 50, false); }
    }

    public double codecMs() {
        synchronized (statsLock) { return percentileLocked(pipeWin, pipeN, SPLIT_WINDOW, 50, false); }
    }

    private double percentileLocked(long[] win, int count, int cap, int p, boolean fallbackShown) {
        int n = Math.min(count, cap);
        if (n <= 0) {
            if (!fallbackShown) {
                return -1;
            }
            return shownLatencyUs < 0 ? -1 : shownLatencyUs / 1000.0;
        }
        System.arraycopy(win, 0, sortScratch, 0, n);
        Arrays.sort(sortScratch, 0, n);
        int i = (int) Math.round((n - 1) * p / 100.0);
        if (i < 0) i = 0;
        if (i >= n) i = n - 1;
        return sortScratch[i] / 1000.0;
    }

    public double takeShownLatencyMaxMs() {
        synchronized (statsLock) {
            double v = shownLatencyMaxUs / 1000.0;
            shownLatencyMaxUs = 0;
            return v;
        }
    }

    public double transferMs() {
        synchronized (statsLock) { return netUs < 0 ? -1 : netUs / 1000.0; }
    }

    public double decodeMs() {
        synchronized (statsLock) { return decodeUs < 0 ? -1 : decodeUs / 1000.0; }
    }

    public void logEvent(String msg) {
        event(msg);
    }

    private void askKeyframe() {
        Sink s = sink;
        if (s != null) {
            try { s.onNeedKeyframe(); } catch (Throwable ignored) { }
        }
    }

    private void event(String msg) {
        Log.i(TAG, msg);
        Sink s = sink;
        if (s != null) {
            try { s.onEvent(msg); } catch (Throwable ignored) { }
        }
    }

    private static String oneLine(Throwable t) {
        String m = t.getClass().getSimpleName() + ": " + t.getMessage();
        m = m.replace('\n', ' ').replace('\r', ' ');
        return m.length() > 120 ? m.substring(0, 120) : m;
    }

    // -------------------------------------------------------------- bitstream
    private int nalType(byte[] d, int hdr, int end) {
        if (codecKind == CODEC_HEVC) {
            return (hdr + 1 < end) ? ((d[hdr] >> 1) & 0x3F) : -1;
        }
        return (hdr < end) ? (d[hdr] & 0x1F) : -1;
    }

    private boolean isKeyUnit(byte[] d, int off, int len) {
        int end = off + len;
        if (codecKind == CODEC_AV1) {
            return hasAv1SeqHeader(d, off, end);
        }
        int i = off;
        int hlen = codecKind == CODEC_HEVC ? 2 : 1;
        while (i < end - 3) {
            if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1) {
                int hdr = i + 3;
                int type = nalType(d, hdr, end);
                if (codecKind == CODEC_HEVC ? (type >= 16 && type <= 21) : type == 5) {
                    return true;
                }
                i = hdr + hlen;
            } else {
                i++;
            }
        }
        return false;
    }

    private static boolean hasAv1SeqHeader(byte[] d, int off, int end) {
        int i = off;
        while (i < end) {
            int b0 = d[i] & 0xFF;
            if ((b0 & 0x80) != 0) {
                i++;
                continue;
            }
            int type = (b0 >> 3) & 0x0F;
            if (type == 1) {
                return true;
            }
            int p = i + 1 + ((b0 & 0x04) != 0 ? 1 : 0);
            if ((b0 & 0x02) == 0 || p >= end) {
                return false;
            }
            int size = 0;
            int shift = 0;
            while (p < end) {
                int b = d[p++] & 0xFF;
                size |= (b & 0x7F) << shift;
                shift += 7;
                if ((b & 0x80) == 0) {
                    break;
                }
                if (shift > 28) {
                    return false;
                }
            }
            i = p + size;
        }
        return false;
    }

    private byte[] scanCsd(byte[] d, int off, int len) {
        int end = off + len;
        boolean hevc = codecKind == CODEC_HEVC;
        int hlen = hevc ? 2 : 1;
        int[] want = hevc ? new int[]{32, 33, 34} : new int[]{7, 8};
        int[] starts = new int[want.length];
        int[] ends = new int[want.length];
        Arrays.fill(starts, -1);
        Arrays.fill(ends, -1);

        int i = off;
        int nalStart = -1;
        while (i < end - 3) {
            if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1) {
                int hdr = i + 3;
                if (nalStart >= 0 && hdr > nalStart) {
                    // Strip leading 0x00 of a 4-byte start code so CSD has no trailing zero.
                    int nalEnd = (i > nalStart && d[i - 1] == 0) ? i - 1 : i;
                    int type = nalType(d, nalStart, end);
                    for (int k = 0; k < want.length; k++) {
                        if (type == want[k] && starts[k] < 0) {
                            starts[k] = nalStart;
                            ends[k] = nalEnd;
                        }
                    }
                }
                nalStart = hdr;
                i = hdr + hlen;
                continue;
            }
            i++;
        }
        if (nalStart >= 0 && nalStart < end) {
            int type = nalType(d, nalStart, end);
            for (int k = 0; k < want.length; k++) {
                if (type == want[k] && starts[k] < 0) {
                    starts[k] = nalStart;
                    ends[k] = end;
                }
            }
        }
        int first = hevc ? 1 : 0;
        for (int k = first; k < want.length; k++) {
            if (starts[k] < 0) {
                return null;
            }
        }
        int n = 0;
        for (int k = 0; k < want.length; k++) {
            if (starts[k] >= 0) {
                n += 4 + (ends[k] - starts[k]);
            }
        }
        byte[] out = new byte[n];
        int p = 0;
        for (int k = 0; k < want.length; k++) {
            if (starts[k] < 0) {
                continue;
            }
            out[p++] = 0; out[p++] = 0; out[p++] = 0; out[p++] = 1;
            int sz = ends[k] - starts[k];
            System.arraycopy(d, starts[k], out, p, sz);
            p += sz;
        }
        return out;
    }
}
