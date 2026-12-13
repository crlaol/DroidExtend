"""Deterministic CPU & streaming hot-path benchmark for DroidExtend.

Designed for both standalone timing and `fast-anything scan` / `verify`:
every sub-workload runs completely offline, cleans up any temporary files,
and prints a deterministic SHA-256 digest of all outputs so correctness is
strictly verified alongside wall-clock speedup.

Usage:
    python tools/bench_hotpaths.py               # run all workloads
    python tools/bench_hotpaths.py bitstream     # H.264 / HEVC / AV1 AU splitting
    python tools/bench_hotpaths.py cursor        # cursor slab analysis, fingerprint, mono, BMP
    python tools/bench_hotpaths.py touch         # 9-byte wire decode & MOVE coalescing
    python tools/bench_hotpaths.py stream        # DXS3 frame packing & loopback TCP send
"""
import glob
import hashlib
import os
import socket
import struct
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "host")
if HOST not in sys.path:
    sys.path.insert(0, HOST)

import capture  # noqa: E402
import cursor_fix  # noqa: E402
import cursor_learn  # noqa: E402
import server  # noqa: E402
import touch  # noqa: E402


# ---------------------------------------------------------------------------
# Deterministic synthetic stream builders (emulation-safe payloads)
# ---------------------------------------------------------------------------

