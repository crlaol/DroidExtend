"""Windows display topology & GDI mode control (ctypes, zero dependencies)."""
from __future__ import annotations

import ctypes
import math
from ctypes import wintypes

import i18n

user32 = ctypes.WinDLL("user32", use_last_error=True)

QDC_ALL_PATHS = 0x00000001
QDC_ONLY_ACTIVE_PATHS = 0x00000002

SDC_TOPOLOGY_EXTEND = 0x00000004
SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x00000020
SDC_APPLY = 0x00000080
SDC_SAVE_TO_DATABASE = 0x00000200
SDC_ALLOW_CHANGES = 0x00000400

PATH_ACTIVE = 0x00000001
PATH_MODE_IDX_INVALID = 0xFFFFFFFF
MODE_INFO_TYPE_SOURCE = 1
PIXELFORMAT_32BPP = 4
ROTATION_IDENTITY = 1
SCALING_PREFERRED = 128

DISPLAYCONFIG_OUTPUT_TECHNOLOGY_NAMES = {
    0: "VGA", 1: "SVIDEO", 2: "COMPOSITE", 3: "COMPONENT", 4: "DVI", 5: "HDMI",
    6: "LVDS", 8: "D_JPN", 9: "SDI", 10: "DISPLAYPORT_EXTERNAL",
    11: "DISPLAYPORT_EMBEDDED", 12: "UDI_EXTERNAL", 13: "UDI_EMBEDDED",
    14: "SDTV_DONGLE", 0x80000000: "INTERNAL", 0x80000001: "FORCE_UINT",
    0xFFFFFFFF: "INDIRECT_WIRED", 0xFFFFFFFE: "INDIRECT_VIRTUAL",
    0xFFFFFFFD: "DISPLAYPORT_USB_TUNNEL",
}

GET_SOURCE_NAME = 1
GET_TARGET_NAME = 2


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    def __eq__(self, other):
        return (self.LowPart, self.HighPart) == (other.LowPart, other.HighPart)

    def __hash__(self):
        return hash((self.LowPart, self.HighPart))

    def __repr__(self):
        return f"{self.HighPart:08X}:{self.LowPart:08X}"


class RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", wintypes.UINT), ("Denominator", wintypes.UINT)]


class REGION2D(ctypes.Structure):
    _fields_ = [("cx", wintypes.UINT), ("cy", wintypes.UINT)]


class POINTL(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECTL(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class VIDEO_SIGNAL_INFO(ctypes.Structure):
    _fields_ = [
        ("pixelRate", ctypes.c_ulonglong),
        ("hSyncFreq", RATIONAL),
        ("vSyncFreq", RATIONAL),
        ("activeSize", REGION2D),
        ("totalSize", REGION2D),
        ("videoStandard", wintypes.UINT),
        ("scanLineOrdering", wintypes.UINT),
    ]


class TARGET_MODE(ctypes.Structure):
    _fields_ = [("targetVideoSignalInfo", VIDEO_SIGNAL_INFO)]


class SOURCE_MODE(ctypes.Structure):
    _fields_ = [("width", wintypes.UINT), ("height", wintypes.UINT),
                ("pixelFormat", wintypes.UINT), ("position", POINTL)]


class DESKTOP_IMAGE_INFO(ctypes.Structure):
    _fields_ = [("PathSourceSize", POINTL), ("DesktopImageRegion", RECTL),
                ("DesktopImageClip", RECTL)]


class MODE_INFO_UNION(ctypes.Union):
    _fields_ = [("targetMode", TARGET_MODE), ("sourceMode", SOURCE_MODE),
                ("desktopImageInfo", DESKTOP_IMAGE_INFO)]


class MODE_INFO(ctypes.Structure):
    _fields_ = [("infoType", wintypes.UINT), ("id", wintypes.UINT),
                ("adapterId", LUID), ("u", MODE_INFO_UNION)]


class PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [("adapterId", LUID), ("id", wintypes.UINT),
                ("modeInfoIdx", wintypes.UINT), ("statusFlags", wintypes.UINT)]


class PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID), ("id", wintypes.UINT), ("modeInfoIdx", wintypes.UINT),
        ("outputTechnology", wintypes.UINT), ("rotation", wintypes.UINT),
        ("scaling", wintypes.UINT), ("refreshRate", RATIONAL),
        ("scanLineOrdering", wintypes.UINT), ("targetAvailable", wintypes.BOOL),
        ("statusFlags", wintypes.UINT),
    ]


