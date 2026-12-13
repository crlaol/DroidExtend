"""Parity and regression tests for the Rust native accelerator (`_dx_accel`).

Every test verifies bit-for-bit equivalence between the Rust PyO3 extension
and the pure-Python fallback implementations in `host/`.
"""
import glob
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "host")
if HOST not in sys.path:
    sys.path.insert(0, HOST)

import _dx_accel  # noqa: E402
import capture  # noqa: E402
import cursor_fix  # noqa: E402
import cursor_learn  # noqa: E402
import server  # noqa: E402
import touch  # noqa: E402


def _call_py(mod, fn, *args, **kwargs):
    """Run a host module function with `_ACCEL` temporarily disabled."""
    old = mod._ACCEL
    mod._ACCEL = None
    try:
        return fn(*args, **kwargs)
    finally:
        mod._ACCEL = old


class BitstreamParityTests(unittest.TestCase):
    def _sample_h264(self):
        sc4 = b"\x00\x00\x00\x01"
        sc3 = b"\x00\x00\x01"
        return (
            b"\xAA\xBB"  # leading junk before first start code
            + sc4 + b"\x67\x64\x00\x2a"
            + sc4 + b"\x68\xeb\xe3\xcb"
            + sc3 + b"\x06\x05\x04abcd"
            + sc4 + b"\x65\x88\x11\x22\x00\x00\x03\x33"
            + sc3 + b"\x65\x40\x44\x55"
            + sc4 + b"\x41\x9a\x66\x77\x00"
            + sc3 + b"\x41\x20\x88\x99"
            + sc4 + b"\x41\x9a\xaa"
        )

    def _sample_hevc(self):
        sc4 = b"\x00\x00\x00\x01"
        sc3 = b"\x00\x00\x01"
        return (
            sc4 + b"\x40\x01\xaa"
            + sc4 + b"\x42\x01\xbb"
            + sc4 + b"\x44\x01\xcc"
            + sc4 + b"\x26\x01\x80\xdd\xee"
            + sc3 + b"\x26\x01\x00\xff"
            + sc4 + b"\x02\x01\x80\x11\x22"
            + sc3 + b"\x02\x01\x00\x33"
            + sc4 + b"\x02\x01\x80\x44"
        )

    def _sample_av1(self):
        td = bytes([0x12, 0x00])
        seq = bytes([0x0A, 0x03, 0xAA, 0xBB, 0xCC])
        frm1 = bytes([0x32, 0x80, 0x01]) + bytes(range(128))  # 2-byte LEB128 = 128
        frm2 = bytes([0x32, 0x04, 0x11, 0x22, 0x33, 0x44])
        partial = bytes([0x32, 0x08, 0x99, 0x88])
        return td + seq + frm1 + td + frm2 + td + partial

    def test_stateless_parity_h264_hevc_av1(self):
        for codec, raw in (
            (capture.CODEC_H264, self._sample_h264()),
            (capture.CODEC_HEVC, self._sample_hevc()),
            (capture.CODEC_AV1, self._sample_av1()),
        ):
            for wrapper in (bytes, bytearray):
                data = wrapper(raw)
                rs_u, rs_rem = _dx_accel.split_access_units(data, codec)
                py_u, py_rem = _call_py(capture, capture.split_access_units, data, codec)
                self.assertEqual(rs_u, py_u, f"units mismatch for {codec}")
                self.assertEqual(rs_rem, py_rem, f"rem mismatch for {codec}")
                self.assertIs(type(rs_rem), type(py_rem))

    def test_stateful_splitter_adversarial_chunk_sizes(self):
        for codec, raw in (
            (capture.CODEC_H264, self._sample_h264()),
            (capture.CODEC_HEVC, self._sample_hevc()),
            (capture.CODEC_AV1, self._sample_av1()),
        ):
            expected_units, expected_rem = _call_py(capture, capture.split_access_units, raw, codec)
            for step in (1, 2, 3, 4, 5, 7, 13, 31, 64, 4096):
                sp = _dx_accel.BitstreamSplitter(codec)
                got = []
                for off in range(0, len(raw), step):
                    got.extend(sp.feed(raw[off:off + step]))
                self.assertEqual(got, expected_units, f"{codec} step={step}")
                self.assertEqual(sp.buffered_len(), len(expected_rem), f"{codec} rem len step={step}")

    def test_meandiff_parity(self):
        a = bytes((i * 53) & 0xFF for i in range(256))
        b = bytes((i * 53 + 17) & 0xFF for i in range(256))
        self.assertAlmostEqual(
            _dx_accel.meandiff(a, b),
            _call_py(capture, capture._meandiff, a, b),
            places=12,
        )


