"""Turn the phone's touches into real Windows mouse input over TCP 27184.

Wire format — 9-byte little-endian record (<BHHI):
    action  uint8   1 down | 2 move | 3 up | 4 scroll | 5 right click | 6 notice
    x       uint16  0..65535 normalised across picture (or notice code)
    y       uint16  0..65535
    z       uint32  scroll only: signed int16 dx (low 16) + dy (high 16)
"""
import ctypes
from ctypes import wintypes
import socket
import struct
import threading
import time

from _accel import ACCEL as _ACCEL

try:
    import win_display as _wd
except Exception:
    _wd = None

INPUT_PORT = 27184
REC = struct.Struct("<BHHI")
DOWN, MOVE, UP, SCROLL, RCLICK, NOTICE = 1, 2, 3, 4, 5, 6
SCREEN_OFF, SCREEN_ON, APP_GONE = 1, 2, 3

NOTICE_TEXT = {
    SCREEN_OFF: "手机熄屏了 —— 画面会停在最后一帧，点亮手机即可恢复",
    SCREEN_ON: "手机亮屏了",
    APP_GONE: "手机上的 DroidExtend 被系统关闭了 —— 投屏已中断",
}

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
WHEEL_DELTA = 120
STUCK_AFTER = 30.0

DOUBLE_CLICK_SLOP = 0.03
CLICK_SLOP_TICKS = DOUBLE_CLICK_SLOP * 65535.0
DOUBLE_CLICK_FALLBACK = 0.5
_DCLICK_TIME = None

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


# Private WinDLL instance so we never mutate ctypes.windll.user32 globally.
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetDoubleClickTime.argtypes = ()
user32.GetDoubleClickTime.restype = wintypes.UINT

_INPUT_SIZE = ctypes.sizeof(INPUT)


def double_click_time():
    global _DCLICK_TIME
    if _DCLICK_TIME is None:
        _DCLICK_TIME = DOUBLE_CLICK_FALLBACK
        try:
            ms = int(user32.GetDoubleClickTime())
            if ms > 0:
                _DCLICK_TIME = max(0.1, min(1.0, ms / 1000.0))
        except Exception:
            pass
    return _DCLICK_TIME


def _send(flags, dx=0, dy=0, data=0):
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.u.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return user32.SendInput(1, ctypes.byref(inp), _INPUT_SIZE)


def virtual_desktop():
    g = user32.GetSystemMetrics
    return {"left": g(SM_XVIRTUALSCREEN), "top": g(SM_YVIRTUALSCREEN),
            "width": g(SM_CXVIRTUALSCREEN), "height": g(SM_CYVIRTUALSCREEN)}


def physical_desktop():
    """Virtual desktop bounds in physical pixels."""
    if _wd is not None:
        try:
            mons = _wd.live_monitors()
            if mons:
                left = min(m["left"] for m in mons)
                top = min(m["top"] for m in mons)
                right = max(m["left"] + m["width"] for m in mons)
                bottom = max(m["top"] + m["height"] for m in mons)
                if right > left and bottom > top:
                    return {"left": left, "top": top,
                            "width": right - left, "height": bottom - top}
        except Exception:
            pass
    return virtual_desktop()