class PATH_INFO(ctypes.Structure):
    # DISPLAYCONFIG_PATH_INFO is 72 bytes: sourceInfo (20) + targetInfo (48) + flags (4).
    _fields_ = [("sourceInfo", PATH_SOURCE_INFO), ("targetInfo", PATH_TARGET_INFO),
                ("flags", wintypes.UINT)]


class DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [("type", wintypes.UINT), ("size", wintypes.UINT),
                ("adapterId", LUID), ("id", wintypes.UINT)]


class TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DEVICE_INFO_HEADER), ("flags", wintypes.UINT),
        ("outputTechnology", wintypes.UINT), ("edidManufactureId", wintypes.WORD),
        ("edidProductCodeId", wintypes.WORD), ("connectorInstance", wintypes.UINT),
        ("monitorFriendlyDeviceName", wintypes.WCHAR * 64),
        ("monitorDevicePath", wintypes.WCHAR * 128),
    ]


class SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", DEVICE_INFO_HEADER), ("viewGdiDeviceName", wintypes.WCHAR * 32)]


class DISPLAY_DEVICE(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
        ("dmPosition", POINTL), ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD), ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32), ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD), ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD), ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD)]


# Complete 64-bit Win32 prototypes to prevent pointer truncation on x64.
user32.GetDisplayConfigBufferSizes.argtypes = [
    wintypes.UINT, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT)]
user32.GetDisplayConfigBufferSizes.restype = ctypes.c_long
user32.QueryDisplayConfig.argtypes = [
    wintypes.UINT, ctypes.POINTER(wintypes.UINT), ctypes.c_void_p,
    ctypes.POINTER(wintypes.UINT), ctypes.c_void_p, ctypes.c_void_p]
user32.QueryDisplayConfig.restype = ctypes.c_long
user32.SetDisplayConfig.argtypes = [
    wintypes.UINT, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
user32.SetDisplayConfig.restype = ctypes.c_long
user32.DisplayConfigGetDeviceInfo.argtypes = [ctypes.c_void_p]
user32.DisplayConfigGetDeviceInfo.restype = ctypes.c_long
user32.EnumDisplayDevicesW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DISPLAY_DEVICE), wintypes.DWORD]
user32.EnumDisplayDevicesW.restype = wintypes.BOOL
user32.EnumDisplaySettingsExW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DEVMODEW), wintypes.DWORD]
user32.EnumDisplaySettingsExW.restype = wintypes.BOOL
user32.ChangeDisplaySettingsExW.argtypes = [
    wintypes.LPCWSTR, ctypes.POINTER(DEVMODEW), wintypes.HWND, wintypes.DWORD, ctypes.c_void_p]
user32.ChangeDisplaySettingsExW.restype = ctypes.c_long
if hasattr(user32, "SetProcessDpiAwarenessContext"):
    user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
user32.SetProcessDPIAware.argtypes = []
user32.SetProcessDPIAware.restype = wintypes.BOOL

ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
ENUM_REGISTRY_SETTINGS = 0xFFFFFFFE
CDS_UPDATEREGISTRY = 0x00000001
CDS_TEST = 0x00000002
CDS_GLOBAL = 0x00000008
CDS_NORESET = 0x10000000
DM_POSITION = 0x00000020
DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000

DISPLAY_DEVICE_ATTACHED_TO_DESKTOP = 0x1
DISPLAY_DEVICE_PRIMARY_DEVICE = 0x4


def _query(flags=QDC_ALL_PATHS):
    n_paths = wintypes.UINT(0)
    n_modes = wintypes.UINT(0)
    rc = user32.GetDisplayConfigBufferSizes(flags, ctypes.byref(n_paths), ctypes.byref(n_modes))
    if rc != 0:
        raise OSError(f"GetDisplayConfigBufferSizes rc={rc}")
    for _ in range(6):
        paths = (PATH_INFO * max(n_paths.value, 1))()
        modes = (MODE_INFO * max(n_modes.value, 1))()
        pn, mn = wintypes.UINT(n_paths.value), wintypes.UINT(n_modes.value)
        rc = user32.QueryDisplayConfig(flags, ctypes.byref(pn), paths,
                                       ctypes.byref(mn), modes, None)
        if rc == 0:
            return list(paths[:pn.value]), list(modes[:mn.value])
        if rc != 122:
            raise OSError(f"QueryDisplayConfig rc={rc}")
        n_paths, n_modes = pn, mn
    raise OSError("QueryDisplayConfig kept failing")