class CursorParityTests(unittest.TestCase):
    def test_samples_and_tie_breaking_parity(self):
        sample_dir = os.path.join(ROOT, "tests", "cursor_samples")
        cases = []
        for path in sorted(glob.glob(os.path.join(sample_dir, "*.bgra"))):
            stem = os.path.basename(path)[:-5]
            w, h = (int(v) for v in stem.rsplit("-", 1)[-1].split("x"))
            with open(path, "rb") as f:
                cases.append((stem, w, h, bytearray(f.read())))
        # Edge case: too small
        cases.append(("tiny", 2, 2, bytearray(16)))
        # Edge case: tie in dominant colour buckets (first-seen must win)
        w, h = 10, 10
        tie = bytearray(w * h * 4)
        for i in range(50):
            tie[i * 4:i * 4 + 4] = bytes((16, 16, 16, 255))
        for i in range(50, 100):
            tie[i * 4:i * 4 + 4] = bytes((200, 200, 200, 255))
        cases.append(("tie", w, h, tie))

        for name, w, h, px in cases:
            self.assertEqual(
                _dx_accel.cursor_fingerprint(w, h, px),
                _call_py(cursor_fix, cursor_fix.fingerprint, w, h, px),
                f"fingerprint mismatch on {name}",
            )
            rs_copy = _dx_accel.cursor_analyse(w, h, px, False)
            py_copy = _call_py(cursor_fix, cursor_fix.analyse, w, h, px, False)
            self.assertEqual(rs_copy, py_copy, f"analyse(apply=False) mismatch on {name}")

            buf_rs = bytearray(px)
            buf_py = bytearray(px)
            rs_in = _dx_accel.cursor_analyse(w, h, buf_rs, True)
            py_in = _call_py(cursor_fix, cursor_fix.analyse, w, h, buf_py, True)
            self.assertEqual(rs_in, py_in, f"analyse(apply=True) mismatch on {name}")
            self.assertEqual(buf_rs, buf_py, f"in-place pixels mismatch on {name}")

    def test_mono_and_bmp24_parity(self):
        w, h = 17, 13
        width_bytes = ((w + 31) // 32) * 4
        raw_bits = bytearray(width_bytes * h * 2)
        for i in range(len(raw_bits)):
            raw_bits[i] = (i * 73 + 19) & 0xFF
        rows = []
        for y in range(h * 2):
            line = raw_bits[y * width_bytes:(y + 1) * width_bytes]
            rows.append([(line[x >> 3] >> (7 - (x & 7))) & 1 for x in range(w)])

        py_px, py_cnt = _call_py(cursor_learn, cursor_learn._mono_bgra, rows, w, h)
        rs_px1, rs_cnt1 = _dx_accel.mono_bgra_from_rows(rows, w, h)
        rs_px2, rs_cnt2 = _dx_accel.mono_bgra_from_bits(bytes(raw_bits), width_bytes, w, h)
        self.assertEqual((rs_px1, rs_cnt1), (py_px, py_cnt))
        self.assertEqual((rs_px2, rs_cnt2), (py_px, py_cnt))

        # BMP24 byte-for-byte parity
        bgra = bytearray((i * 29) & 0xFF for i in range(w * h * 4))
        with tempfile.TemporaryDirectory() as tmp:
            p_py = os.path.join(tmp, "py.bmp")
            p_rs = os.path.join(tmp, "rs.bmp")
            _call_py(cursor_learn, cursor_learn._bmp24, p_py, w, h, bgra)
            cursor_learn._bmp24(p_rs, w, h, bgra)
            with open(p_py, "rb") as f1, open(p_rs, "rb") as f2:
                self.assertEqual(f1.read(), f2.read())


class TouchAndServerParityTests(unittest.TestCase):
    def test_decode_touch_batch_parity(self):
        buf = bytearray()
        buf += touch.REC.pack(touch.DOWN, 100, 200, 0)
        buf += touch.REC.pack(touch.MOVE, 110, 210, 0)
        buf += touch.REC.pack(touch.MOVE, 120, 220, 0)
        buf += touch.REC.pack(touch.MOVE, 130, 230, 0)
        buf += touch.REC.pack(touch.UP, 130, 230, 0)
        z = (-50 & 0xFFFF) | ((120 & 0xFFFF) << 16)
        buf += touch.REC.pack(touch.SCROLL, 0, 0, z)
        buf += b"\x01\x02\x03"  # trailing partial record (< 9 bytes)

        keep, recv, merged, consumed = _dx_accel.decode_touch_batch(buf)
        self.assertEqual(consumed, 6 * 9)
        self.assertEqual(recv, 6)
        self.assertEqual(merged, 2)
        self.assertEqual(keep, [
            (touch.DOWN, 100, 200, 0),
            (touch.MOVE, 130, 230, 0),
            (touch.UP, 130, 230, 0),
            (touch.SCROLL, 0, 0, z),
        ])

    def test_pack_dxs3_frames_and_server_put_roundtrip(self):
        units = [
            (b"hello-idr", True, 123456),
            (b"p-frame-data", False, 131789),
        ]
        wire, count, payload_bytes = _dx_accel.pack_dxs3_frames(units, 999)
        self.assertEqual(count, 2)
        self.assertEqual(payload_bytes, len(b"hello-idr") + len(b"p-frame-data"))
        expected = (
            struct.pack("<IQ", len(b"hello-idr"), 123456) + b"hello-idr"
            + struct.pack("<IQ", len(b"p-frame-data"), 131789) + b"p-frame-data"
        )
        self.assertEqual(wire, expected)

        # Round-trip over non-blocking TCP loopback through StreamServer.put
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        cli = socket.create_connection(listener.getsockname(), timeout=3)
        conn, _ = listener.accept()
        listener.close()
        conn.setblocking(False)
        received = bytearray()

        def reader():
            while len(received) < len(expected):
                chunk = cli.recv(4096)
                if not chunk:
                    break
                received.extend(chunk)

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        ss = server.StreamServer()
        ss.conn = conn
        ss._ready_conn = conn
        try:
            ss.put(units)
            t.join(timeout=3)
        finally:
            conn.close()
            cli.close()
        self.assertEqual(bytes(received), expected)
        self.assertEqual(ss.stats["sent"], 2)
        self.assertEqual(ss.stats["bytes"], payload_bytes)


if __name__ == "__main__":
    unittest.main()
