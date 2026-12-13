"""Wire protocol server between Windows host and Android client (DXS3 over adb reverse).

Handshake (PC -> phone):
    magic   b"DXS3"   4
    width   uint32 LE 4
    height  uint32 LE 4
    fps     uint32 LE 4
    ts_us   uint64 LE 8   (monotonic microseconds)
    notelen uint8     1
    note    UTF-8     notelen bytes

Frame (PC -> phone):
    size    uint32 LE 4
    ts_us   uint64 LE 8
    payload Annex-B AU (size bytes)
"""
import select
import socket
import struct
import threading
import time

from _accel import ACCEL as _ACCEL
from clock import now_us

MAGIC = b"DXS3"
HOST_PORT = 27183

HELLO_MAGIC = b"DXH1"
HELLO_TIMEOUT = 1.6
HELLO_LATE = 3.0
HELLO_MAX = 32

UP_MAGIC = b"DXU1"
EVENT_MAGIC = b"DXL1"
KEYFRAME_MAGIC = b"DXK1"
PORTRAIT_MAGIC = b"DXP1"
UPLINK_LINE_MAX = 400
UPLINK_POLL = 0.5

_HDR_STRUCT = struct.Struct("<4sIIIQB")
_FRAME_STRUCT = struct.Struct("<IQ")


def _now_us():
    return now_us()


def _trim_utf8(text, limit=255):
    raw = (text or "").encode("utf-8")
    if len(raw) <= limit:
        return raw
    # Back up over UTF-8 continuation bytes (10xxxxxx) so we never cut mid-char.
    end = limit
    while end > 0 and (raw[end] & 0xC0) == 0x80:
        end -= 1
    return raw[:end]


def header(width, height, fps, note=""):
    raw = _trim_utf8(note, 255)
    return _HDR_STRUCT.pack(MAGIC, int(width), int(height), int(fps),
                            now_us(), len(raw)) + raw