def target_name(path: PATH_INFO) -> str:
    t = TARGET_DEVICE_NAME()
    t.header.type = GET_TARGET_NAME
    t.header.size = ctypes.sizeof(t)
    t.header.adapterId = path.targetInfo.adapterId
    t.header.id = path.targetInfo.id
    if user32.DisplayConfigGetDeviceInfo(ctypes.byref(t)) == 0:
        return t.monitorFriendlyDeviceName or t.monitorDevicePath
    return ""


def source_name(path: PATH_INFO) -> str:
    s = SOURCE_DEVICE_NAME()
    s.header.type = GET_SOURCE_NAME
    s.header.size = ctypes.sizeof(s)
    s.header.adapterId = path.sourceInfo.adapterId
    s.header.id = path.sourceInfo.id
    if user32.DisplayConfigGetDeviceInfo(ctypes.byref(s)) == 0:
        return s.viewGdiDeviceName
    return ""


def tech_name(v: int) -> str:
    return DISPLAYCONFIG_OUTPUT_TECHNOLOGY_NAMES.get(v & 0xFFFFFFFF, f"tech_{v:#x}")


def describe(paths=None, modes=None):
    if paths is None:
        paths, modes = _query()
    rows = []
    for i, p in enumerate(paths):
        m = modes[p.sourceInfo.modeInfoIdx] if p.sourceInfo.modeInfoIdx < len(modes) else None
        tm = modes[p.targetInfo.modeInfoIdx] if p.targetInfo.modeInfoIdx < len(modes) else None
        rows.append({
            "idx": i,
            "active": bool(p.flags & PATH_ACTIVE),
            "source": source_name(p),
            "target": target_name(p),
            "tech": tech_name(p.targetInfo.outputTechnology),
            "available": bool(p.targetInfo.targetAvailable),
            "target_id": p.targetInfo.id,
            "adapter": repr(p.targetInfo.adapterId),
            "size": (m.u.sourceMode.width, m.u.sourceMode.height) if m else None,
            "hz": (tm.u.targetMode.targetVideoSignalInfo.vSyncFreq.Numerator /
                   max(tm.u.targetMode.targetVideoSignalInfo.vSyncFreq.Denominator, 1)) if tm else None,
            "adapterId": p.targetInfo.adapterId,
        })
    return rows


def active_paths(paths=None):
    if paths is None:
        paths, _ = _query()
    return [p for p in paths if p.flags & PATH_ACTIVE]


def enum_adapters():
    """Every display adapter Windows knows about, active or not."""
    out = []
    i = 0
    while True:
        d = DISPLAY_DEVICE()
        d.cb = ctypes.sizeof(d)
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(d), 0):
            break
        mon = []
        j = 0
        while True:
            m = DISPLAY_DEVICE()
            m.cb = ctypes.sizeof(m)
            if not user32.EnumDisplayDevicesW(d.DeviceName, j, ctypes.byref(m), 0):
                break
            mon.append({"name": m.DeviceName, "desc": m.DeviceString, "id": m.DeviceID})
            j += 1
        out.append({"name": d.DeviceName, "desc": d.DeviceString,
                    "flags": d.StateFlags, "id": d.DeviceID,
                    "attached": bool(d.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP),
                    "primary": bool(d.StateFlags & DISPLAY_DEVICE_PRIMARY_DEVICE),
                    "modes": mon})
        i += 1
    return out


def _devname(x):
    if isinstance(x, dict):
        return x.get("name") or x.get("device")
    if isinstance(x, (list, tuple)):
        return _devname(x[0]) if x else None
    return x


