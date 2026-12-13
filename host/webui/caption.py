# -*- coding: utf-8 -*-
"""GDI title-bar renderer for the region carved out of the WebView host."""
import ctypes
from ctypes import wintypes as wt

_gdi = ctypes.WinDLL("gdi32")
_u32 = ctypes.WinDLL("user32", use_last_error=True)


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


_gdi.CreateSolidBrush.restype = wt.HBRUSH
_gdi.CreateSolidBrush.argtypes = [wt.COLORREF]
_gdi.CreateFontW.restype = wt.HFONT
_gdi.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
_gdi.CreateRoundRectRgn.restype = wt.HRGN
_gdi.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
_gdi.SelectObject.restype = wt.HGDIOBJ
_gdi.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
_gdi.SelectClipRgn.restype = ctypes.c_int
_gdi.SelectClipRgn.argtypes = [wt.HDC, wt.HRGN]
_gdi.DeleteObject.restype = wt.BOOL
_gdi.DeleteObject.argtypes = [wt.HGDIOBJ]
_gdi.SetBkMode.restype = ctypes.c_int
_gdi.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
_gdi.SetTextColor.restype = wt.COLORREF
_gdi.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
_gdi.TextOutW.restype = wt.BOOL
_gdi.TextOutW.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, wt.LPCWSTR, ctypes.c_int]
_gdi.GetTextExtentPoint32W.restype = wt.BOOL
_gdi.GetTextExtentPoint32W.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(SIZE)]
_u32.FillRect.restype = ctypes.c_int
_u32.FillRect.argtypes = [wt.HDC, ctypes.POINTER(RECT), wt.HBRUSH]
_u32.GetDC.restype = wt.HDC
_u32.GetDC.argtypes = [wt.HWND]
_u32.ReleaseDC.restype = ctypes.c_int
_u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]

FW_NORMAL = 400
FW_SEMIBOLD = 600
FW_BOLD = 700
CLEARTYPE = 5

DARK = {
    "bg": 0x111418, "fg": 0xE3E8EE, "dim": 0x99A3B0,
    "pill_bg": 0x272D36, "logo_bg": 0x1D4264, "logo_fg": 0xD4E4F7,
}
LIGHT = {
    "bg": 0xF6F8FB, "fg": 0x171C22, "dim": 0x535E6B,
    "pill_bg": 0xDAE3EE, "logo_bg": 0xD4E4F7, "logo_fg": 0x103252,
}


def _c(rgb):
    return ((rgb & 0xFF) << 16) | (rgb & 0xFF00) | ((rgb >> 16) & 0xFF)


class Caption:
    """Lays out and paints the MD3 title bar in device pixels."""

    def __init__(self, scale=1.0, dark=True):
        self.scale = float(scale or 1.0)
        self.dark = bool(dark)
        self.title = "DroidExtend"
        self.sub = ""
        self.ver = ""
        self._fonts = {}

    def colors(self):
        return DARK if self.dark else LIGHT

    def set_theme(self, dark):
        # Fonts are theme-independent; keep cached HFONT handles alive.
        self.dark = bool(dark)

    def set_scale(self, scale):
        s = float(scale or 1.0)
        if abs(s - self.scale) > 0.005:
            self.scale = s
            self.close()

    def set_text(self, title=None, sub=None, ver=None):
        if title is not None:
            self.title = title
        if sub is not None:
            self.sub = sub
        if ver is not None:
            self.ver = ver

    def close(self):
        for f in self._fonts.values():
            if f:
                try:
                    _gdi.DeleteObject(f)
                except Exception:
                    pass
        self._fonts.clear()

    def px(self, v):
        return int(round(v * self.scale))

    def _font(self, size_css, weight=FW_NORMAL, family="Microsoft YaHei UI"):
        key = (round(size_css, 2), weight, family)
        f = self._fonts.get(key)
        if f:
            return f
        f = _gdi.CreateFontW(-self.px(size_css), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0,
                             CLEARTYPE, 0, family)
        self._fonts[key] = f
        return f

    def _measure(self, hdc, s, font):
        old = _gdi.SelectObject(hdc, font)
        sz = SIZE()
        _gdi.GetTextExtentPoint32W(hdc, s, len(s), ctypes.byref(sz))
        _gdi.SelectObject(hdc, old)
        return sz

    def _text(self, hdc, s, font, color, x, y=None, cap=None, sz=None):
        old = _gdi.SelectObject(hdc, font)
        _gdi.SetBkMode(hdc, 1)
        _gdi.SetTextColor(hdc, _c(color))
        if sz is None:
            sz = SIZE()
            _gdi.GetTextExtentPoint32W(hdc, s, len(s), ctypes.byref(sz))
        if y is None:
            y = max(0, (cap - sz.cy) // 2)
        _gdi.TextOutW(hdc, x, y, s, len(s))
        _gdi.SelectObject(hdc, old)
        return sz

    def _fill(self, hdc, l, t, r, b, color):
        br = _gdi.CreateSolidBrush(_c(color))
        if not br:
            return
        try:
            rc = RECT(l, t, r, b)
            _u32.FillRect(hdc, ctypes.byref(rc), br)
        finally:
            _gdi.DeleteObject(br)

    def _fill_round(self, hdc, x, y, w, h, rx, ry, color):
        rgn = _gdi.CreateRoundRectRgn(x, y, x + w + 1, y + h + 1, rx, ry)
        if not rgn:
            return
        try:
            _gdi.SelectClipRgn(hdc, rgn)
            self._fill(hdc, x, y, x + w, y + h, color)
            _gdi.SelectClipRgn(hdc, None)
        finally:
            _gdi.DeleteObject(rgn)

    def paint(self, hwnd, width):
        c = self.colors()
        cap = self.px(44)
        h = hwnd if isinstance(hwnd, int) else int(getattr(hwnd, "value", 0) or 0)
        hdc = _u32.GetDC(wt.HWND(h))
        if not hdc:
            return
        try:
            self._fill(hdc, 0, 0, width, cap, c["bg"])
            x = self.px(18)

            # MD3 tonal logo badge
            side = self.px(22)
            radius = self.px(7) * 2
            ty = max(0, (cap - side) // 2)
            self._fill_round(hdc, x, ty, side, side, radius, radius, c["logo_bg"])
            f_logo = self._font(12, FW_BOLD)
            sz = self._measure(hdc, "D", f_logo)
            self._text(hdc, "D", f_logo, c["logo_fg"],
                       x + (side - sz.cx) // 2, ty + (side - sz.cy) // 2, sz=sz)
            x += side + self.px(8)

            f_ttl = self._font(13.5, FW_SEMIBOLD)
            sz = self._text(hdc, self.title, f_ttl, c["fg"], x, cap=cap)
            x += sz.cx + self.px(8)

            if self.sub:
                f_sub = self._font(12)
                sz = self._text(hdc, self.sub, f_sub, c["dim"], x, cap=cap)
                x += sz.cx + self.px(8)

            if self.ver:
                x += self.px(2)
                f_ver = self._font(11)
                sz = self._measure(hdc, self.ver, f_ver)
                padx, pady = self.px(9), self.px(2)
                pw, ph = sz.cx + 2 * padx, sz.cy + 2 * pady + self.px(1)
                py = max(0, (cap - ph) // 2)
                self._fill_round(hdc, x, py, pw, ph, ph, ph, c["pill_bg"])
                self._text(hdc, self.ver, f_ver, c["dim"], x + padx, py + pady, sz=sz)
        finally:
            _u32.ReleaseDC(wt.HWND(h), hdc)
