package com.droidextend;

import android.os.SystemClock;
import android.util.Log;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;

/**
 * Sends 9-byte touch/notice records back to the PC over TCP 27184.
 *
 * Socket connect() and write() always run outside the queue lock so the UI
 * thread can never stall on network I/O.
 */
public class InputClient {

    private static final String TAG = "DroidExtend";

    public static final int PORT = 27184;
    public static final int DOWN = InputQueue.DOWN;
    public static final int MOVE = InputQueue.MOVE;
    public static final int UP = InputQueue.UP;
    public static final int SCROLL = InputQueue.SCROLL;
    public static final int RCLICK = InputQueue.RCLICK;
    public static final int NOTICE = InputQueue.NOTICE;

    public static final int SCREEN_OFF = 1;
    public static final int SCREEN_ON = 2;
    public static final int APP_GONE = 3;

    private static final int MAX_COORD = 65535;
    private static final long MOVE_INTERVAL_MS = 16;

    private final String host;
    private final int port;
    private final Object lock = new Object();
    private final InputQueue queue = new InputQueue();

    private Socket socket;
    private OutputStream out;
    private volatile Socket connectingSocket;
    private volatile boolean running;
    private Thread worker;
    private long queuedGen;
    private long flushedGen;

    public InputClient(String host, int port) {
        this.host = host;
        this.port = port;
    }

    public void start() {
        if (running) {
            return;
        }
        running = true;
        worker = new Thread(new Runnable() {
            @Override
            public void run() {
                loop();
            }
        }, "droidextend-input");
        worker.setDaemon(true);
        worker.start();
    }

    public void stop() {
        running = false;
        Socket cs = connectingSocket;
        if (cs != null) {
            try { cs.close(); } catch (Throwable ignored) { }
        }
        synchronized (lock) {
            closeQuietlyLocked();
            lock.notifyAll();
        }
    }

    private void closeQuietlyLocked() {
        try { if (out != null) out.close(); } catch (Throwable ignored) { }
        try { if (socket != null) socket.close(); } catch (Throwable ignored) { }
        out = null;
        socket = null;
    }

    private void loop() {
        long backoffMs = 700;
        while (running) {
            boolean needConnect;
            synchronized (lock) {
                needConnect = (socket == null);
            }
            if (needConnect) {
                Socket s = connectOutsideLock();
                if (s == null) {
                    synchronized (lock) {
                        if (!running) {
                            return;
                        }
                        try { lock.wait(backoffMs); } catch (InterruptedException e) { return; }
                    }
                    backoffMs = Math.min(2000, backoffMs + 400);
                    continue;
                }
                backoffMs = 700;
                synchronized (lock) {
                    if (!running) {
                        try { s.close(); } catch (Throwable ignored) { }
                        return;
                    }
                    try {
                        socket = s;
                        out = s.getOutputStream();
                    } catch (IOException e) {
                        try { s.close(); } catch (Throwable ignored) { }
                        closeQuietlyLocked();
                        continue;
                    }
                    lock.notifyAll();
                }
            }

            byte[] batch;
            OutputStream sink;
            long batchGen;
            int records;
            synchronized (lock) {
                if (socket == null || out == null) {
                    continue;
                }
                long now = SystemClock.elapsedRealtime();
                int dropped = queue.takeDropped();
                if (dropped > 0) {
                    Log.w(TAG, "input queue overflowed: " + dropped + " stale event(s) dropped");
                }
                batch = queue.drain(now, MOVE_INTERVAL_MS);
                if (batch == null) {
                    if (!running) {
                        return;
                    }
                    try {
                        // Sleep indefinitely when completely idle; pace only while a MOVE is pending.
                        long wait = queue.isEmpty() ? 0 : queue.waitMs(now, MOVE_INTERVAL_MS);
                        lock.wait(wait);
                    } catch (InterruptedException e) {
                        return;
                    }
                    continue;
                }
                records = batch.length / InputQueue.SIZE;
                sink = out;
                batchGen = queuedGen;
            }

            long t0 = System.nanoTime();
            try {
                sink.write(batch);
                sink.flush();
            } catch (IOException e) {
                Log.w(TAG, "input write failed: " + e);
                synchronized (lock) {
                    closeQuietlyLocked();
                    lock.notifyAll();
                }
                continue;
            }
            synchronized (lock) {
                if (batchGen > flushedGen) {
                    flushedGen = batchGen;
                }
                lock.notifyAll();
            }
            long ms = (System.nanoTime() - t0) / 1000000L;
            if (ms >= 15) {
                Log.w(TAG, "input write slow: " + ms + " ms for " + records + " record(s)");
            }
        }
    }

    private Socket connectOutsideLock() {
        Socket s = new Socket();
        connectingSocket = s;
        try {
            s.setTcpNoDelay(true);
            s.connect(new InetSocketAddress(host, port), 1200);
            Log.i(TAG, "input channel connected to " + host + ":" + port);
            return s;
        } catch (IOException e) {
            try { s.close(); } catch (Throwable ignored) { }
            return null;
        } finally {
            if (connectingSocket == s) {
                connectingSocket = null;
            }
        }
    }

    private void send(int action, int x, int y, int z) {
        synchronized (lock) {
            queue.add(action, x, y, z);
            queuedGen++;
            lock.notifyAll();
        }
    }

    public void touch(int action, float nx, float ny) {
        send(action, clamp(nx), clamp(ny), 0);
    }

    public void scroll(float dx, float dy) {
        int ix = (int) Math.max(-32768, Math.min(32767, dx)) & 0xFFFF;
        int iy = (int) Math.max(-32768, Math.min(32767, dy)) & 0xFFFF;
        send(SCROLL, 0, 0, ix | (iy << 16));
    }

    public void notice(int code) {
        send(NOTICE, code, 0, 0);
    }

    /** Wait up to timeoutMs for all queued records to hit the wire; returns instantly if disconnected. */
    public void flush(long timeoutMs) {
        long deadline = SystemClock.elapsedRealtime() + timeoutMs;
        synchronized (lock) {
            long target = queuedGen;
            while (running && out != null && (flushedGen < target || !queue.isEmpty())) {
                long left = deadline - SystemClock.elapsedRealtime();
                if (left <= 0) {
                    return;
                }
                try {
                    lock.wait(Math.min(left, 30));
                } catch (InterruptedException e) {
                    return;
                }
            }
        }
    }

    private static int clamp(float v) {
        int i = Math.round(v * MAX_COORD);
        return i < 0 ? 0 : Math.min(i, MAX_COORD);
    }
}