def current_mode(device_name):
    device_name = _devname(device_name)
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(dm)
    if not user32.EnumDisplaySettingsExW(device_name, ENUM_CURRENT_SETTINGS,
                                         ctypes.byref(dm), 0):
        return None
    return {"width": dm.dmPelsWidth, "height": dm.dmPelsHeight,
            "hz": dm.dmDisplayFrequency, "x": dm.dmPosition.x, "y": dm.dmPosition.y,
            "bpp": dm.dmBitsPerPel}


def available_modes(device_name):
    """Every (width, height, hz) the display reports."""
    device_name = _devname(device_name)
    modes = set()
    i = 0
    while True:
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        if not user32.EnumDisplaySettingsExW(device_name, i, ctypes.byref(dm), 0):
            break
        modes.add((dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency))
        i += 1
    return sorted(modes, key=lambda t: (-t[0] * t[1], -t[2]))


def _pick_mode(modes, width, height, hz, area_first=False):
    """Shared mode picker: exact size always wins; else aspect-first or area-first."""
    if not modes:
        return None
    sizes = sorted({(m[0], m[1]) for m in modes})
    want = (int(width), int(height))
    exact = want in sizes
    if exact:
        size = want
    else:
        want_aspect = want[0] / float(want[1] or 1)
        want_area = float(want[0] * want[1]) or 1.0
        if area_first:
            size = min(sizes, key=lambda s: (
                abs(math.log((float(s[0] * s[1]) or 1.0) / want_area)),
                abs(s[0] / float(s[1] or 1) - want_aspect)))
        else:
            size = min(sizes, key=lambda s: (
                abs(s[0] / float(s[1] or 1) - want_aspect),
                abs(s[0] * s[1] - want[0] * want[1])))
    rates = [m[2] for m in modes if (m[0], m[1]) == size]
    rate = min(rates, key=lambda r: abs(r - int(hz or 0))) if rates else 0
    return (size[0], size[1], rate, exact)


def best_mode(device_name, width, height, hz=60):
    """Advertised mode best matching wanted size -> (w, h, hz, exact) or None."""
    return _pick_mode(available_modes(device_name), width, height, hz, area_first=False)


def desktop_rect(device_name):
    """Display rectangle in physical desktop coordinates."""
    m = current_mode(device_name)
    if not m:
        return None
    return {"left": m["x"], "top": m["y"],
            "right": m["x"] + m["width"], "bottom": m["y"] + m["height"],
            "width": m["width"], "height": m["height"], "hz": m["hz"]}


def _blank_mode():
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(dm)
    return dm


def _base_mode(device_name):
    for flag in (ENUM_CURRENT_SETTINGS, ENUM_REGISTRY_SETTINGS):
        dm = _blank_mode()
        if user32.EnumDisplaySettingsExW(device_name, flag, ctypes.byref(dm), 0):
            return dm
    raise OSError("EnumDisplaySettingsEx failed for %s" % device_name)


def set_mode(device_name, width, height, hz=0, x=None, y=None, apply_=True):
    device_name = _devname(device_name)
    dm = _base_mode(device_name)
    dm.dmPelsWidth = width
    dm.dmPelsHeight = height
    dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT
    if hz:
        dm.dmDisplayFrequency = hz
        dm.dmFields |= DM_DISPLAYFREQUENCY
    if x is not None and y is not None:
        dm.dmPosition.x = x
        dm.dmPosition.y = y
        dm.dmFields |= DM_POSITION
    flags = (CDS_UPDATEREGISTRY | CDS_GLOBAL) if apply_ else CDS_TEST
    return user32.ChangeDisplaySettingsExW(device_name, ctypes.byref(dm), None, flags, None)


def _copy_path(path):
    out = PATH_INFO()
    ctypes.memmove(ctypes.byref(out), ctypes.byref(path), ctypes.sizeof(PATH_INFO))
    return out


def _target_key(path):
    adp = path.targetInfo.adapterId
    return (int(adp.HighPart), int(adp.LowPart), int(path.targetInfo.id))


def active_target_keys(exclude_vdd=True):
    """Snapshot {(adapterHigh, adapterLow, targetId)} of currently active displays."""
    try:
        paths, _ = _query(QDC_ONLY_ACTIVE_PATHS)
    except OSError:
        return None
    ours = set()
    if exclude_vdd:
        try:
            ours = {a["name"].lower() for a in enum_adapters() if is_our_display(a)}
        except Exception:
            ours = set()
    keys = {
        _target_key(p)
        for p in paths
        if (p.flags & PATH_ACTIVE)
        and (not ours or source_name(p).lower() not in ours)
    }
    return keys or None