def _payload(seed, length):
    """Deterministic non-start-code payload bytes (avoids accidental 00 00 01)."""
    # Period-17 non-zero pattern with occasional single 0x00 and 0x00 0x00 0x03.
    block = bytes([
        0x11, 0x22, 0x00, 0x33, 0x44, 0x00, 0x00, 0x03,
        0x55, 0x66, 0x77, 0x88, 0x99, 0xAA, 0xBB, 0xCC, 0xDD,
    ])
    rot = seed % len(block)
    base = block[rot:] + block[:rot]
    reps = (length // len(base)) + 1
    return (base * reps)[:length]


def _build_h264_stream(n_frames=360):
    sc4 = b"\x00\x00\x00\x01"
    sc3 = b"\x00\x00\x01"
    parts = []
    sps = sc4 + b"\x67\x64\x00\x2a\xac\xd9\x40\x78\x02\x27\xe5\xc0\x44\x00\x00\x03"
    pps = sc4 + b"\x68\xeb\xe3\xcb\x22\xc0"
    sei = sc3 + b"\x06\x05\x08droidext"
    for idx in range(n_frames):
        if idx % 60 == 0:
            # Large keyframe (~140 KB across 2 slices)
            parts.append(sps)
            parts.append(pps)
            parts.append(sei)
            parts.append(sc4 + b"\x65\x88" + _payload(idx, 90000))
            parts.append(sc3 + b"\x65\x40" + _payload(idx + 7, 50000))
        else:
            # P-frame (~22 KB across 2 slices, occasional 3-byte start code)
            parts.append((sc4 if idx % 3 else sc3) + b"\x41\x9a" + _payload(idx, 15000))
            parts.append(sc3 + b"\x41\x20" + _payload(idx + 3, 7000))
    # Trailing frame header to flush final frame cleanly
    parts.append(sc4 + b"\x41\x9a\x12\x34")
    return b"".join(parts)


def _build_hevc_stream(n_frames=240):
    sc4 = b"\x00\x00\x00\x01"
    sc3 = b"\x00\x00\x01"
    parts = []
    vps = sc4 + b"\x40\x01\x0c\x01\xff\xff\x01\x60"
    sps = sc4 + b"\x42\x01\x01\x01\x60\x00\x00\x03"
    pps = sc4 + b"\x44\x01\xc1\x73\xd1\x89"
    aud = sc4 + b"\x46\x01\x50"
    for idx in range(n_frames):
        if idx % 60 == 0:
            parts.append(aud)
            parts.append(vps)
            parts.append(sps)
            parts.append(pps)
            parts.append(sc4 + b"\x26\x01\x80" + _payload(idx, 95000))
            parts.append(sc3 + b"\x26\x01\x00" + _payload(idx + 5, 35000))
        else:
            parts.append(sc4 + b"\x02\x01\x80" + _payload(idx, 18000))
            parts.append(sc3 + b"\x02\x01\x00" + _payload(idx + 11, 6000))
    parts.append(sc4 + b"\x02\x01\x80\xaa")
    return b"".join(parts)


def _leb128(val):
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _build_av1_stream(n_frames=240):
    td = bytes([0x12, 0x00])
    seq_body = _payload(1, 24)
    seq = bytes([0x0A]) + _leb128(len(seq_body)) + seq_body
    parts = []
    for idx in range(n_frames):
        parts.append(td)
        if idx % 60 == 0:
            parts.append(seq)
            body = _payload(idx, 75000)
        else:
            body = _payload(idx, 16000)
        parts.append(bytes([0x32]) + _leb128(len(body)) + body)
    parts.append(td)
    return b"".join(parts)


def run_bitstream():
    """Simulate Capture._reader streaming 64 KiB chunks for H.264, HEVC, and AV1."""
    h = hashlib.sha256()
    total_units = 0
    total_keys = 0

    for codec, raw in (
        (capture.CODEC_H264, _build_h264_stream()),
        (capture.CODEC_HEVC, _build_hevc_stream()),
        (capture.CODEC_AV1, _build_av1_stream()),
    ):
        buf = bytearray()
        step = 65536
        for off in range(0, len(raw), step):
            buf.extend(raw[off:off + step])
            units, rem = capture.split_access_units(buf, codec)
            buf = rem if isinstance(rem, bytearray) else bytearray(rem)
            for data, is_key in units:
                total_units += 1
                if is_key:
                    total_keys += 1
                h.update(struct.pack("<IB", len(data), 1 if is_key else 0))
                h.update(data[:16])
                h.update(data[-16:])
        h.update(struct.pack("<I", len(buf)))
        h.update(buf[:32])

    # Also exercise thumbnail comparison used in ddagrab output matching.
    t_a = bytes((i * 37) & 0xFF for i in range(256))
    t_b = bytes((i * 37 + 9) & 0xFF for i in range(256))
    diff_acc = 0.0
    for _ in range(4000):
        diff_acc += capture._meandiff(t_a, t_b)
    h.update(("%.4f" % diff_acc).encode("ascii"))

    return "bitstream units=%d keys=%d sha=%s" % (total_units, total_keys, h.hexdigest()[:16])


def _make_hidpi_slab(w, h):
    """Synthetic 128x128 black slab with white I-beam glyph and soft shadow rim."""
    px = bytearray(w * h * 4)
    pad = 8
    for y in range(pad, h - pad):
        for x in range(pad, w - pad):
            i = (y * w + x) * 4
            px[i] = 10
            px[i + 1] = 10
            px[i + 2] = 10
            px[i + 3] = 255
    cx = w // 2
    for y in range(pad + 10, h - pad - 10):
        for dx in range(-3, 4):
            i = (y * w + cx + dx) * 4
            px[i] = px[i + 1] = px[i + 2] = px[i + 3] = 255
    for dx in range(-18, 19):
        for y in (pad + 10, pad + 11, h - pad - 11, h - pad - 12):
            i = (y * w + cx + dx) * 4
            px[i] = px[i + 1] = px[i + 2] = px[i + 3] = 255
    return px


def _make_hidpi_arrow(w, h):
    """Synthetic 128x128 normal alpha arrow cursor."""
    px = bytearray(w * h * 4)
    for y in range(4, h // 2):
        for x in range(4, min(4 + y, w // 2)):
            i = (y * w + x) * 4
            edge = (x == 4 or x == 4 + y - 1 or y == h // 2 - 1)
            c = 0 if edge else 255
            px[i] = px[i + 1] = px[i + 2] = c
            px[i + 3] = 255
    return px


def run_cursor():
    """Exercise cursor_fix.analyse, fingerprint, cursor_learn._mono_bgra and _bmp24."""
    samples = []
    sample_dir = os.path.join(ROOT, "tests", "cursor_samples")
    for path in sorted(glob.glob(os.path.join(sample_dir, "*.bgra"))):
        stem = os.path.basename(path)[:-5]
        w, h = (int(v) for v in stem.rsplit("-", 1)[-1].split("x"))
        with open(path, "rb") as f:
            samples.append((stem, w, h, bytearray(f.read())))

    samples.append(("hidpi-slab-128", 128, 128, _make_hidpi_slab(128, 128)))
    samples.append(("hidpi-arrow-128", 128, 128, _make_hidpi_arrow(128, 128)))

    # 64x64 monochrome AND/XOR mask (128 rows of 64 bits)
    mw, mh = 64, 64
    mono_mask = [
        [((x + y) & 1) if (12 <= x < 52 and 12 <= y < 52) else 1 for x in range(mw)]
        for y in range(mh)
    ] + [
        [((x * 3 + y) & 1) if (16 <= x < 48 and 16 <= y < 48) else 0 for x in range(mw)]
        for y in range(mh)
    ]

    h = hashlib.sha256()
    with tempfile.TemporaryDirectory(prefix="dx-bench-") as tmp:
        bmp_path = os.path.join(tmp, "out.bmp")
        for _ in range(12):
            for stem, w, hh, px in samples:
                fp = cursor_fix.fingerprint(w, hh, px)
                res = cursor_fix.analyse(w, hh, px, apply=False)
                h.update(("%s:%s:%d:%s:%s:%s" % (
                    stem, fp, res["mode"], res.get("bg", ""),
                    res.get("cleared", 0), res.get("kept", 0))).encode("ascii"))
                if "pixels" in res:
                    h.update(res["pixels"])
                work = bytearray(px)
                res2 = cursor_fix.analyse(w, hh, work, apply=True)
                h.update(work)
                h.update(str(res2["mode"]).encode("ascii"))
            # Mono conversion & BMP24 export (used by cursor_learn.probe & report)
            m_px, counts = cursor_learn._mono_bgra(mono_mask, mw, mh)
            h.update(m_px)
            h.update(("%d,%d,%d,%d" % (
                counts["clear"], counts["white"], counts["black"], counts["invert"])).encode("ascii"))
            cursor_learn._bmp24(bmp_path, 128, 128, samples[-2][3])
            with open(bmp_path, "rb") as f:
                h.update(f.read())

    return "cursor sha=%s" % h.hexdigest()[:16]


class _NullInjector:
    def __init__(self):
        self.count = 0
        self.acc = 0

    def down(self, x, y):
        self.count += 1
        self.acc = (self.acc * 31 + 1 + x * 7 + y * 13) & 0xFFFFFFFF

    def move(self, x, y):
        self.count += 1
        self.acc = (self.acc * 31 + 2 + x * 7 + y * 13) & 0xFFFFFFFF

    def up(self, x, y):
        self.count += 1
        self.acc = (self.acc * 31 + 3 + x * 7 + y * 13) & 0xFFFFFFFF

    def right_click(self, x, y):
        self.count += 1
        self.acc = (self.acc * 31 + 5 + x * 7 + y * 13) & 0xFFFFFFFF

    def scroll(self, dx, dy):
        self.count += 1
        self.acc = (self.acc * 31 + 4 + (dx & 0xFFFF) * 7 + (dy & 0xFFFF) * 13) & 0xFFFFFFFF

    def release(self, why=""):
        return False

    def held_for(self):
        return 0.0


def run_touch():
    """Exercise 9-byte touch packet unpacking and burst MOVE coalescing."""
    # Pre-build realistic 480 Hz touch bursts (raw wire bytes)
    packets = []
    for b in range(400):
        buf = bytearray()
        base_x = (b * 137) % 60000
        base_y = (b * 251) % 60000
        buf += touch.REC.pack(touch.DOWN, base_x, base_y, 0)
        for m in range(1, 40):
            buf += touch.REC.pack(touch.MOVE, base_x + m * 5, base_y + m * 3, 0)
        buf += touch.REC.pack(touch.UP, base_x + 200, base_y + 120, 0)
        dx = -80 if (b & 1) else 120
        dy = 160 if (b & 2) else -120
        z = (dx & 0xFFFF) | ((dy & 0xFFFF) << 16)
        buf += touch.REC.pack(touch.SCROLL, 0, 0, z)
        buf += touch.REC.pack(touch.RCLICK, base_x + 10, base_y + 10, 0)
        packets.append(bytes(buf))

    inj = _NullInjector()
    srv = touch.TouchServer(injector=inj)
    rec_size = touch.REC.size
    for _ in range(10):
        raw_buf = bytearray()
        for pkt in packets:
            raw_buf.extend(pkt)
            n_full = (len(raw_buf) // rec_size) * rec_size
            if n_full:
                if hasattr(srv, "_apply_raw"):
                    consumed = srv._apply_raw(raw_buf)
                    del raw_buf[:consumed]
                else:
                    with memoryview(raw_buf) as mv:
                        with mv[:n_full] as sub:
                            recs = list(touch.REC.iter_unpack(sub))
                    srv._apply_all(recs)
                    del raw_buf[:n_full]

    return "touch recv=%d merged=%d events=%d acc=%08x" % (
        srv.stats["received"], srv.stats["merged"], srv.stats["events"], inj.acc)


def run_stream():
    """Exercise DXS3 wire framing and TCP loopback throughput via StreamServer.put()."""
    frames = [
        (_payload(i, 65536 if i % 30 == 0 else 16384), i % 30 == 0, 1000000 + i * 8333)
        for i in range(600)
    ]
    total_expected = sum(len(u[0]) + 12 for u in frames)
    recv_hash = hashlib.sha256()
    recv_bytes = [0]

    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv_sock.bind(("127.0.0.1", 0))
    srv_sock.listen(1)
    port = srv_sock.getsockname()[1]

    cli = socket.create_connection(("127.0.0.1", port), timeout=5)
    cli.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    cli.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
    conn, _ = srv_sock.accept()
    srv_sock.close()
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 256 * 1024)

    def reader():
        left = total_expected
        while left > 0:
            chunk = cli.recv(min(65536, left))
            if not chunk:
                break
            recv_hash.update(chunk)
            recv_bytes[0] += len(chunk)
            left -= len(chunk)

    t = threading.Thread(target=reader, daemon=True)
    t.start()

    ss = server.StreamServer()
    ss.conn = conn
    ss._ready_conn = conn
    try:
        # Send in batches of 1..3 units like Capture.get_units()
        for i in range(0, len(frames), 2):
            ss.put(frames[i:i + 2])
        t.join(timeout=10.0)
    finally:
        try:
            conn.close()
        except OSError:
            pass
        try:
            cli.close()
        except OSError:
            pass

    return "stream sent=%d recv=%d sha=%s" % (
        ss.stats["sent"], recv_bytes[0], recv_hash.hexdigest()[:16])


WORKLOADS = {
    "bitstream": run_bitstream,
    "cursor": run_cursor,
    "touch": run_touch,
    "stream": run_stream,
}


def run_compare(runs=7):
    """Run a 7-run median A/B benchmark comparing pure Python vs Rust `_dx_accel`."""
    import statistics

    accel = capture._ACCEL
    if accel is None:
        print("Rust accelerator (_dx_accel) is not loaded; run `python native/build.py` first.")
        return

    def set_accel(val):
        capture._ACCEL = val
        cursor_fix._ACCEL = val
        cursor_learn._ACCEL = val
        touch._ACCEL = val
        server._ACCEL = val

    def median_ms(fn):
        fn()  # warmup
        ts = []
        res = None
        for _ in range(runs):
            t0 = time.perf_counter()
            res = fn()
            ts.append((time.perf_counter() - t0) * 1000.0)
        return statistics.median(ts), res

    h264_raw = _build_h264_stream(360)
    hevc_raw = _build_hevc_stream(240)
    av1_raw = _build_av1_stream(240)
    t_a = bytes((i * 37) & 0xFF for i in range(256))
    t_b = bytes((i * 37 + 9) & 0xFF for i in range(256))
    slab_128 = _make_hidpi_slab(128, 128)
    arrow_128 = _make_hidpi_arrow(128, 128)
    mw, mh = 64, 64
    width_bytes = ((mw + 31) // 32) * 4
    raw_bits = bytearray(width_bytes * mh * 2)
    for i in range(len(raw_bits)):
        raw_bits[i] = (i * 73 + 19) & 0xFF
    mono_rows = [
        [(raw_bits[y * width_bytes + (x >> 3)] >> (7 - (x & 7))) & 1 for x in range(mw)]
        for y in range(mh * 2)
    ]
    touch_pkts = []
    for b in range(400):
        buf = bytearray()
        bx, by = (b * 137) % 60000, (b * 251) % 60000
        buf += touch.REC.pack(touch.DOWN, bx, by, 0)
        for m in range(1, 40):
            buf += touch.REC.pack(touch.MOVE, bx + m * 5, by + m * 3, 0)
        buf += touch.REC.pack(touch.UP, bx + 200, by + 120, 0)
        z = ((-80 if (b & 1) else 120) & 0xFFFF) | (((160 if (b & 2) else -120) & 0xFFFF) << 16)
        buf += touch.REC.pack(touch.SCROLL, 0, 0, z)
        buf += touch.REC.pack(touch.RCLICK, bx + 10, by + 10, 0)
        touch_pkts.append(bytes(buf))
    frames = [(_payload(i, 65536 if i % 30 == 0 else 16384), i % 30 == 0, 1000000 + i * 8333) for i in range(600)]

    def b_split_stateless():
        n = 0
        for codec, raw in ((capture.CODEC_H264, h264_raw), (capture.CODEC_HEVC, hevc_raw), (capture.CODEC_AV1, av1_raw)):
            buf = bytearray()
            for off in range(0, len(raw), 65536):
                buf.extend(raw[off:off + 65536])
                u, rem = capture.split_access_units(buf, codec)
                buf = rem if isinstance(rem, bytearray) else bytearray(rem)
                n += len(u)
        return n

    def b_split_stateful():
        n = 0
        for codec, raw in ((capture.CODEC_H264, h264_raw), (capture.CODEC_HEVC, hevc_raw), (capture.CODEC_AV1, av1_raw)):
            sp = accel.BitstreamSplitter(codec)
            for off in range(0, len(raw), 65536):
                n += len(sp.feed(raw[off:off + 65536]))
        return n

    def b_meandiff():
        s = 0.0
        for _ in range(4000):
            s += capture._meandiff(t_a, t_b)
        return round(s, 4)

    def b_cursor_analyse():
        acc = 0
        for _ in range(20):
            r1 = cursor_fix.analyse(128, 128, slab_128, apply=False)
            r2 = cursor_fix.analyse(128, 128, arrow_128, apply=False)
            acc += r1["mode"] + r2["mode"] + r1.get("cleared", 0)
        return acc

    def b_cursor_fp():
        acc = 0
        for _ in range(50):
            acc += len(cursor_fix.fingerprint(128, 128, slab_128))
            acc += len(cursor_fix.fingerprint(128, 128, arrow_128))
        return acc

    def b_bmp24():
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "x.bmp")
            for _ in range(12):
                cursor_learn._bmp24(p, 128, 128, slab_128)
            return os.path.getsize(p)

    def b_mono_rows():
        acc = 0
        for _ in range(20):
            _px, c = cursor_learn._mono_bgra(mono_rows, mw, mh)
            acc += c["white"] + c["black"]
        return acc

    def b_mono_bits():
        acc = 0
        for _ in range(20):
            _px, c = accel.mono_bgra_from_bits(bytes(raw_bits), width_bytes, mw, mh)
            acc += c["white"] + c["black"]
        return acc

    def b_touch_decode():
        tot = 0
        for _ in range(10):
            for pkt in touch_pkts:
                if touch._ACCEL is not None:
                    keep, _recv, _merged, _ = touch._ACCEL.decode_touch_batch(pkt)
                else:
                    recs = list(touch.REC.iter_unpack(pkt))
                    keep = []
                    for rec in recs:
                        if rec[0] == touch.MOVE and keep and keep[-1][0] == touch.MOVE:
                            keep[-1] = rec
                        else:
                            keep.append(rec)
                tot += len(keep)
        return tot

    def b_pack_frames():
        tot = 0
        for i in range(0, len(frames), 2):
            batch = frames[i:i + 2]
            if server._ACCEL is not None:
                wire, _cnt, _pb = server._ACCEL.pack_dxs3_frames(batch, 1000)
                tot += len(wire)
            else:
                out = bytearray()
                for u in batch:
                    out += server._FRAME_STRUCT.pack(len(u[0]), u[2])
                    out += u[0]
                tot += len(out)
        return tot

    def b_stream_tcp(legacy_two_writes):
        total_expected = sum(len(u[0]) + 12 for u in frames)
        srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv_sock.bind(("127.0.0.1", 0))
        srv_sock.listen(1)
        cli = socket.create_connection(("127.0.0.1", srv_sock.getsockname()[1]), timeout=5)
        cli.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        cli.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
        conn, _ = srv_sock.accept()
        srv_sock.close()
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 256 * 1024)
        if not legacy_two_writes:
            conn.setblocking(False)
        got = [0]

        def reader():
            left = total_expected
            while left > 0:
                c = cli.recv(min(65536, left))
                if not c:
                    break
                got[0] += len(c)
                left -= len(c)

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        ss = server.StreamServer()
        ss.conn = conn
        ss._ready_conn = conn
        try:
            if legacy_two_writes:
                for i in range(0, len(frames), 2):
                    for u in frames[i:i + 2]:
                        hdr = server._FRAME_STRUCT.pack(len(u[0]), u[2])
                        ss._write_buf(conn, hdr)
                        ss._write_buf(conn, u[0])
            else:
                for i in range(0, len(frames), 2):
                    ss.put(frames[i:i + 2])
            t.join(timeout=10)
        finally:
            conn.close()
            cli.close()
        return got[0]

    cases = [
        ("split_access_units (stateless 840 frames)", b_split_stateless, b_split_stateless),
        ("Capture._reader (stateful BitstreamSplitter 840f)", b_split_stateless, b_split_stateful),
        ("capture._meandiff (4000x 16x16)", b_meandiff, b_meandiff),
        ("cursor_fix.analyse (40x 128x128)", b_cursor_analyse, b_cursor_analyse),
        ("cursor_fix.fingerprint (100x 128x128)", b_cursor_fp, b_cursor_fp),
        ("cursor_learn._bmp24 (12x 128x128)", b_bmp24, b_bmp24),
        ("cursor_learn._mono_bgra (rows 20x 64x64)", b_mono_rows, b_mono_rows),
        ("cursor_learn._learn_one (1bpp bits 20x 64x64)", b_mono_rows, b_mono_bits),
        ("touch decode + MOVE coalesce (172k records)", b_touch_decode, b_touch_decode),
        ("server.put DXS3 frame packing (600f / 10.8MB)", b_pack_frames, b_pack_frames),
        ("server.put TCP loopback (legacy 2-write vs Rust)", lambda: b_stream_tcp(True), lambda: b_stream_tcp(False)),
        ("Combined CPU workload (bitstream+cursor+touch)", lambda: run_bitstream() + run_cursor() + run_touch(), lambda: run_bitstream() + run_cursor() + run_touch()),
    ]

    print("%-52s | %10s | %10s | %8s" % ("Hot Path", "Python", "Rust", "Speedup"))
    print("-" * 90)
    try:
        for label, fn_py, fn_rs in cases:
            set_accel(None)
            py_ms, py_out = median_ms(fn_py)
            set_accel(accel)
            rs_ms, rs_out = median_ms(fn_rs)
            if py_out != rs_out:
                raise AssertionError("Output mismatch on %s: %r != %r" % (label, py_out, rs_out))
            print("%-52s | %7.2f ms | %7.2f ms | %6.2fx" % (label, py_ms, rs_ms, py_ms / max(rs_ms, 1e-6)))
    finally:
        set_accel(accel)


def main():
    if "--compare" in sys.argv:
        run_compare()
        return
    which = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else "all"
    timed = "--time" in sys.argv
    names = list(WORKLOADS) if which == "all" else [which]
    out = []
    for name in names:
        t0 = time.perf_counter()
        res = WORKLOADS[name]()
        dt_ms = (time.perf_counter() - t0) * 1000.0
        if timed:
            out.append("%s (%.1f ms)" % (res, dt_ms))
        else:
            out.append(res)
    print(" | ".join(out))


if __name__ == "__main__":
    main()
