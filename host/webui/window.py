"""Native Win32 window chrome for the pywebview shell (event-driven, zero polling)."""
import ctypes
import ctypes.wintypes as wt
import os
import threading

import win_display as _wd

try:
    import caption as _caption
except Exception:
    _caption = None

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi = ctypes.WinDLL("gdi32")
_dwm = ctypes.WinDLL("dwmapi")
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)
ENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

GWL_WNDPROC = -4
GWL_STYLE = -16
WS_POPUP = 0x80000000
WS_THICKFRAME = 0x00040000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_CLIPCHILDREN = 0x02000000

WM_SIZE = 0x0005
WM_PAINT = 0x000F
WM_QUERYENDSESSION = 0x0011
WM_ERASEBKGND = 0x0014
WM_ENDSESSION = 0x0016
WM_SETTINGCHANGE = 0x001A
WM_GETMINMAXINFO = 0x0024
WM_NCDESTROY = 0x0082
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCLBUTTONDOWN = 0x00A1
WM_NCLBUTTONDBLCLK = 0x00A3
WM_NCRBUTTONUP = 0x00A5
WM_NCRBUTTONDBLCLK = 0x00A6
WM_SYSCOMMAND = 0x0112
WM_EXITSIZEMOVE = 0x0232
WM_DPICHANGED = 0x02E0

SIZE_RESTORED = 0
SIZE_MINIMIZED = 1
SIZE_MAXIMIZED = 2
HTCAPTION = 2
RGN_DIFF = 4

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_MAXIMIZE = 3
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9

SM_CXSIZEFRAME = 32
SM_CXPADDEDBORDER = 92
MONITOR_DEFAULTTONEAREST = 2

DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWCP_ROUND = 2

SC_SIZE = 0xF000
SC_MOVE = 0xF010
SC_MINIMIZE = 0xF020
SC_MAXIMIZE = 0xF030
SC_CLOSE = 0xF060
SC_RESTORE = 0xF120
SC_KEYMENU = 0xF100
MF_GRAYED = 0x00000001
TPM_RETURNCMD = 0x0100

FRAME_BG_DARK = 0x111418
FRAME_BG_LIGHT = 0xF6F8FB
FRAME_LINE_DARK = 0x2D343E
FRAME_LINE_LIGHT = 0xD0D9E3

MIN_W = 880
MIN_H = 600
CAPTION_H = 44
# 4 right-side .wbtn buttons (32px each) + 3*(8px gap + 2px margin) + 10px padding-right = 168 CSS px,
# plus 12px margin so #btnMenu and its tooltip are never clipped by the carved caption region.
BUTTONS_W = 180

ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000
MUTEX_NAME = "Local\\DroidExtend.SingleInstance"
_mutex = None


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [("rgrc", RECT * 3), ("lppos", ctypes.c_void_p)]


class MINMAXINFO(ctypes.Structure):
    _fields_ = [("ptReserved", wt.POINT), ("ptMaxSize", wt.POINT),
                ("ptMaxPosition", wt.POINT), ("ptMinTrackSize", wt.POINT),
                ("ptMaxTrackSize", wt.POINT)]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint), ("flags", ctypes.c_uint),
                ("showCmd", ctypes.c_uint), ("ptMinPosition", wt.POINT),
                ("ptMaxPosition", wt.POINT), ("rcNormalPosition", RECT)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wt.DWORD)]


# Full 64-bit Win32 prototypes
_gdi.CreateRectRgn.restype = wt.HRGN
_gdi.CreateRectRgn.argtypes = [ctypes.c_int] * 4
_gdi.CombineRgn.restype = ctypes.c_int
_gdi.CombineRgn.argtypes = [wt.HRGN, wt.HRGN, wt.HRGN, ctypes.c_int]
_gdi.DeleteObject.restype = wt.BOOL
_gdi.DeleteObject.argtypes = [wt.HGDIOBJ]

_dwm.DwmSetWindowAttribute.restype = ctypes.c_long
_dwm.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]