def unexpected_active_targets(keep_targets, allow_device=None):
    """Return active paths that were NOT in keep_targets and are not allow_device."""
    if not keep_targets:
        return []
    try:
        paths, _ = _query(QDC_ONLY_ACTIVE_PATHS)
    except OSError:
        return []
    allow = (allow_device or "").lower()
    active = [p for p in paths if (p.flags & PATH_ACTIVE)]
    kept = [
        p for p in active
        if _target_key(p) in keep_targets or (allow and source_name(p).lower() == allow)
    ]
    if not kept:
        return []
    return [p for p in active if p not in kept]


def prune_unexpected(keep_targets, allow_device=None):
    """Turn off displays that Windows PnP auto-woke when enabling MttVDD."""
    if not keep_targets:
        return []
    try:
        paths, modes = _query(QDC_ONLY_ACTIVE_PATHS)
    except OSError:
        return []
    allow = (allow_device or "").lower()
    active = [p for p in paths if (p.flags & PATH_ACTIVE)]
    keep = [
        p for p in active
        if _target_key(p) in keep_targets or (allow and source_name(p).lower() == allow)
    ]
    dropped = [p for p in active if p not in keep]
    if not dropped or not keep:
        return []

    flags_save = (SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES
                  | SDC_APPLY | SDC_SAVE_TO_DATABASE)
    flags_nosave = SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES | SDC_APPLY
    parr = (PATH_INFO * len(keep))(*keep)
    if modes:
        marr = (MODE_INFO * len(modes))(*modes)
        rc = user32.SetDisplayConfig(len(keep), parr, len(modes), marr, flags_save)
    else:
        rc = user32.SetDisplayConfig(len(keep), parr, 0, None, flags_save)
    if rc != 0:
        solved = []
        for p in keep:
            cp = _copy_path(p)
            cp.sourceInfo.modeInfoIdx = PATH_MODE_IDX_INVALID
            cp.targetInfo.modeInfoIdx = PATH_MODE_IDX_INVALID
            solved.append(cp)
        parr2 = (PATH_INFO * len(solved))(*solved)
        rc = user32.SetDisplayConfig(len(solved), parr2, 0, None, flags_save)
        if rc == 87:
            rc = user32.SetDisplayConfig(len(solved), parr2, 0, None, flags_nosave)
    if rc != 0:
        return []
    return [target_name(p) or source_name(p) or str(p.targetInfo.id) for p in dropped]


def _find_ccd_candidate(paths, device_name, keep_targets=None):
    """Return (kept_active, target_path, already_active, has_unwanted) for one target display."""
    want = (device_name or "").lower()
    all_active = [p for p in paths if (p.flags & PATH_ACTIVE)]
    existing = next((p for p in all_active if source_name(p).lower() == want), None)
    others = [p for p in all_active if p is not existing]

    if keep_targets:
        filtered = [p for p in others if _target_key(p) in keep_targets]
        kept_active = filtered if filtered else others
    else:
        kept_active = others
    has_unwanted = len(kept_active) < len(others)

    if existing is not None:
        return kept_active, existing, True, has_unwanted

    active_targets = {_target_key(p) for p in kept_active}
    active_sources = {(p.sourceInfo.adapterId, p.sourceInfo.id) for p in kept_active}
    avail = [
        p for p in paths
        if not (p.flags & PATH_ACTIVE)
        and p.targetInfo.targetAvailable
        and _target_key(p) not in active_targets
        and (p.sourceInfo.adapterId, p.sourceInfo.id) not in active_sources
    ]

    direct = [p for p in avail if source_name(p).lower() == want]
    if direct:
        def _rank(p):
            tn = target_name(p).lower()
            is_mtt = ("mtt1337" in tn) or ("mttvdd" in tn)
            tech = p.targetInfo.outputTechnology & 0xFFFFFFFF
            is_idd = tech in (0xFFFFFFFF, 0xFFFFFFFE)
            return (0 if is_mtt else 1, 0 if is_idd else 1)
        direct.sort(key=_rank)
        return kept_active, direct[0], False, has_unwanted

    # Fallback only for our MttVDD adapter if viewGdiDeviceName is unset while inactive.
    try:
        ours = any(a["name"].lower() == want and is_our_display(a) for a in enum_adapters())
    except Exception:
        ours = False
    if ours:
        for p in avail:
            tn = target_name(p).lower()
            if "mtt1337" in tn or "mttvdd" in tn:
                return kept_active, p, False, has_unwanted

    return kept_active, None, False, has_unwanted