class Injector:
    """Maps normalised picture coordinates onto a display and injects mouse events."""

    TTL = 1.0

    def __init__(self, rect=None, device=None, log=None):
        self.rect = dict(rect) if rect else None
        self.device = device
        self.log = log or (lambda m: None)
        self._down = False
        self._down_at = 0.0
        self._wheel = 0.0
        self._hwheel = 0.0
        self._checked = 0.0
        self._desk = physical_desktop()
        self.frozen = 0
        self._last_pt = None
        self._last_req = None
        self.rejected = 0

    def set_rect(self, rect):
        self.rect = dict(rect) if rect else None
        self._checked = time.monotonic()

    def set_device(self, device):
        self.device = device
        self._checked = 0.0

    def _sync(self):
        now = time.monotonic()
        if now - self._checked < self.TTL:
            return
        self._checked = now
        desk = physical_desktop()
        if desk != self._desk:
            self._desk = desk
        if not self.device or _wd is None:
            return
        try:
            r = _wd.desktop_rect(self.device)
        except Exception:
            return
        if not r:
            return
        old = self.rect or {}
        if (r["left"] != old.get("left") or r["top"] != old.get("top")
                or r["width"] != old.get("width") or r["height"] != old.get("height")):
            self.rect = dict(r)
            self.log("触摸坐标已跟随显示器移动到 %d,%d %dx%d"
                     % (r["left"], r["top"], r["width"], r["height"]))

    def release(self, why=""):
        self._last_pt = None
        self._last_req = None
        self.frozen = 0
        if not self._down:
            self._wheel = self._hwheel = 0.0
            return False
        self._down = False
        self._wheel = self._hwheel = 0.0
        try:
            _send(MOUSEEVENTF_LEFTUP)
        except Exception:
            pass
        self.log("触摸手势已被重置（%s）" % (why or "连接结束"))
        return True

    def held_for(self):
        return (time.monotonic() - self._down_at) if self._down else 0.0

    def _screen(self, nx, ny):
        self._sync()
        r = self.rect or self._desk
        x = r["left"] + nx / 65535.0 * max(r["width"] - 1, 1)
        y = r["top"] + ny / 65535.0 * max(r["height"] - 1, 1)
        return x, y

    def _move_to(self, nx, ny):
        x, y = self._screen(nx, ny)
        d = self._desk
        ax = max(0, min(65535, int(round((x - d["left"]) * 65535.0 / max(d["width"] - 1, 1)))))
        ay = max(0, min(65535, int(round((y - d["top"]) * 65535.0 / max(d["height"] - 1, 1)))))
        n = _send(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, ax, ay)
        if not n:
            self.rejected += 1
            if self.rejected == 1:
                self.log("系统拒绝了触摸注入（SendInput 返回 0）：前台窗口的权限比本程序高。"
                         "用管理员身份启动本程序就能解决，否则这个窗口上的触摸会一直没反应")
        else:
            self.rejected = 0
        if self._down:
            self._check_frozen(int(x), int(y))
        return n

    def _check_frozen(self, req_x, req_y):
        """Only flag a wedged drag if the cursor stays completely stationary across
        distinct move requests (avoids false positives from async SendInput lag)."""
        pt = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return
        cur = (pt.x, pt.y)
        prev_pt, prev_req = self._last_pt, self._last_req
        self._last_pt, self._last_req = cur, (req_x, req_y)
        if prev_pt is None or prev_req is None:
            return
        # Cursor moved at all -> not frozen; or request barely moved -> ignore.
        if abs(cur[0] - prev_pt[0]) > 1 or abs(cur[1] - prev_pt[1]) > 1:
            self.frozen = 0
            return
        if abs(req_x - prev_req[0]) <= 5 and abs(req_y - prev_req[1]) <= 5:
            return
        self.frozen += 1
        if self.frozen >= 12:
            self.frozen = 0
            self.log("触摸被系统吞掉了（光标持续静止）：Windows 可能卡在拖动状态，先松开左键")
            self.release("输入被系统吞掉，可能卡在拖动状态")

    def down(self, nx, ny):
        self._move_to(nx, ny)
        self._down = True
        self._down_at = time.monotonic()
        self.frozen = 0
        self._last_pt = None
        return _send(MOUSEEVENTF_LEFTDOWN)

    def move(self, nx, ny):
        if self._down:
            self._down_at = time.monotonic()
        return self._move_to(nx, ny)

    def up(self, nx, ny):
        self._move_to(nx, ny)
        self._down = False
        self._wheel = self._hwheel = 0.0
        self.frozen = 0
        self._last_pt = None
        return _send(MOUSEEVENTF_LEFTUP)

    def right_click(self, nx, ny):
        self._move_to(nx, ny)
        arr = (INPUT * 2)()
        arr[0].type = INPUT_MOUSE
        arr[0].u.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_RIGHTDOWN, 0, 0)
        arr[1].type = INPUT_MOUSE
        arr[1].u.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_RIGHTUP, 0, 0)
        return user32.SendInput(2, arr, _INPUT_SIZE)

    def scroll(self, dx, dy):
        held = self.held_for()
        if 0 < held < STUCK_AFTER:
            return 0
        if held:
            self.release("按住超过 %.0f 秒没有动作" % STUCK_AFTER)
        self._wheel += dy
        self._hwheel += dx
        n = 0
        steps_v = int(self._wheel / 40.0)
        if steps_v:
            self._wheel -= steps_v * 40.0
            _send(MOUSEEVENTF_WHEEL, data=(steps_v * WHEEL_DELTA) & 0xFFFFFFFF)
            n += abs(steps_v)
        steps_h = int(self._hwheel / 40.0)
        if steps_h:
            self._hwheel -= steps_h * 40.0
            _send(MOUSEEVENTF_HWHEEL, data=(steps_h * WHEEL_DELTA) & 0xFFFFFFFF)
            n += abs(steps_h)
        return n