class StreamServer:
    """Single-client TCP video stream server with serialized handshake + uplink reader."""

    def __init__(self, port=HOST_PORT, log=None, on_client=None,
                 on_keyframe_request=None):
        self.port = port
        self.log = log or (lambda m: None)
        self.on_client = on_client or (lambda s: None)
        self.on_keyframe_request = on_keyframe_request or (lambda: None)
        self.sock = None
        self.conn = None
        self._ready_conn = None     # set only after DXS3 handshake is written
        self._send_lock = threading.Lock()
        self.addr = None
        self._stop = threading.Event()
        self._accept_thread = None
        self.send_wait = 0.25
        self.send_stall = 2.0
        self.stats = {"sent": 0, "dropped": 0, "bytes": 0, "clients": 0}
        self.client_hz = 0
        self.client_portrait = None
        self.client_stats = None
        self.client_stats_at = 0.0

    def start(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", self.port))
            s.listen(1)
        except Exception:
            s.close()
            raise
        self.sock = s
        self._accept_thread = threading.Thread(target=self._accept, name="accept", daemon=True)
        self._accept_thread.start()
        self.log("监听 127.0.0.1:%d，等待手机连接…" % self.port)

    def _accept(self):
        self.sock.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            old = self.conn
            if old is not None:
                self._drop_client(old, quiet=True)
                self.log("上一路连接已断开，接受新连接")
            self.client_portrait = None
            self.client_stats = None
            self.client_stats_at = 0.0
            hz, hello_left = self._read_hello(conn)
            if self._stop.is_set():
                try:
                    conn.close()
                except OSError:
                    pass
                break
            self.client_hz = hz
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 256 * 1024)
            conn.setblocking(False)
            with self._send_lock:
                self.conn = conn
                self._ready_conn = None
                self.addr = addr
            self.stats["clients"] += 1
            self.log("手机已连接: %s:%d" % (addr[0], addr[1]))
            threading.Thread(target=self._read_uplink,
                             args=(conn, hello_left, hz <= 0),
                             name="uplink", daemon=True).start()
            try:
                self.on_client(addr)
            except Exception as e:
                self.log("客户端握手回调出错: %s" % e)
        self.log("监听线程退出")

    def _read_hello(self, conn, timeout=HELLO_TIMEOUT):
        """Read DXH1 <hz>\\n within total monotonic deadline."""
        buf = b""
        deadline = time.monotonic() + timeout
        while len(buf) < HELLO_MAX and b"\n" not in buf and not self._stop.is_set():
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            try:
                ready, _, _ = select.select([conn], [], [], min(rem, 0.2))
            except (OSError, ValueError):
                return 0, buf
            if not ready:
                continue
            try:
                chunk = conn.recv(HELLO_MAX - len(buf))
            except OSError:
                return 0, buf
            if not chunk:
                break
            buf += chunk
        hz = self._parse_hello(buf)
        if hz:
            self.log("手机面板刷新率 %dHz" % hz)
        return hz, buf

    @staticmethod
    def _parse_hello(buf):
        line = buf.split(b"\n", 1)[0].strip()
        if not line.startswith(HELLO_MAGIC):
            return 0
        try:
            hz = int(float(line[len(HELLO_MAGIC):].strip() or b"0"))
        except ValueError:
            return 0
        return hz if 1 <= hz <= 1000 else 0

    def _read_uplink(self, conn, buf, need_hello):
        """Read phone->PC control lines using select() without mutating socket timeout."""
        # Drain any lines already coalesced with DXH1 first.
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            self._handle_uplink_line(line.strip())
        late_deadline = (time.monotonic() + HELLO_LATE) if need_hello else 0.0
        while self.conn is conn and not self._stop.is_set():
            poll = UPLINK_POLL
            if need_hello:
                rem = late_deadline - time.monotonic()
                if rem <= 0:
                    need_hello = False
                else:
                    poll = min(rem, UPLINK_POLL)
            try:
                ready, _, _ = select.select([conn], [], [], poll)
            except (OSError, ValueError):
                break
            if not ready:
                continue
            try:
                chunk = conn.recv(1024)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._handle_uplink_line(line.strip())
            if len(buf) > UPLINK_LINE_MAX:
                buf = b""
        if self.conn is conn and not self._stop.is_set():
            self._drop_client(conn, quiet=True)

    def _handle_uplink_line(self, line):
        if not line:
            return
        if line.startswith(UP_MAGIC):
            st = self._parse_stats(line)
            if st is not None:
                self.client_stats = st
                self.client_stats_at = time.monotonic()
            return
        if line.startswith(EVENT_MAGIC):
            text = line[len(EVENT_MAGIC):].strip().decode("utf-8", "replace")
            if text:
                self.log("手机: " + text[:200])
            return
        if line.startswith(PORTRAIT_MAGIC):
            try:
                upright = int(float(line[len(PORTRAIT_MAGIC):].strip() or b"0")) != 0
            except ValueError:
                return
            if self.client_portrait != upright:
                self.client_portrait = upright
                self.log("手机方向: %s" % ("竖屏" if upright else "横屏"))
            return
        if line.startswith(KEYFRAME_MAGIC):
            try:
                self.on_keyframe_request()
            except Exception:
                pass
            return
        if line.startswith(HELLO_MAGIC) and self.client_hz <= 0:
            hz = self._parse_hello(line + b"\n")
            if hz:
                self.client_hz = hz
                self.log("手机面板刷新率 %dHz（握手之后才到）" % hz)

    @staticmethod
    def _parse_stats(line):
        parts = line[len(UP_MAGIC):].split()
        if len(parts) < 4:
            return None
        try:
            recv, shown, kbps, lat = [int(float(p)) for p in parts[:4]]
        except ValueError:
            return None
        if recv < 0 or shown < 0 or kbps < 0 or lat < 0:
            return None
        return {"recv_fps": recv, "shown_fps": shown,
                "kbps": kbps, "latency_ms": lat}

    def _drop_client(self, expected=None, quiet=False):
        with self._send_lock:
            if expected is not None and self.conn is not expected:
                return
            conn, self.conn = self.conn, None
            self._ready_conn = None
        if conn is None:
            return
        if not quiet:
            self.log("断开手机连接")
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass

    def drop_client(self):
        self._drop_client()

    def _write_buf(self, conn, buf):
        """Return 'ok', 'stall', 'err', or 'gone'."""
        view = memoryview(buf)
        waited = 0.0
        nonblock = (conn.gettimeout() == 0.0)
        while view:
            if self._stop.is_set() or conn is not self.conn:
                return "gone"
            if nonblock:
                try:
                    n = conn.send(view)
                except BlockingIOError:
                    n = -1
                except OSError:
                    return "err"
                if n > 0:
                    view = view[n:]
                    waited = 0.0
                    continue
                if n == 0:
                    return "err"
            try:
                _, ready, _ = select.select([], [conn], [], self.send_wait)
            except (OSError, ValueError):
                return "err"
            if not ready:
                waited += self.send_wait
                if waited >= self.send_stall:
                    return "stall"
                continue
            try:
                n = conn.send(view)
            except BlockingIOError:
                continue
            except OSError:
                return "err"
            if n <= 0:
                return "err"
            view = view[n:]
            waited = 0.0
        return "ok"

    def send_header(self, width, height, fps, note=""):
        with self._send_lock:
            conn = self.conn
            if conn is None:
                return False
            st = self._write_buf(conn, header(width, height, fps, note))
            if st == "ok":
                self._ready_conn = conn
                self.log("已发送握手 %dx%d@%d%s" % (
                    width, height, fps, ("  " + note) if note else ""))
                return True
        self.log("握手失败（%s）" % st)
        self._drop_client(conn, quiet=True)
        return False

    def put(self, units):
        """Send access units packed into a single contiguous DXS3 wire buffer."""
        if not units:
            return
        with self._send_lock:
            conn = self._ready_conn
            if conn is None or conn is not self.conn:
                return
            if _ACCEL is not None:
                wire, count, payload_bytes = _ACCEL.pack_dxs3_frames(units, now_us())
                st = self._write_buf(conn, wire)
                if st == "ok":
                    self.stats["sent"] += count
                    self.stats["bytes"] += payload_bytes
                    return
                if st == "stall":
                    self.log("手机停止接收数据（%.1f 秒写不进去），断开等它重连" % self.send_stall)
            else:
                buf = bytearray()
                count = 0
                payload_bytes = 0
                for u in units:
                    data = u[0]
                    ts = u[2] if len(u) > 2 else now_us()
                    buf += _FRAME_STRUCT.pack(len(data), ts)
                    buf += data
                    count += 1
                    payload_bytes += len(data)
                st = self._write_buf(conn, buf)
                if st == "ok":
                    self.stats["sent"] += count
                    self.stats["bytes"] += payload_bytes
                    return
                if st == "stall":
                    self.log("手机停止接收数据（%.1f 秒写不进去），断开等它重连" % self.send_stall)
        if st in ("stall", "err"):
            self._drop_client(conn, quiet=True)

    @property
    def connected(self):
        return self.conn is not None

    def stop(self):
        self._stop.set()
        self._drop_client(quiet=True)
        s, self.sock = self.sock, None
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