def _right_edge(modes, active_paths=None):
    right = None
    if active_paths:
        src_idxs = {
            p.sourceInfo.modeInfoIdx for p in active_paths
            if p.sourceInfo.modeInfoIdx < len(modes)
        }
        scan = [modes[i] for i in src_idxs]
    else:
        scan = modes
    for m in scan:
        if m.infoType == MODE_INFO_TYPE_SOURCE:
            sm = m.u.sourceMode
            if sm.width > 0 and sm.height > 0:
                r = int(sm.position.x) + int(sm.width)
                right = r if right is None else max(right, r)
    if right is not None:
        return right
    b = desktop_bounds()
    return int(b["right"]) if b else 0


def _attach_ccd(device_name, prefer=None, keep_targets=None):
    """Surgically activate one display via SetDisplayConfig without waking/keeping off monitors."""
    try:
        paths, modes = _query(QDC_ALL_PATHS)
    except OSError:
        return None

    kept_active, cand, already, has_unwanted = _find_ccd_candidate(
        paths, device_name, keep_targets=keep_targets)
    if already and not has_unwanted:
        return 0
    if cand is None:
        return None

    flags_save = (SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES
                  | SDC_APPLY | SDC_SAVE_TO_DATABASE)
    flags_nosave = SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES | SDC_APPLY

    if already:
        # Target display is already active, but Windows PnP woke an extra monitor (e.g. off laptop panel).
        supplied = kept_active + [cand]
        parr = (PATH_INFO * len(supplied))(*supplied)
        if modes:
            marr = (MODE_INFO * len(modes))(*modes)
            rc = user32.SetDisplayConfig(len(supplied), parr, len(modes), marr, flags_save)
        else:
            rc = user32.SetDisplayConfig(len(supplied), parr, 0, None, flags_save)
        if rc == 0:
            return 0
        solved = []
        for p in supplied:
            cp = _copy_path(p)
            cp.sourceInfo.modeInfoIdx = PATH_MODE_IDX_INVALID
            cp.targetInfo.modeInfoIdx = PATH_MODE_IDX_INVALID
            solved.append(cp)
        parr3 = (PATH_INFO * len(solved))(*solved)
        rc = user32.SetDisplayConfig(len(solved), parr3, 0, None, flags_save)
        if rc == 87:
            rc = user32.SetDisplayConfig(len(solved), parr3, 0, None, flags_nosave)
        return rc

    p_new = _copy_path(cand)
    p_new.flags |= PATH_ACTIVE
    p_new.sourceInfo.modeInfoIdx = PATH_MODE_IDX_INVALID
    p_new.targetInfo.modeInfoIdx = PATH_MODE_IDX_INVALID
    p_new.targetInfo.refreshRate = RATIONAL(0, 0)
    p_new.targetInfo.scanLineOrdering = 0
    if not p_new.targetInfo.rotation:
        p_new.targetInfo.rotation = ROTATION_IDENTITY
    if not p_new.targetInfo.scaling:
        p_new.targetInfo.scaling = SCALING_PREFERRED

    # Pass 1: preserve kept active monitors' exact modes; let CCD solve p_new and drop unwanted monitors.
    supplied = kept_active + [p_new]
    parr = (PATH_INFO * len(supplied))(*supplied)
    if modes:
        marr = (MODE_INFO * len(modes))(*modes)
        rc = user32.SetDisplayConfig(len(supplied), parr, len(modes), marr, flags_save)
    else:
        rc = user32.SetDisplayConfig(len(supplied), parr, 0, None, flags_save)
    if rc == 0:
        return 0

    # Pass 2: supply an explicit non-overlapping SOURCE_MODE for p_new alongside kept active modes.
    if modes:
        w, h = 1920, 1080
        adv = available_modes(device_name)
        if adv:
            if prefer is not None:
                pick = _pick_mode(adv, prefer[0], prefer[1],
                                  prefer[2] if len(prefer) > 2 else 0, area_first=True)
            else:
                pick = _pick_mode(adv, w, h, 60, area_first=True)
            if pick:
                w, h = int(pick[0]), int(pick[1])
        elif prefer is not None:
            w, h = int(prefer[0]), int(prefer[1])

        sm = MODE_INFO()
        sm.infoType = MODE_INFO_TYPE_SOURCE
        sm.id = p_new.sourceInfo.id
        sm.adapterId = p_new.sourceInfo.adapterId
        sm.u.sourceMode.width = w
        sm.u.sourceMode.height = h
        sm.u.sourceMode.pixelFormat = PIXELFORMAT_32BPP
        sm.u.sourceMode.position = POINTL(_right_edge(modes, kept_active), 0)

        p2 = _copy_path(p_new)
        p2.sourceInfo.modeInfoIdx = len(modes)
        p2.targetInfo.modeInfoIdx = PATH_MODE_IDX_INVALID
        modes2 = list(modes) + [sm]
        parr2 = (PATH_INFO * len(supplied))(*(kept_active + [p2]))
        marr2 = (MODE_INFO * len(modes2))(*modes2)
        rc = user32.SetDisplayConfig(len(supplied), parr2, len(modes2), marr2, flags_save)
        if rc == 0:
            return 0

    # Pass 3: let CCD solve modes for ONLY the supplied paths (never wakes other off displays).
    solved = []
    for p in supplied:
        cp = _copy_path(p)
        cp.sourceInfo.modeInfoIdx = PATH_MODE_IDX_INVALID
        cp.targetInfo.modeInfoIdx = PATH_MODE_IDX_INVALID
        solved.append(cp)
    parr3 = (PATH_INFO * len(solved))(*solved)
    rc = user32.SetDisplayConfig(len(solved), parr3, 0, None, flags_save)
    if rc == 87:
        for cp in solved:
            cp.targetInfo.refreshRate = RATIONAL(0, 0)
            cp.targetInfo.scanLineOrdering = 0
        parr3 = (PATH_INFO * len(solved))(*solved)
        rc = user32.SetDisplayConfig(len(solved), parr3, 0, None, flags_save)
        if rc == 87:
            rc = user32.SetDisplayConfig(len(solved), parr3, 0, None, flags_nosave)
    return rc


