"""Windows system tray icon & balloon notifications (pure ctypes, zero deps)."""
from collections import deque
import ctypes
import ctypes.wintypes as wt
import threading

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_BALLOON = WM_APP + 2
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_NULL = 0x0000
WM_COMMAND = 0x0111
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x01, 0x02, 0x04, 0x10
NIIF_INFO = 0x01
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x0002, 0x0100
IDI_APPLICATION = 32512
HWND_MESSAGE = wt.HWND(-3)
IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x0010, 0x0040

CMD_SHOW, CMD_QUIT = 1001, 1003


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wt.HICON),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HANDLE),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("message", wt.UINT),
        ("wParam", wt.WPARAM),
        ("lParam", wt.LPARAM),
        ("time", wt.DWORD),
        ("pt_x", wt.LONG),
        ("pt_y", wt.LONG),
    ]


user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p]
user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.LoadIconW.restype = wt.HICON
user32.LoadIconW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadImageW.restype = wt.HANDLE
user32.LoadImageW.argtypes = [
    wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.DestroyIcon.argtypes = [wt.HICON]
user32.DestroyIcon.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wt.HWND, wt.UINT, wt.UINT]
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.TrackPopupMenu.restype = wt.UINT
user32.TrackPopupMenu.argtypes = [
    wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, ctypes.c_void_p]
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
user32.UnregisterClassW.restype = wt.BOOL
user32.DestroyWindow.argtypes = [wt.HWND]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HINSTANCE
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wt.BOOL


def load_icon(path=None):
    """Return (HICON, owned_bool). File-loaded icons must be DestroyIcon'd."""
    if path:
        try:
            h = user32.LoadImageW(None, str(path), IMAGE_ICON, 0, 0,
                                  LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if h:
                return wt.HICON(h), True
        except Exception:
            pass
    try:
        return user32.LoadIconW(None, IDI_APPLICATION), False
    except Exception:
        return None, False


class Tray:
    """One tray icon + right-click menu on a dedicated message-loop thread."""

    def __init__(self, tip, on_command, icon=None, items=None, log=None):
        self.tip = (tip or "DroidExtend")[:127]
        self.on_command = on_command
        self.icon_path = icon
        self.items = items or []
        self.log = log or (lambda m, t=None: None)
        self._thread = None
        self._hwnd = None
        self._hicon = None
        self._icon_owned = False
        self._proc = None
        self._cls_name = None
        self._hinst = None
        self._ready = threading.Event()
        self._nid = None
        self._balloons = deque()
        self._balloon_lock = threading.Lock()

    def start(self):
        self._thread = threading.Thread(target=self._run, name="tray", daemon=True)
        self._thread.start()
        self._ready.wait(6.0)
        return self._hwnd is not None

    def stop(self):
        hwnd = self._hwnd
        if hwnd:
            try:
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(3.0)
        self._thread = None
        self._hwnd = None

    def balloon(self, title, text):
        """Show a tray balloon notification safely from any thread."""
        hwnd = self._hwnd
        if not hwnd:
            return False
        if self._thread is not None and self._thread.ident == threading.get_ident():
            self._balloon_now(title, text)
            return True
        with self._balloon_lock:
            self._balloons.append((title or "", text or ""))
        try:
            user32.PostMessageW(hwnd, WM_BALLOON, 0, 0)
            return True
        except Exception:
            return False

    def _balloon_now(self, title, text):
        nid = self._nid
        if nid is None:
            return
        try:
            nid.uFlags = NIF_INFO
            nid.szInfoTitle = (title or "")[:63]
            nid.szInfo = (text or "")[:255]
            nid.dwInfoFlags = NIIF_INFO
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def _cleanup_resources(self):
        if self._nid is not None:
            try:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            except Exception:
                pass
            self._nid = None
        if self._hwnd:
            try:
                user32.DestroyWindow(self._hwnd)
            except Exception:
                pass
            self._hwnd = None
        if self._cls_name and self._hinst:
            try:
                user32.UnregisterClassW(self._cls_name, self._hinst)
            except Exception:
                pass
            self._cls_name = None
        if self._hicon and self._icon_owned:
            try:
                user32.DestroyIcon(self._hicon)
            except Exception:
                pass
        self._hicon = None
        self._icon_owned = False

    def _run(self):
        try:
            self._create()
        except Exception as e:
            self._cleanup_resources()
            self.log("托盘图标创建失败：%s" % e)
            self._ready.set()
            return

        msg = MSG()
        while True:
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r in (0, -1):
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        self._cleanup_resources()

    def _create(self):
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = "DroidExtendTrayWnd_%d" % id(self)

        self._proc = WNDPROC(self._wndproc)
        hicon, owned = load_icon(self.icon_path)
        self._hicon = hicon
        self._icon_owned = owned
        self._hinst = hinst

        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.hIcon = hicon
        wc.lpszClassName = cls_name
        atom = user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            err = ctypes.get_last_error()
            if err not in (0, 1410):
                raise OSError("RegisterClassW 失败 (%d)" % err)
        self._cls_name = cls_name

        hwnd = user32.CreateWindowExW(0, cls_name, cls_name, 0, 0, 0, 0, 0,
                                      HWND_MESSAGE, None, hinst, None)
        if not hwnd:
            raise OSError("CreateWindowExW 失败 (%d)" % ctypes.get_last_error())

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = self.tip
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            user32.DestroyWindow(hwnd)
            raise OSError("Shell_NotifyIcon(NIM_ADD) 失败 (%d)" % ctypes.get_last_error())

        self._nid = nid
        self._hwnd = hwnd
        self._ready.set()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAYICON:
                ev = lparam & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._emit(CMD_SHOW)
                    return 0
                if ev == WM_RBUTTONUP:
                    self._menu(hwnd)
                    return 0
            elif msg == WM_BALLOON:
                while True:
                    with self._balloon_lock:
                        if not self._balloons:
                            break
                        title, text = self._balloons.popleft()
                    self._balloon_now(title, text)
                return 0
            elif msg == WM_COMMAND:
                self._emit(wparam & 0xFFFF)
                return 0
            elif msg == WM_CLOSE:
                # Delete icon BEFORE DestroyWindow so Windows never leaves a ghost icon.
                if self._nid is not None:
                    try:
                        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    except Exception:
                        pass
                    self._nid = None
                self._hwnd = None
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception as e:
            try:
                self.log("托盘消息处理失败：%s" % e)
            except Exception:
                pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _menu(self, hwnd):
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            for cmd, label in self.items:
                if label is None:
                    user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                else:
                    user32.AppendMenuW(menu, MF_STRING, cmd, label)
            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            choice = user32.TrackPopupMenu(
                menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, hwnd, None)
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)
            if choice:
                self._emit(choice)
        finally:
            user32.DestroyMenu(menu)

    def _emit(self, cmd):
        try:
            self.on_command(int(cmd))
        except Exception as e:
            try:
                self.log("托盘命令 %s 处理失败：%s" % (cmd, e))
            except Exception:
                pass


def available():
    try:
        return bool(user32.RegisterClassW) and bool(shell32.Shell_NotifyIconW)
    except Exception:
        return False
