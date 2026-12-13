package com.droidextend;

/**
 * Allocation-free ring-buffer queue between touch input and the adb tunnel.
 *
 * Pure Java (no Android imports) so android/test/InputQueueTest.java runs on a plain JVM.
 */
public final class InputQueue {

    public static final int DOWN = 1;
    public static final int MOVE = 2;
    public static final int UP = 3;
    public static final int SCROLL = 4;
    public static final int RCLICK = 5;
    public static final int NOTICE = 6;

    public static final int SIZE = 9;
    public static final int MAX_EVENTS = 256;

    private final byte[] ring = new byte[MAX_EVENTS * SIZE];
    private int head;
    private int count;

    private boolean hasMove;
    private int moveX, moveY, moveZ;
    private long moveSeq;

    private long seqIn;
    private long seqOut;
    private long lastMoveAt;
    private int lastX;
    private int lastY;
    private boolean pressed;
    private boolean releaseWanted;

    private int dropped;
    private int mergedMoves;

    public void add(int action, int x, int y, int z) {
        // Only positional touch events carry pointer coordinates (SCROLL/NOTICE do not).
        if (action == DOWN || action == MOVE || action == UP || action == RCLICK) {
            lastX = x;
            lastY = y;
        }
        if (action == MOVE) {
            if (hasMove) {
                mergedMoves++;
            }
            hasMove = true;
            moveX = x;
            moveY = y;
            moveZ = z;
            moveSeq = seqIn;
            return;
        }
        if (count >= MAX_EVENTS) {
            // Advance seqOut by dropped count so subsequent moveSeq ordering stays valid.
            dropped += count;
            seqOut += count;
            head = 0;
            count = 0;
            releaseWanted = true;
            pressed = false;
        }
        int slot = ((head + count) % MAX_EVENTS) * SIZE;
        packInto(ring, slot, action, x, y, z);
        count++;
        seqIn++;
        if (action == DOWN) {
            pressed = true;
        } else if (action == UP) {
            pressed = false;
        }
    }

    public boolean isEmpty() {
        return count == 0 && !hasMove && !releaseWanted;
    }

    public int size() {
        return count + (hasMove ? 1 : 0) + (releaseWanted ? 1 : 0);
    }

    public boolean releasePending() {
        return releaseWanted;
    }

    public boolean pressed() {
        return pressed;
    }

    public long waitMs(long now, long moveIntervalMs) {
        if (releaseWanted || count > 0) {
            return 0;
        }
        if (!hasMove) {
            return 400;
        }
        long left = moveIntervalMs - (now - lastMoveAt);
        return left < 1 ? 1 : left;
    }

    public byte[] drain(long now, long moveIntervalMs) {
        boolean moveDue = hasMove && now - lastMoveAt >= moveIntervalMs;
        if (count == 0 && !moveDue && !releaseWanted) {
            return null;
        }
        boolean includeMove = hasMove && (moveDue || count > 0 || releaseWanted);
        int totalRecs = count + (releaseWanted ? 1 : 0) + (includeMove ? 1 : 0);
        byte[] out = new byte[totalRecs * SIZE];
        int pos = 0;

        if (releaseWanted) {
            packInto(out, pos, UP, lastX, lastY, 0);
            pos += SIZE;
            releaseWanted = false;
            pressed = false;
        }
        while (count > 0) {
            if (hasMove && moveSeq <= seqOut) {
                packInto(out, pos, MOVE, moveX, moveY, moveZ);
                pos += SIZE;
                hasMove = false;
                lastMoveAt = now;
            }
            System.arraycopy(ring, head * SIZE, out, pos, SIZE);
            pos += SIZE;
            head = (head + 1) % MAX_EVENTS;
            count--;
            seqOut++;
        }
        if (hasMove && (moveDue || pos > 0)) {
            packInto(out, pos, MOVE, moveX, moveY, moveZ);
            pos += SIZE;
            hasMove = false;
            lastMoveAt = now;
        }
        if (pos == 0) {
            return null;
        }
        if (pos == out.length) {
            return out;
        }
        byte[] trimmed = new byte[pos];
        System.arraycopy(out, 0, trimmed, 0, pos);
        return trimmed;
    }

    public int takeDropped() {
        int n = dropped;
        dropped = 0;
        return n;
    }

    public int takeMergedMoves() {
        int n = mergedMoves;
        mergedMoves = 0;
        return n;
    }

    public void clear() {
        head = 0;
        count = 0;
        hasMove = false;
        releaseWanted = false;
        pressed = false;
        seqOut = seqIn;
    }

    static byte[] pack(int action, int x, int y, int z) {
        byte[] rec = new byte[SIZE];
        packInto(rec, 0, action, x, y, z);
        return rec;
    }

    private static void packInto(byte[] dst, int o, int action, int x, int y, int z) {
        dst[o]     = (byte) (action & 0xFF);
        dst[o + 1] = (byte) (x & 0xFF);
        dst[o + 2] = (byte) ((x >> 8) & 0xFF);
        dst[o + 3] = (byte) (y & 0xFF);
        dst[o + 4] = (byte) ((y >> 8) & 0xFF);
        dst[o + 5] = (byte) (z & 0xFF);
        dst[o + 6] = (byte) ((z >> 8) & 0xFF);
        dst[o + 7] = (byte) ((z >> 16) & 0xFF);
        dst[o + 8] = (byte) ((z >> 24) & 0xFF);
    }
}