def _attach_gdi(device_name, prefer=None):
    """Legacy GDI fallback: attach one specific display without touching others."""
    dm = _base_mode(device_name)
    dm.dmFields = DM_POSITION | DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
    b = desktop_bounds()
    if b:
        dm.dmPosition.x = int(b["right"])
        dm.dmPosition.y = 0
    modes = available_modes(device_name)
    if modes:
        if prefer is not None:
            pick = _pick_mode(modes, prefer[0], prefer[1],
                              prefer[2] if len(prefer) > 2 else 0, area_first=True)
        else:
            pick = _pick_mode(modes, dm.dmPelsWidth, dm.dmPelsHeight,
                              dm.dmDisplayFrequency, area_first=True)
        if pick:
            dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency = pick[:3]
    rc = user32.ChangeDisplaySettingsExW(device_name, ctypes.byref(dm), None,
                                         CDS_UPDATEREGISTRY | CDS_NORESET, None)
    if rc == 0:
        rc = user32.ChangeDisplaySettingsExW(None, None, None, 0, None)
    return rc


def attach(device_name, enable=True, prefer=None, keep_targets=None):
    """Activate one display using surgical CCD config without waking/keeping other off monitors."""
    device_name = _devname(device_name)
    if not enable:
        return 0 if detach(device_name) else -1
    ccd_rc = _attach_ccd(device_name, prefer=prefer, keep_targets=keep_targets)
    if ccd_rc == 0:
        return 0
    try:
        gdi_rc = _attach_gdi(device_name, prefer=prefer)
    except OSError:
        return ccd_rc if ccd_rc is not None else -1
    if gdi_rc == 0:
        if keep_targets:
            prune_unexpected(keep_targets, allow_device=device_name)
        return 0
    return ccd_rc if ccd_rc is not None else gdi_rc