_k32.CreateMutexW.restype = wt.HANDLE
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
_k32.OpenMutexW.restype = wt.HANDLE
_k32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
_k32.CloseHandle.restype = wt.BOOL
_k32.CloseHandle.argtypes = [wt.HANDLE]

_u32.SetWindowRgn.restype = ctypes.c_int
_u32.SetWindowRgn.argtypes = [wt.HWND, wt.HRGN, wt.BOOL]
_u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
_u32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
_u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
_u32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
_u32.DefWindowProcW.restype = LRESULT
_u32.DefWindowProcW.argtypes = [wt.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
_u32.SendMessageW.restype = LRESULT
_u32.SendMessageW.argtypes = [wt.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
_u32.PostMessageW.restype = wt.BOOL
_u32.PostMessageW.argtypes = [wt.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
_u32.CallWindowProcW.restype = LRESULT
_u32.CallWindowProcW.argtypes = [ctypes.c_void_p, wt.HWND, ctypes.c_uint,
                                 ctypes.c_size_t, ctypes.c_ssize_t]
_u32.GetSystemMenu.restype = wt.HMENU
_u32.GetSystemMenu.argtypes = [wt.HWND, wt.BOOL]
_u32.EnableMenuItem.restype = ctypes.c_int
_u32.EnableMenuItem.argtypes = [wt.HMENU, ctypes.c_uint, ctypes.c_uint]
_u32.TrackPopupMenu.restype = ctypes.c_int
_u32.TrackPopupMenu.argtypes = [wt.HMENU, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wt.HWND, ctypes.c_void_p]
_u32.GetWindowRect.restype = wt.BOOL
_u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(RECT)]
_u32.GetClientRect.restype = wt.BOOL
_u32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(RECT)]
_u32.InvalidateRect.restype = wt.BOOL
_u32.InvalidateRect.argtypes = [wt.HWND, ctypes.POINTER(RECT), wt.BOOL]
_u32.GetWindowPlacement.restype = wt.BOOL
_u32.GetWindowPlacement.argtypes = [wt.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
_u32.SetWindowPlacement.restype = wt.BOOL
_u32.SetWindowPlacement.argtypes = [wt.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
_u32.SetWindowPos.restype = wt.BOOL
_u32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, ctypes.c_uint]
_u32.ShowWindow.restype = wt.BOOL
_u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
_u32.IsZoomed.restype = wt.BOOL
_u32.IsZoomed.argtypes = [wt.HWND]
_u32.IsIconic.restype = wt.BOOL
_u32.IsIconic.argtypes = [wt.HWND]
_u32.IsWindow.restype = wt.BOOL
_u32.IsWindow.argtypes = [wt.HWND]
_u32.IsWindowVisible.restype = wt.BOOL
_u32.IsWindowVisible.argtypes = [wt.HWND]
_u32.GetDpiForWindow.restype = ctypes.c_uint
_u32.GetDpiForWindow.argtypes = [wt.HWND]
_u32.GetSystemMetricsForDpi.restype = ctypes.c_int
_u32.GetSystemMetricsForDpi.argtypes = [ctypes.c_int, ctypes.c_uint]
_u32.MonitorFromWindow.restype = ctypes.c_void_p
_u32.MonitorFromWindow.argtypes = [wt.HWND, ctypes.c_uint]
_u32.MonitorFromPoint.restype = ctypes.c_void_p
_u32.MonitorFromPoint.argtypes = [wt.POINT, ctypes.c_uint]
_u32.GetMonitorInfoW.restype = wt.BOOL
_u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
_u32.ReleaseCapture.restype = wt.BOOL
_u32.ReleaseCapture.argtypes = []
_u32.SetForegroundWindow.restype = wt.BOOL
_u32.SetForegroundWindow.argtypes = [wt.HWND]
_u32.GetWindowTextLengthW.restype = ctypes.c_int
_u32.GetWindowTextLengthW.argtypes = [wt.HWND]
_u32.GetWindowTextW.restype = ctypes.c_int
_u32.GetWindowTextW.argtypes = [wt.HWND, ctypes.c_wchar_p, ctypes.c_int]
_u32.GetWindowThreadProcessId.restype = wt.DWORD
_u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_u32.EnumWindows.restype = wt.BOOL
_u32.EnumWindows.argtypes = [ENUMPROC, wt.LPARAM]
_u32.EnumChildWindows.restype = wt.BOOL
_u32.EnumChildWindows.argtypes = [wt.HWND, ENUMPROC, wt.LPARAM]
_u32.GetParent.restype = wt.HWND
_u32.GetParent.argtypes = [wt.HWND]
_u32.GetClassNameW.restype = ctypes.c_int
_u32.GetClassNameW.argtypes = [wt.HWND, ctypes.c_wchar_p, ctypes.c_int]


def resolve_dark(theme):
    """Resolve 'dark' / 'light' / 'auto' against Windows AppsUseLightTheme."""
    if theme == "light":
        return False
    if theme == "dark":
        return True
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as k:
            val, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            return int(val) == 0
    except Exception:
        return True


def dpi_aware():
    """Enable Per-Monitor-V2 DPI awareness before any window is created."""
    _wd.set_dpi_aware()


def _class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    _u32.GetClassNameW(wt.HWND(hwnd), buf, 256)
    return buf.value


def _monitor_info(handle):
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if handle and _u32.GetMonitorInfoW(handle, ctypes.byref(info)):
        return info
    return None


def work_area(x, y):
    info = _monitor_info(_u32.MonitorFromPoint(wt.POINT(int(x), int(y)),
                                               MONITOR_DEFAULTTONEAREST))
    if info is None:
        return (0, 0, 1920, 1040)
    w = info.rcWork
    return (w.left, w.top, w.right, w.bottom)


def find_hwnd(title, pid):
    found = []

    def _enum(h, _lp):
        n = _u32.GetWindowTextLengthW(h)
        if not n:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _u32.GetWindowTextW(h, buf, n + 1)
        p = wt.DWORD()
        _u32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and buf.value == title:
            found.append(h)
        return True

    _u32.EnumWindows(ENUMPROC(_enum), 0)
    return found[0] if found else 0


def single_instance():
    """Return True if this is the first running instance."""
    global _mutex
    try:
        _mutex = _k32.CreateMutexW(None, False, MUTEX_NAME)
        return ctypes.get_last_error() != ERROR_ALREADY_EXISTS
    except Exception:
        return True


def is_another_instance_running():
    """Probe the single-instance mutex without claiming it (works when hidden in tray)."""
    try:
        h = _k32.OpenMutexW(SYNCHRONIZE, False, MUTEX_NAME)
        if h:
            _k32.CloseHandle(h)
            return True
    except Exception:
        pass
    return False


def activate_existing(title):
    """Bring an already-running copy (even if hidden to tray) to the foreground."""
    found = []

    def _cb(h, _lp):
        n = _u32.GetWindowTextLengthW(h)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            _u32.GetWindowTextW(h, buf, n + 1)
            if buf.value == title:
                r = RECT()
                _u32.GetWindowRect(h, ctypes.byref(r))
                if (r.right - r.left) > 200 and (r.bottom - r.top) > 200:
                    found.append(h)
        return True

    try:
        _u32.EnumWindows(ENUMPROC(_cb), 0)
    except Exception:
        return False
    if not found:
        return False
    h = wt.HWND(found[0])
    _u32.ShowWindow(h, SW_RESTORE)
    _u32.SetWindowPos(h, wt.HWND(-1), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
    _u32.SetWindowPos(h, wt.HWND(-2), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
    _u32.SetForegroundWindow(h)
    return True


class Win:
    """Real Win32 window wearing the WebView2 page as its client area."""

    def __init__(self, hwnd, scale=1.0, on_state=None):
        self.hwnd = wt.HWND(hwnd)
        self.scale = float(scale or 1.0)
        self.on_state = on_state
        self.on_shutdown = None
        self.on_theme_change = None
        self.maxed = bool(_u32.IsZoomed(self.hwnd))
        self._iconic = bool(_u32.IsIconic(self.hwnd))
        self._shutdown_busy = False
        self._proc = WNDPROC(self._wndproc)
        self._cap_proc = WNDPROC(self._cap_wndproc)
        self._old = None
        self._caps = {}
        self._page = None
        self._surface = int(self.hwnd.value or 0)
        self._hole = None
        self.dpi = int(_u32.GetDpiForWindow(self.hwnd) or 0) or int(round(self.scale * 96)) or 96
        if 72 <= self.dpi <= 480:
            self.scale = self.dpi / 96.0
        self.caption = _caption.Caption(self.scale, True) if _caption is not None else None
        self._update_metrics()
        self._normal = self.rect()
        self._fix_style()
        self._old = _u32.SetWindowLongPtrW(
            self.hwnd, GWL_WNDPROC, ctypes.cast(self._proc, ctypes.c_void_p).value) or None
        self._dwm()
        self._reframe()

    def _sync_dpi(self):
        dpi = int(_u32.GetDpiForWindow(self.hwnd) or 0)
        if 72 <= dpi <= 480:
            scale = dpi / 96.0
            if dpi != self.dpi or abs(scale - self.scale) > 0.005:
                self.dpi = dpi
                self.scale = scale
                self._update_metrics()
                if self.caption is not None:
                    self.caption.set_scale(self.scale)
                self._hole = None

    def _update_metrics(self):
        self.min_w = int(round(MIN_W * self.scale))
        self.min_h = int(round(MIN_H * self.scale))
        x = _u32.GetSystemMetricsForDpi(SM_CXSIZEFRAME, self.dpi)
        px = _u32.GetSystemMetricsForDpi(SM_CXPADDEDBORDER, self.dpi)
        self.border = max(1, x + px)

    def _fix_style(self):
        style = int(_u32.GetWindowLongPtrW(self.hwnd, GWL_STYLE))
        want = (WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX |
                WS_MAXIMIZEBOX | WS_CLIPCHILDREN)
        style = (style | want) & ~int(WS_POPUP)
        _u32.SetWindowLongPtrW(self.hwnd, GWL_STYLE, ctypes.c_ssize_t(style).value)
        self._reframe()

    def _reframe(self):
        _u32.SetWindowPos(self.hwnd, None, 0, 0, 0, 0,
                          SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER |
                          SWP_NOACTIVATE | SWP_FRAMECHANGED)

    def _dwm(self):
        pref = ctypes.c_int(DWMWCP_ROUND)
        _dwm.DwmSetWindowAttribute(self.hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                                   ctypes.byref(pref), ctypes.sizeof(pref))

    def dark_frame(self, dark=True):
        v = ctypes.c_int(1 if dark else 0)
        for attr in (DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD):
            _dwm.DwmSetWindowAttribute(self.hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

    @staticmethod
    def _colorref(rgb):
        if rgb is None:
            return 0xFFFFFFFF
        return ((rgb & 0xFF) << 16) | (rgb & 0xFF00) | ((rgb >> 16) & 0xFF)

    def _set_color(self, attr, rgb):
        c = ctypes.c_uint(self._colorref(rgb))
        try:
            return _dwm.DwmSetWindowAttribute(self.hwnd, attr, ctypes.byref(c), ctypes.sizeof(c))
        except Exception:
            return -1

    def frame_colors(self, bg, border=None):
        self._set_color(DWMWA_CAPTION_COLOR, bg)
        self._set_color(DWMWA_BORDER_COLOR, border)

    # --------------------------------------------------------------- wndproc
    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_NCCALCSIZE and wparam:
                self._calc_client(lparam)
                return 0
            if msg == WM_GETMINMAXINFO:
                self._minmax(lparam)
                return 0
            if msg == WM_QUERYENDSESSION:
                self._shutdown_hook()
                return 1
            if msg == WM_ENDSESSION:
                return 0
            if msg == WM_NCRBUTTONUP and wparam == HTCAPTION:
                if self._system_menu(lparam):
                    return 0
            if msg in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK, WM_NCRBUTTONDBLCLK) and wparam == HTCAPTION:
                return _u32.DefWindowProcW(hwnd, msg, wparam, lparam)
            if msg == WM_ERASEBKGND and self.caption is not None and int(hwnd) == self._surface:
                return 1
            if msg == WM_DPICHANGED:
                new_dpi = int(wparam & 0xFFFF)
                if 72 <= new_dpi <= 480:
                    self.dpi = new_dpi
                    self.scale = new_dpi / 96.0
                    self._update_metrics()
                    if self.caption is not None:
                        self.caption.set_scale(self.scale)
                    self._hole = None
            elif msg == WM_SETTINGCHANGE and self.on_theme_change is not None:
                cb = self.on_theme_change
                threading.Thread(target=self._safe_call, args=(cb,), daemon=True).start()
            elif msg == WM_NCDESTROY:
                self.stop()
        except Exception:
            pass

        r = _u32.CallWindowProcW(self._old, hwnd, msg, wparam, lparam)

        try:
            if msg == WM_SIZE:
                self._on_size(wparam)
            elif msg == WM_EXITSIZEMOVE:
                if not self.is_zoomed() and not self.is_minimized() and _u32.IsWindowVisible(self.hwnd):
                    self._normal = self.rect()
                    self.sync_placement()
                self.cut_caption_hole()
                self.repaint_caption()
            elif msg == WM_PAINT and self.caption is not None and int(hwnd) == self._surface:
                self._paint_caption(hwnd)
        except Exception:
            pass
        return r

    @staticmethod
    def _safe_call(cb, *args):
        try:
            cb(*args)
        except Exception:
            pass

    def _on_size(self, size_type):
        zoomed = (size_type == SIZE_MAXIMIZED) or bool(_u32.IsZoomed(self.hwnd))
        iconic = (size_type == SIZE_MINIMIZED) or bool(_u32.IsIconic(self.hwnd))
        came_back = (self._iconic and not iconic) or (self.maxed and not zoomed)
        self._iconic = iconic

        if came_back and not zoomed and not iconic and self._normal:
            _, _, w, h = self.rect()
            nx, ny, nw, nh = self._normal
            if abs(nw - w) > 4 or abs(nh - h) > 4:
                self.set_rect(nx, ny, nw, nh)

        if zoomed != self.maxed:
            self.maxed = zoomed
            if self.on_state is not None:
                threading.Thread(target=self._safe_call, args=(self.on_state, zoomed),
                                 daemon=True).start()

        if not zoomed and not iconic and _u32.IsWindowVisible(self.hwnd):
            self._normal = self.rect()

        if not iconic:
            self.cut_caption_hole()
            self.repaint_caption()

    def _shutdown_hook(self):
        if self._shutdown_busy or self.on_shutdown is None:
            return
        self._shutdown_busy = True
        done = threading.Event()

        def work():
            try:
                self.on_shutdown()
            except Exception:
                pass
            finally:
                done.set()

        threading.Thread(target=work, name="dx-shutdown", daemon=True).start()
        done.wait(2.0)

    def _system_menu(self, lparam):
        hmenu = _u32.GetSystemMenu(self.hwnd, False)
        if not hmenu:
            return False
        x = ctypes.c_short(lparam & 0xFFFF).value
        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        zoomed = bool(_u32.IsZoomed(self.hwnd))
        for cmd, on in ((SC_RESTORE, zoomed), (SC_MAXIMIZE, not zoomed),
                        (SC_MOVE, not zoomed), (SC_SIZE, not zoomed),
                        (SC_MINIMIZE, True), (SC_CLOSE, True)):
            _u32.EnableMenuItem(hmenu, cmd, 0 if on else MF_GRAYED)
        _u32.SetForegroundWindow(self.hwnd)
        cmd = _u32.TrackPopupMenu(hmenu, TPM_RETURNCMD, x, y, 0, self.hwnd, None)
        if cmd:
            _u32.PostMessageW(self.hwnd, WM_SYSCOMMAND, cmd, 0)
        return True

    # ------------------------------------------------------- caption band
    def _page_host(self):
        h = self._page
        if h:
            try:
                if _u32.IsWindow(wt.HWND(h)) and _class_name(h).startswith("Chrome_WidgetWin_0"):
                    return wt.HWND(h)
            except Exception:
                pass
        self._page = None
        kids = []

        def _cb(child, _lp):
            kids.append(child)
            return True

        try:
            _u32.EnumChildWindows(self.hwnd, ENUMPROC(_cb), 0)
        except Exception:
            return None
        for child in kids:
            try:
                if _class_name(child).startswith("Chrome_WidgetWin_0"):
                    self._page = int(child)
                    return wt.HWND(self._page)
            except Exception:
                continue
        return None

    def _caption_surface(self):
        """Window directly exposed behind Chrome_WidgetWin_0's carved caption band."""
        h = self._surface
        if h and _u32.IsWindow(wt.HWND(h)):
            return wt.HWND(h)
        target = self._page_host()
        if target:
            try:
                parent = _u32.GetParent(target)
                if parent and _u32.IsWindow(parent):
                    self._surface = int(parent)
                    return wt.HWND(self._surface)
            except Exception:
                pass
        self._surface = int(self.hwnd.value or 0)
        return self.hwnd

    def _subclass_child(self, h):
        hi = int(h)
        if not hi or hi == int(self.hwnd.value or 0) or hi in self._caps:
            return
        p = wt.DWORD()
        _u32.GetWindowThreadProcessId(wt.HWND(hi), ctypes.byref(p))
        if p.value != os.getpid():
            return
        try:
            old = _u32.SetWindowLongPtrW(
                wt.HWND(hi), GWL_WNDPROC, ctypes.cast(self._cap_proc, ctypes.c_void_p).value)
        except Exception:
            return
        if old:
            self._caps[hi] = old

    def set_caption(self, title=None, sub=None, ver=None):
        if self.caption is None:
            return
        self.caption.set_text(title, sub, ver)
        self.repaint_caption()

    def set_caption_theme(self, dark):
        if self.caption is None:
            return
        self.caption.set_theme(dark)
        self.repaint_caption()

    def repaint_caption(self):
        if self.caption is None:
            return
        self._sync_dpi()
        surf = self._caption_surface()
        rc = RECT()
        if not _u32.GetClientRect(surf, ctypes.byref(rc)):
            return
        w = rc.right - rc.left - int(round(BUTTONS_W * self.scale))
        if w <= 0:
            return
        band = RECT(0, 0, w, int(round(CAPTION_H * self.scale)))
        _u32.InvalidateRect(surf, ctypes.byref(band), False)

    def _paint_caption(self, hwnd=None):
        if self.caption is None:
            return
        if hwnd:
            surf = hwnd if isinstance(hwnd, wt.HWND) else wt.HWND(int(hwnd))
        else:
            surf = self._caption_surface()
        rc = RECT()
        if not _u32.GetClientRect(surf, ctypes.byref(rc)):
            return
        w = rc.right - rc.left - int(round(BUTTONS_W * self.scale))
        if w > 0:
            self.caption.paint(surf, w)

    def cut_caption_hole(self):
        """Carve the draggable title-bar band out of the WebView host window region."""
        self._sync_dpi()
        target = self._page_host()
        if not target:
            return False
        # Track & subclass the immediate parent of Chrome_WidgetWin_0 (WinForms WebView2
        # control) because it is the surface actually exposed behind the carved hole.
        try:
            parent = _u32.GetParent(target)
            if parent and _u32.IsWindow(parent):
                self._surface = int(parent)
                self._subclass_child(parent)
        except Exception:
            pass
        rc = RECT()
        if not _u32.GetWindowRect(target, ctypes.byref(rc)):
            return False
        w, h = rc.right - rc.left, rc.bottom - rc.top
        cap = min(int(round(CAPTION_H * self.scale)), h)
        btns = min(int(round(BUTTONS_W * self.scale)), w)
        if w <= btns or cap <= 0:
            return False
        key = (int(target.value or 0), w, h, cap, btns)
        if key == self._hole:
            return True

        whole = hole = rgn = None
        try:
            whole = _gdi.CreateRectRgn(0, 0, w, h)
            hole = _gdi.CreateRectRgn(0, 0, w - btns, cap)
            rgn = _gdi.CreateRectRgn(0, 0, 1, 1)
            _gdi.CombineRgn(rgn, whole, hole, RGN_DIFF)
            if _u32.SetWindowRgn(target, rgn, True):
                rgn = None  # Windows now owns rgn; never delete it.
                self._hole = key
                return True
            return False
        except Exception:
            return False
        finally:
            for g in (whole, hole, rgn):
                if g:
                    _gdi.DeleteObject(g)

    def hook_caption(self):
        """Subclass in-process child wrappers so the caption band answers HTCAPTION."""
        kids = []

        def _cb(h, _lp):
            kids.append(h)
            return True

        try:
            _u32.EnumChildWindows(self.hwnd, ENUMPROC(_cb), 0)
        except Exception:
            return False
        for h in kids:
            self._subclass_child(h)
        ok = self.cut_caption_hole()
        if ok:
            self.repaint_caption()
        return ok

    def _cap_wndproc(self, hwnd, msg, wparam, lparam):
        hi = int(hwnd)
        is_surf = (self.caption is not None and hi == self._surface)
        try:
            if msg == WM_NCHITTEST and self._in_caption(lparam):
                return HTCAPTION
            if msg in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK, WM_NCRBUTTONUP,
                       WM_NCRBUTTONDBLCLK) and wparam == HTCAPTION:
                _u32.PostMessageW(self.hwnd, msg, wparam, lparam)
                return 0
            if msg == WM_ERASEBKGND and is_surf:
                return 1
        except Exception:
            pass
        old = self._caps.get(hi)
        if old:
            r = _u32.CallWindowProcW(ctypes.c_void_p(old), hwnd, msg, wparam, lparam)
        else:
            r = _u32.DefWindowProcW(hwnd, msg, wparam, lparam)
        try:
            if msg == WM_PAINT and is_surf:
                self._paint_caption(hwnd)
            elif msg == WM_SIZE and (is_surf or hi == self._page):
                self.cut_caption_hole()
                self.repaint_caption()
        except Exception:
            pass
        return r

    def _in_caption(self, lparam):
        self._sync_dpi()
        sx = ctypes.c_short(lparam & 0xFFFF).value
        sy = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        r = RECT()
        surf = self._caption_surface()
        if surf and _u32.GetWindowRect(surf, ctypes.byref(r)):
            cx, cy, cw = r.left, r.top, r.right - r.left
        else:
            cx, cy, cw, _ch = self.client_rect()
        cap = int(round(CAPTION_H * self.scale))
        btns = int(round(BUTTONS_W * self.scale))
        return (cy <= sy < cy + cap) and (cx <= sx < cx + cw - btns)

    def _calc_client(self, lparam):
        params = ctypes.cast(ctypes.c_void_p(lparam),
                             ctypes.POINTER(NCCALCSIZE_PARAMS)).contents
        r = params.rgrc[0]
        b = self.border
        r.left += b
        r.top += b
        r.right -= b
        r.bottom -= b
        params.rgrc[0] = r

    def _minmax(self, lparam):
        mmi = ctypes.cast(ctypes.c_void_p(lparam), ctypes.POINTER(MINMAXINFO)).contents
        mmi.ptMinTrackSize.x = self.min_w
        mmi.ptMinTrackSize.y = self.min_h
        info = _monitor_info(_u32.MonitorFromWindow(self.hwnd, MONITOR_DEFAULTTONEAREST))
        if info is None:
            return
        wa, mon = info.rcWork, info.rcMonitor
        b = self.border
        mmi.ptMaxPosition.x = wa.left - mon.left - b
        mmi.ptMaxPosition.y = wa.top - mon.top - b
        mmi.ptMaxSize.x = (wa.right - wa.left) + 2 * b
        mmi.ptMaxSize.y = (wa.bottom - wa.top) + 2 * b

    # --------------------------------------------------------------- geometry
    def rect(self):
        r = RECT()
        _u32.GetWindowRect(self.hwnd, ctypes.byref(r))
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def normal_rect(self):
        """Return the last non-maximized, non-minimized window rectangle."""
        if not self.is_zoomed() and not self.is_minimized() and _u32.IsWindowVisible(self.hwnd):
            self._normal = self.rect()
        return self._normal or self.rect()

    def client_rect(self):
        x, y, w, h = self.rect()
        b = self.border
        return (x + b, y + b, max(1, w - 2 * b), max(1, h - 2 * b))

    def set_rect(self, x, y, w, h):
        flags = SWP_NOZORDER | SWP_NOACTIVATE
        if x is None or y is None:
            flags |= SWP_NOMOVE
            x = y = 0
        _u32.SetWindowPos(self.hwnd, None, int(x), int(y), int(w), int(h), flags)
        self._sync_dpi()
        self._normal = self.rect()
        self.sync_placement()

    def sync_placement(self):
        if self.is_zoomed() or self.is_minimized():
            return
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        if not _u32.GetWindowPlacement(self.hwnd, ctypes.byref(wp)):
            return
        x, y, w, h = self.rect()
        wp.showCmd = SW_SHOWNORMAL
        wp.rcNormalPosition = RECT(int(x), int(y), int(x + w), int(y + h))
        _u32.SetWindowPlacement(self.hwnd, ctypes.byref(wp))
        nx, ny, nw, nh = self.rect()
        if (nx, ny, nw, nh) != (x, y, w, h):
            _u32.SetWindowPos(self.hwnd, None, int(x), int(y), int(w), int(h),
                              SWP_NOZORDER | SWP_NOACTIVATE)

    def is_zoomed(self):
        return bool(_u32.IsZoomed(self.hwnd))

    def is_minimized(self):
        return bool(_u32.IsIconic(self.hwnd))

    # --------------------------------------------------------------- commands
    def maximize(self):
        _u32.ShowWindow(self.hwnd, SW_MAXIMIZE)

    def restore(self):
        _u32.ShowWindow(self.hwnd, SW_RESTORE)

    def toggle_max(self):
        self.restore() if self.is_zoomed() else self.maximize()

    def minimize(self):
        _u32.ShowWindow(self.hwnd, SW_MINIMIZE)

    def hide(self):
        _u32.ShowWindow(self.hwnd, SW_HIDE)

    def show(self):
        _u32.ShowWindow(self.hwnd, SW_RESTORE if self.is_minimized() else SW_SHOW)
        # Flash TOPMOST -> NOTOPMOST to raise reliably without sticking on top forever.
        _u32.SetWindowPos(self.hwnd, wt.HWND(-1), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        _u32.SetWindowPos(self.hwnd, wt.HWND(-2), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        _u32.SetForegroundWindow(self.hwnd)

    def browse(self):
        _u32.ReleaseCapture()
        _u32.SendMessageW(self.hwnd, WM_NCLBUTTONDOWN, HTCAPTION, 0)

    def double_click(self):
        _u32.SendMessageW(self.hwnd, WM_NCLBUTTONDBLCLK, HTCAPTION, 0)

    def system_menu(self):
        _u32.PostMessageW(self.hwnd, WM_SYSCOMMAND, SC_KEYMENU, 0x20)

    def stop(self):
        if self.caption is not None:
            self.caption.close()