class TouchServer:
    """Single-client input listener with serialized gesture state."""

    def __init__(self, rect=None, device=None, port=INPUT_PORT, log=None,
                 on_notice=None, injector=None):
        self.port = port
        self.log = log or (lambda m: None)
        self.on_notice = on_notice
        self.injector = injector if injector is not None else Injector(rect, device, log)
        self.sock = None
        self._conn = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.stats = {"events": 0, "clients": 0, "notices": 0,
                      "received": 0, "merged": 0, "double": 0}
        self._last_click = None
        self._press = None
        self._snap = None

    def _forget_click(self):
        self._last_click = None
        self._snap = None

    def set_rect(self, rect):
        self.injector.set_rect(rect)

    def set_device(self, device):
        self.injector.set_device(device)

    def release(self, why=""):
        with self._lock:
            self._forget_click()
            self._press = None
            return self.injector.release(why)

    def start(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", self.port))
            s.listen(2)
            s.settimeout(0.5)
        except Exception:
            s.close()
            raise
        self.sock = s
        threading.Thread(target=self._accept, name="touch-accept", daemon=True).start()
        threading.Thread(target=self._watchdog, name="touch-watchdog", daemon=True).start()
        self.log("触摸通道监听 127.0.0.1:%d" % self.port)

    def _watchdog(self):
        while not self._stop.wait(2.0):
            if self.injector.held_for() > STUCK_AFTER:
                self.release("手机长时间没有动作")

    def _close_conn(self, expected=None):
        with self._lock:
            if expected is not None and self._conn is not expected:
                return None
            conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        return conn

    def _accept(self):
        while not self._stop.is_set():
            try:
                conn, addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            old = self._close_conn()
            if old is not None:
                self.release("新触摸连接替换旧连接")
            with self._lock:
                self._conn = conn
            self.stats["clients"] += 1
            self.log("触摸通道已连接: %s:%d" % addr)
            threading.Thread(target=self._read, args=(conn,), name="touch-read", daemon=True).start()

    def _read(self, conn):
        conn.settimeout(1.0)
        buf = bytearray()
        rec_size = REC.size
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf.extend(chunk)
                n_full = (len(buf) // rec_size) * rec_size
                if n_full:
                    consumed = self._apply_raw(buf)
                    if consumed:
                        del buf[:consumed]
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            # Only reset gesture state if this connection is still active (or unbound in unit tests).
            with self._lock:
                active = (self._conn is None or self._conn is conn)
                if self._conn is conn:
                    self._conn = None
            if active:
                self.release("手机断开")
            self.log("触摸通道已断开")

    def _apply_raw(self, buf):
        if _ACCEL is not None:
            keep, received, merged, consumed = _ACCEL.decode_touch_batch(buf)
            if consumed:
                with self._lock:
                    self.stats["received"] += received
                    self.stats["merged"] += merged
                    for action, x, y, z in keep:
                        self._apply(action, x, y, z)
            return consumed
        rec_size = REC.size
        n_full = (len(buf) // rec_size) * rec_size
        if not n_full:
            return 0
        with memoryview(buf) as mv:
            with mv[:n_full] as sub:
                recs = list(REC.iter_unpack(sub))
        self._apply_all(recs)
        return n_full

    def _apply_all(self, recs):
        with self._lock:
            self.stats["received"] += len(recs)
            keep = []
            for rec in recs:
                if rec[0] == MOVE and keep and keep[-1][0] == MOVE:
                    keep[-1] = rec
                else:
                    keep.append(rec)
            self.stats["merged"] += len(recs) - len(keep)
            for action, x, y, z in keep:
                self._apply(action, x, y, z)

    def _down(self, x, y):
        self._press = "clean"
        self._snap = None
        prev = self._last_click
        if prev is not None:
            dt = time.monotonic() - prev[0]
            if (dt <= double_click_time()
                    and abs(prev[1] - x) <= CLICK_SLOP_TICKS
                    and abs(prev[2] - y) <= CLICK_SLOP_TICKS):
                self._snap = (prev[1], prev[2])
        if self._snap is not None:
            x, y = self._snap
        self.injector.down(x, y)

    def _move(self, x, y):
        if self._press is not None:
            self._press = "moved"
            self._snap = None
        self._last_click = None
        self.injector.move(x, y)

    def _up(self, x, y):
        if self._snap is not None:
            x, y = self._snap
            self.stats["double"] += 1
        if self._press == "clean":
            self._last_click = (time.monotonic(), x, y)
        else:
            self._last_click = None
        self._press = None
        self._snap = None
        self.injector.up(x, y)

    def _apply(self, action, x, y, z):
        self.stats["events"] += 1
        try:
            if action == DOWN:
                self._down(x, y)
            elif action == MOVE:
                self._move(x, y)
            elif action == UP:
                self._up(x, y)
            elif action == RCLICK:
                self._forget_click()
                self.injector.right_click(x, y)
            elif action == NOTICE:
                self._forget_click()
                self._notice(x)
            elif action == SCROLL:
                self._forget_click()
                dx = z & 0xFFFF
                if dx >= 0x8000:
                    dx -= 0x10000
                dy = (z >> 16) & 0xFFFF
                if dy >= 0x8000:
                    dy -= 0x10000
                self.injector.scroll(dx, dy)
        except Exception as e:
            self.log("注入输入失败: %s" % e)

    def _notice(self, code):
        self.stats["notices"] += 1
        msg = NOTICE_TEXT.get(code, "手机发来通知 %d" % code)
        self.log(msg)
        if self.on_notice is not None:
            try:
                self.on_notice(code, msg)
            except Exception:
                pass

    def stop(self):
        self._stop.set()
        self._close_conn()
        if self.injector.held_for():
            self.release("触摸服务已停止")
        s, self.sock = self.sock, None
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