def detach(device_name):
    """Remove one display from the active desktop via SetDisplayConfig."""
    paths, modes = _query(QDC_ONLY_ACTIVE_PATHS)
    keep = [p for p in paths if source_name(p) != device_name]
    if len(keep) == len(paths):
        return True
    if not keep:
        raise RuntimeError(i18n.t("不能把最后一块屏幕也关掉",
                                  "The last remaining screen cannot be turned off"))
    parr = (PATH_INFO * len(keep))(*keep)
    flags = (SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_APPLY | SDC_ALLOW_CHANGES
             | SDC_SAVE_TO_DATABASE)
    if modes:
        marr = (MODE_INFO * len(modes))(*modes)
        rc = user32.SetDisplayConfig(len(keep), parr, len(modes), marr, flags)
    else:
        rc = user32.SetDisplayConfig(len(keep), parr, 0, None, flags)
    return rc == 0


def extend_topology():
    return user32.SetDisplayConfig(0, None, 0, None, SDC_TOPOLOGY_EXTEND | SDC_APPLY)


# Unified single source of truth for classifying our MttVDD vs third-party IDDs.
FOREIGN_IDD = ("gameviewer", "netease", "uu remote", "oray", "todesk",
               "rustdesk", "sunshine", "apollo", "parsec", "spacedesk",
               "mumu", "usbmmidd")
OUR_IDD = ("mttvdd", "mtt virtual display")


def is_foreign_display(adapter):
    blob = (adapter["id"] + " " + adapter["desc"]).lower()
    return any(h in blob for h in FOREIGN_IDD)


def is_our_display(adapter):
    """True when adapter is our MTT Virtual Display Driver (adapter ID or MTT1337 monitor)."""
    if is_foreign_display(adapter):
        return False
    blob = (adapter["id"] + " " + adapter["desc"]).lower()
    if any(h in blob for h in OUR_IDD):
        return True
    mons = " ".join(m["id"] + " " + m["desc"] for m in adapter.get("modes") or ()).lower()
    if "mtt1337" in mons:
        return True
    return "virtual display driver" in blob and bool(adapter.get("modes"))


def active_virtual_displays(adapters=None):
    """Ours-only: MttVDD displays currently switched on."""
    adapters = enum_adapters() if adapters is None else adapters
    ours = {a["name"] for a in adapters if is_our_display(a)}
    return [m for m in live_monitors(adapters) if m["name"] in ours]


def cleanup_orphans(log=None):
    """Detach orphaned MttVDD screens that are left on with no active stream."""
    adapters = enum_adapters()
    mons = live_monitors(adapters)
    ours = {a["name"] for a in adapters if is_our_display(a)}
    targets = [m for m in mons if m["name"] in ours and not m["primary"]]
    if len(targets) >= len(mons):
        return []
    gone = []
    for m in targets:
        try:
            if detach(m["name"]):
                gone.append(m["name"])
                if log:
                    log("已关闭残留的虚拟屏 %s" % m["name"])
        except Exception as e:
            if log:
                log("关闭 %s 失败: %s" % (m["name"], e))
    return gone


def set_dpi_aware():
    """Enable Per-Monitor-V2 DPI awareness so physical pixels are reported."""
    try:
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return "per-monitor-v2"
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore")
        if shcore.SetProcessDpiAwareness(2) == 0:
            return "per-monitor"
    except Exception:
        pass
    try:
        if user32.SetProcessDPIAware():
            return "system"
    except Exception:
        pass
    return "none"


def live_monitors(adapters=None):
    """Every display currently attached to the desktop, with its rect."""
    adapters = enum_adapters() if adapters is None else adapters
    rows = []
    for a in adapters:
        if not a["attached"]:
            continue
        rect = desktop_rect(a["name"])
        if not rect:
            continue
        rect.update({"name": a["name"], "desc": a["desc"], "id": a["id"],
                     "primary": a["primary"],
                     "monitor": a["modes"][0]["desc"] if a["modes"] else ""})
        rows.append(rect)
    rows.sort(key=lambda r: (r["left"], r["top"]))
    return rows


def desktop_bounds():
    mons = live_monitors()
    if not mons:
        return None
    return {"left": min(m["left"] for m in mons),
            "top": min(m["top"] for m in mons),
            "right": max(m["right"] for m in mons),
            "bottom": max(m["bottom"] for m in mons)}
