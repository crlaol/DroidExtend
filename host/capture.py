"""Screen capture -> encoded access units (DroidCapture native / ffmpeg ddagrab / gdigrab)."""
from concurrent.futures import ThreadPoolExecutor
import os
import re
import subprocess
import threading
import time

import i18n
import paths
from _accel import ACCEL as _ACCEL
from clock import now_us
from paths import ffmpeg_exe, popen

CODEC_H264 = "avc"
CODEC_HEVC = "hevc"
CODEC_AV1 = "av01"


def _enc(label, kind, codec, hw):
    return {"label": label, "kind": kind, "codec": codec, "hw": hw}


ENCODERS = {
    "h264_nvenc": _enc("NVIDIA NVENC · H.264", "nvenc", CODEC_H264, True),
    "hevc_nvenc": _enc("NVIDIA NVENC · HEVC", "nvenc", CODEC_HEVC, True),
    "av1_nvenc":  _enc("NVIDIA NVENC · AV1", "nvenc", CODEC_AV1, True),
    "h264_amf":   _enc("AMD AMF · H.264", "amf", CODEC_H264, True),
    "hevc_amf":   _enc("AMD AMF · HEVC", "amf", CODEC_HEVC, True),
    "av1_amf":    _enc("AMD AMF · AV1", "amf", CODEC_AV1, True),
    "h264_qsv":   _enc("Intel QSV · H.264", "qsv", CODEC_H264, True),
    "hevc_qsv":   _enc("Intel QSV · HEVC", "qsv", CODEC_HEVC, True),
    "av1_qsv":    _enc("Intel QSV · AV1", "qsv", CODEC_AV1, True),
    "libx264":    _enc("CPU x264", "x264", CODEC_H264, False),
    "libx265":    _enc("CPU x265", "x265", CODEC_HEVC, False),
    "libsvtav1":  _enc("CPU SVT-AV1", "svtav1", CODEC_AV1, False),
}

AUTO_ORDER = (
    "h264_nvenc", "hevc_nvenc", "av1_nvenc",
    "h264_qsv", "hevc_qsv", "av1_qsv",
    "h264_amf", "hevc_amf", "av1_amf",
    "libx264", "libx265", "libsvtav1",
)

NVENC_PRESETS = ["p1", "p2", "p3", "p4", "p5", "p6", "p7"]
X264_PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium"]
X265_PRESETS = X264_PRESETS

_BUILT_CACHE = {}          # ffmpeg path -> set of encoder names
_AVAIL_LOCK = threading.Lock()
_AVAILABLE = None


def codec_of(encoder):
    return ENCODERS.get(encoder, ENCODERS["libx264"])["codec"]


def encoder_label(encoder):
    if encoder == "libx264":
        return i18n.t("CPU x264（兼容性最好）", "CPU x264 (best compatibility)")
    return ENCODERS.get(encoder, {}).get("label", encoder)


def list_hardware_encoders(ffmpeg=None, refresh=False):
    """Encoders compiled into this ffmpeg build (cached per binary path)."""
    ff = ffmpeg or ffmpeg_exe()
    if not ff:
        return set()
    with _AVAIL_LOCK:
        if not refresh and ff in _BUILT_CACHE:
            return set(_BUILT_CACHE[ff])
    try:
        out = subprocess.run(
            [ff, "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return set()
    have = {name for name in ENCODERS if re.search(r"\b%s\b" % re.escape(name), out)}
    with _AVAIL_LOCK:
        _BUILT_CACHE[ff] = frozenset(have)
    return have


def probe_encoder(name, ffmpeg=None, timeout=20):
    """Encode a single 320x240 test frame to verify the encoder truly initializes."""
    ff = ffmpeg or ffmpeg_exe()
    if not ff or name not in ENCODERS:
        return False
    cfg = {"encoder": name, "fps": 30, "bitrate_mbps": 2, "quality": 30,
           "rate_control": "vbr", "draw_mouse": True, "gop": 30}
    try:
        cmd = Capture(cfg, {"left": 0, "top": 0, "width": 320, "height": 240}).command("gdigrab")
        cut = cmd.index("-c:v")
    except Exception:
        return False
    test = ([ff, "-hide_banner", "-loglevel", "error", "-nostats",
             "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30",
             "-frames:v", "1"] + cmd[cut:])
    try:
        p = subprocess.run(
            test, capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return False
    return p.returncode == 0 and len(p.stdout or b"") > 0


def available_encoders(ffmpeg=None, refresh=False, log=None):
    """Every encoder that genuinely works on this machine (parallel-probed, cached)."""
    global _AVAILABLE
    with _AVAIL_LOCK:
        if _AVAILABLE is not None and not refresh:
            return set(_AVAILABLE)

    built = list_hardware_encoders(ffmpeg, refresh=refresh)
    candidates = [name for name in AUTO_ORDER if name in built]
    ok = set()
    if candidates:
        with ThreadPoolExecutor(max_workers=min(4, len(candidates)),
                                thread_name_prefix="enc-probe") as pool:
            results = list(pool.map(lambda n: (n, probe_encoder(n, ffmpeg)), candidates))
        for name, works in results:
            if works:
                ok.add(name)
            elif log:
                log("编码器不可用，已排除 / encoder unusable: " + name)

    with _AVAIL_LOCK:
        _AVAILABLE = frozenset(ok)
        return set(_AVAILABLE)


# ---------------------------------------------------------------------------
# DDAGrab output discovery
# ---------------------------------------------------------------------------

_DDA_OUTPUTS = None
_DDA_ERRORS = {}
_DDA_ADAPTERS = {}
_THUMB = 16
_THUMB_MAX_DIFF = 12.0
_THUMB_MARGIN = 4.0
_THUMB_FPS = 30
_MAX_ADAPTERS = 4
_MAX_OUTPUTS = 5
_ADAPTER_RE = re.compile(r"Using device ([0-9a-fA-F]{4}:[0-9a-fA-F]{4}) \((.*)$", re.M)


def _dda_reason(stderr):
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    for ln in lines:
        if "ddagrab" in ln and ("ailed" in ln or "rror" in ln or "not" in ln):
            return ln[:160]
    for ln in lines:
        if "iled" in ln or "rror" in ln:
            return ln[:160]
    return lines[-1][:160] if lines else ""


def _adapter_of(stderr):
    m = _ADAPTER_RE.search(stderr or "")
    if not m:
        return None
    name = m.group(2)
    k = name.rfind(")")
    if k >= 0:
        name = name[:k]
    return m.group(1).lower(), name.strip()


def _gpu_probe(ff, adapter, idx, timeout):
    cmd = [ff, "-hide_banner", "-loglevel", "verbose", "-nostdin",
           "-init_hw_device", "d3d11va=gpu:%d" % adapter,
           "-filter_hw_device", "gpu",
           "-f", "lavfi", "-i",
           "ddagrab=output_idx=%d:framerate=30:draw_mouse=0" % idx,
           "-vf", "hwdownload,format=bgra,showinfo",
           "-frames:v", "1", "-f", "null", "-"]
    return subprocess.run(
        cmd, capture_output=True, timeout=timeout,
        encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def detect_ddagrab_outputs(ffmpeg=None, limit=None, timeout=25):
    """Return [(adapter, output_idx, width, height)] for every DXGI output."""
    global _DDA_ERRORS, _DDA_ADAPTERS
    ff = ffmpeg or ffmpeg_exe()
    if not ff:
        return []
    _DDA_ERRORS = {}
    _DDA_ADAPTERS = {}
    limit = limit or _MAX_OUTPUTS

    def run(pairs):
        if not pairs:
            return {}
        out = {}

        def one(pair):
            try:
                return pair, _gpu_probe(ff, pair[0], pair[1], timeout)
            except Exception:
                return pair, None

        with ThreadPoolExecutor(max_workers=min(4, len(pairs)),
                                thread_name_prefix="dda-probe") as pool:
            for pair, p in pool.map(one, pairs):
                if p is not None:
                    out[pair] = p
        return out

    first = run([(a, 0) for a in range(_MAX_ADAPTERS)])
    alive = []
    seen = {}
    for adapter in range(_MAX_ADAPTERS):
        p = first.get((adapter, 0))
        if p is None:
            break
        who = _adapter_of(p.stderr)
        if not who or who[0] in seen:
            break
        seen[who[0]] = adapter
        _DDA_ADAPTERS[adapter] = who[1]
        alive.append(adapter)

    later = run([(a, i) for a in alive for i in range(1, limit)])
    found = []
    for adapter in alive:
        misses = 0
        for idx in range(limit):
            p = first.get((adapter, 0)) if idx == 0 else later.get((adapter, idx))
            if p is None:
                break
            if p.returncode != 0:
                _DDA_ERRORS[(adapter, idx)] = _dda_reason(p.stderr)
                misses += 1
                if misses >= 3:
                    break
                continue
            misses = 0
            m = re.search(r"s:(\d+)x(\d+)", p.stderr or "")
            if not m:
                break
            found.append((adapter, idx, int(m.group(1)), int(m.group(2))))
    return found


def _norm_gpu(name):
    n = (name or "").lower()
    for junk in ("(tm)", "(r)", "\u00ae", "\u2122", "graphics", "inc.", "corp."):
        n = n.replace(junk, " ")
    return " ".join(n.split())


def _label(adapter, idx):
    return "#%d" % idx if adapter == 0 else "显卡%d 的 #%d" % (adapter, idx)


def describe_outputs(outs=None):
    outs = ddagrab_outputs() if outs is None else outs
    if not outs:
        if not _DDA_ADAPTERS:
            return "无"
        return "、".join('显卡%d "%s"' % (a, n) for a, n in sorted(_DDA_ADAPTERS.items()))
    order = []
    for adapter, _, _, _ in outs:
        if adapter not in order:
            order.append(adapter)
    parts = []
    for adapter in order:
        items = ["#%d=%dx%d" % (i, w, h) for a, i, w, h in outs if a == adapter]
        name = _DDA_ADAPTERS.get(adapter)
        head = "显卡%d" % adapter + (' "%s"' % name if name else "")
        parts.append(head + " " + ", ".join(items))
    return " | ".join(parts)


def ddagrab_adapter_names():
    return dict(_DDA_ADAPTERS)


def ddagrab_outputs(ffmpeg=None, refresh=False):
    global _DDA_OUTPUTS
    if _DDA_OUTPUTS is None or refresh:
        _DDA_OUTPUTS = detect_ddagrab_outputs(ffmpeg)
    return _DDA_OUTPUTS


def ddagrab_errors():
    return dict(_DDA_ERRORS)


# ---------------------------------------------------------------------------
# Native DroidCapture.exe discovery
# ---------------------------------------------------------------------------

_NATIVE_OUTPUTS = None
_NATIVE_ERROR = ""
_NATIVE_RE = re.compile(
    r'out adapter=(\d+) output=(\d+) gpu="([^"]*)" device="[^"]*" '
    r'pixel=(\d+)x(\d+) pos=(-?\d+),(-?\d+) rect=[-\d,]+ attached=(\d)')


def detect_native_outputs(exe=None, timeout=20):
    global _NATIVE_ERROR
    exe = exe or paths.native_exe()
    _NATIVE_ERROR = ""
    if not exe:
        _NATIVE_ERROR = i18n.t("未找到 DroidCapture.exe", "DroidCapture.exe not found")
        return []
    p = None
    try:
        p = popen([exe, "--list"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if p is not None:
            try:
                p.kill()
                p.communicate(timeout=3)
            except Exception:
                pass
        _NATIVE_ERROR = "timeout"
        return []
    except Exception as e:
        _NATIVE_ERROR = str(e)
        return []
    text = (out or b"").decode("utf-8", "replace")
    found = []
    for line in text.splitlines():
        m = _NATIVE_RE.match(line.strip())
        if not m or m.group(8) == "0":
            continue
        found.append((int(m.group(1)), int(m.group(2)), int(m.group(4)),
                      int(m.group(5)), int(m.group(6)), int(m.group(7)), m.group(3)))
    if not found:
        tail = (err or b"").decode("utf-8", "replace").strip().splitlines()
        if tail:
            _NATIVE_ERROR = tail[-1]
    return found


def native_outputs(exe=None, refresh=False):
    global _NATIVE_OUTPUTS
    if _NATIVE_OUTPUTS is None or refresh:
        _NATIVE_OUTPUTS = detect_native_outputs(exe)
    return _NATIVE_OUTPUTS


def native_error():
    return _NATIVE_ERROR


def describe_native_outputs(outs=None):
    outs = native_outputs() if outs is None else outs
    if not outs:
        return i18n.t("无", "none")
    return " | ".join('显卡%d "%s" #%d=%dx%d@%d,%d' % (a, gpu, i, w, h, l, t)
                      for a, i, w, h, l, t, gpu in outs)


def pick_native_output(rect, outs=None):
    outs = native_outputs() if outs is None else outs
    if not outs:
        return None
    left, top = int(rect["left"]), int(rect["top"])
    w, h = int(rect["width"]), int(rect["height"])
    same = [o for o in outs if (o[2], o[3]) == (w, h)]
    exact = [o for o in same if (o[4], o[5]) == (left, top)]
    if exact:
        return exact[0][0], exact[0][1]
    if len(same) == 1:
        return same[0][0], same[0][1]
    at = [o for o in outs if (o[4], o[5]) == (left, top)]
    if len(at) == 1:
        return at[0][0], at[0][1]
    return None


def _run_thumb(cmd, size, timeout=8):
    try:
        p = subprocess.run(
            cmd, capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return None
    return p.stdout if (p.returncode == 0 and len(p.stdout or b"") == size * size) else None


def _thumb_output(adapter, idx, ff, size=_THUMB):
    return _run_thumb([
        ff, "-hide_banner", "-loglevel", "error", "-nostdin",
        "-init_hw_device", "d3d11va=gpu:%d" % adapter,
        "-filter_hw_device", "gpu",
        "-f", "lavfi", "-i",
        "ddagrab=output_idx=%d:framerate=%d:draw_mouse=0" % (idx, _THUMB_FPS),
        "-vf", r"hwdownload,format=bgra,select=gt(n\,0),scale=%d:%d,format=gray" % (size, size),
        "-frames:v", "1", "-f", "rawvideo", "-"], size)


def _thumb_desktop(rect, ff, size=_THUMB):
    return _run_thumb([
        ff, "-hide_banner", "-loglevel", "error", "-nostdin",
        "-f", "gdigrab", "-framerate", str(_THUMB_FPS), "-draw_mouse", "0",
        "-offset_x", str(int(rect["left"])),
        "-offset_y", str(int(rect["top"])),
        "-video_size", "%dx%d" % (int(rect["width"]), int(rect["height"])),
        "-i", "desktop",
        "-vf", "scale=%d:%d,format=gray" % (size, size),
        "-frames:v", "1", "-f", "rawvideo", "-"], size)


def _meandiff(a, b):
    if _ACCEL is not None:
        return _ACCEL.meandiff(a, b)
    return sum(abs(x - y) for x, y in zip(a, b)) / float(len(a))


def identify_output(rect, outs, ff, log=None):
    """Match a desktop rectangle to its (adapter, output_idx) without guessing."""
    log = log or (lambda m: None)
    w, h = int(rect["width"]), int(rect["height"])
    same = [o for o in outs if (o[2], o[3]) == (w, h)]
    if not same:
        return None
    if len(same) == 1:
        return same[0][0], same[0][1]

    want = _norm_gpu(rect.get("desc"))
    if want:
        by_gpu = [o for o in same if _norm_gpu(_DDA_ADAPTERS.get(o[0])) == want]
        if len(by_gpu) == 1:
            log("ddagrab: 这块屏在 %s（显示器报告的显卡名对上了）"
                % _label(by_gpu[0][0], by_gpu[0][1]))
            return by_gpu[0][0], by_gpu[0][1]
        if by_gpu:
            same = by_gpu
            log("ddagrab: 同一张显卡上有 %d 个同尺寸输出，按画面比对" % len(same))
    else:
        log("ddagrab: 显示器没报告显卡名，按画面比对（待选 %d 个）" % len(same))

    ref = _thumb_desktop(rect, ff)
    if ref is None:
        return None
    scored = []
    for adapter, idx, _, _ in same:
        t = _thumb_output(adapter, idx, ff)
        if t is not None:
            scored.append((_meandiff(ref, t), adapter, idx))
    if not scored:
        return None
    scored.sort()
    log("ddagrab: %d 个输出都是 %dx%d，按画面比对 %s" % (
        len(same), w, h,
        ", ".join(_label(a, i) + "=%.1f" % d for d, a, i in scored)))
    best_d, best_a, best_i = scored[0]
    if best_d > _THUMB_MAX_DIFF:
        log("ddagrab: 画面差异过大（%.1f），不猜哪个是这块屏" % best_d)
        return None
    if len(scored) > 1 and scored[1][0] - best_d < _THUMB_MARGIN:
        log("ddagrab: 两个输出画面几乎一样（%.1f vs %.1f），选 %s"
            % (best_d, scored[1][0], _label(best_a, best_i)))
        return best_a, best_i
    log("ddagrab: 这块屏是 %s（画面差异 %.1f）" % (_label(best_a, best_i), best_d))
    return best_a, best_i


def pick_ddagrab_output(rect, ffmpeg=None, log=None):
    log = log or (lambda m: None)
    ff = ffmpeg or ffmpeg_exe()
    if not ff:
        return None
    outs = ddagrab_outputs(ff)
    pick = identify_output(rect, outs, ff, log)
    if pick is None:
        log("ddagrab: 找不到这块屏对应的输出（探测到 %s）" % describe_outputs(outs))
    return pick


# ---------------------------------------------------------------------------
# Bitstream access-unit splitting (H.264 / HEVC Annex-B, AV1 raw OBU)
# ---------------------------------------------------------------------------

_NAL_SPECS = {
    CODEC_H264: {
        "hdr": 1,
        "type": lambda b: b[0] & 0x1F,
        "vcl": lambda t: 1 <= t <= 5,
        "key": lambda t: t == 5,
        # SEI(6), SPS(7), PPS(8), AUD(9) always open the next access unit.
        "lead": frozenset((6, 7, 8, 9)),
    },
    CODEC_HEVC: {
        "hdr": 2,
        "type": lambda b: (b[0] >> 1) & 0x3F,
        "vcl": lambda t: t <= 31,
        "key": lambda t: 16 <= t <= 21,
        # VPS(32), SPS(33), PPS(34), AUD(35), PREFIX_SEI(39).
        "lead": frozenset((32, 33, 34, 35, 39)),
    },
}

_OBU_SEQUENCE_HEADER = 1
_OBU_TEMPORAL_DELIMITER = 2


def _start_codes(buf):
    """Return [(sc_start, nal_hdr)] accounting for both 3- and 4-byte start codes."""
    starts = []
    prev_hdr = 0
    i = buf.find(b"\x00\x00\x01")
    while i != -1:
        sc = i - 1 if (i > prev_hdr and buf[i - 1] == 0) else i
        hdr = i + 3
        starts.append((sc, hdr))
        prev_hdr = hdr
        i = buf.find(b"\x00\x00\x01", hdr)
    return starts


def _obu_stream(buf):
    i = 0
    n = len(buf)
    while i < n:
        b0 = buf[i]
        if b0 & 0x80:
            i += 1
            continue
        obu_type = (b0 >> 3) & 0x0F
        p = i + 1 + (1 if b0 & 0x04 else 0)
        if not (b0 & 0x02) or p >= n:
            return
        size = 0
        shift = 0
        while True:
            if p >= n:
                return
            byte = buf[p]
            p += 1
            size |= (byte & 0x7F) << shift
            shift += 7
            if not (byte & 0x80):
                break
            if shift > 28:
                return
        end = p + size
        if end > n:
            return
        yield obu_type, i, end
        i = end


def _split_av1(buf):
    units = []
    cur_start = None
    cur_key = False
    last_end = 0
    for obu_type, s, e in _obu_stream(buf):
        if obu_type == _OBU_TEMPORAL_DELIMITER:
            if cur_start is not None:
                units.append((bytes(buf[cur_start:last_end]), cur_key))
            cur_start = s
            cur_key = False
        elif cur_start is None:
            cur_start = s
        if obu_type == _OBU_SEQUENCE_HEADER:
            cur_key = True
        last_end = e
    keep = cur_start if cur_start is not None else last_end
    return units, buf[keep:]


def _nal_classify(buf, nal_hdr, spec):
    """Return (kind, is_key): kind in ('vcl_first', 'vcl_cont', 'lead', 'other', 'short')."""
    hdr = spec["hdr"]
    n = len(buf)
    if nal_hdr + hdr > n:
        return "short", False
    t = spec["type"](buf[nal_hdr:nal_hdr + hdr])
    if spec["vcl"](t):
        sh = nal_hdr + hdr
        if sh >= n:
            return "short", False
        return ("vcl_first" if (buf[sh] & 0x80) else "vcl_cont"), spec["key"](t)
    if t in spec["lead"]:
        return "lead", False
    return "other", False


def split_access_units(buf, codec=CODEC_H264):
    """Split an Annex-B (H.264/HEVC) or raw OBU (AV1) stream into whole access units.

    Returns ([(au_bytes, is_key), ...], remainder):
      - handles 3- and 4-byte start codes cleanly without trailing 0x00 leakage;
      - binds leading VPS/SPS/PPS/AUD/SEI to the FOLLOWING picture (never the previous one);
      - never splits a multi-slice picture across two access units.
    """
    if _ACCEL is not None:
        return _ACCEL.split_access_units(buf, codec)
    if codec == CODEC_AV1:
        return _split_av1(buf)

    spec = _NAL_SPECS.get(codec) or _NAL_SPECS[CODEC_H264]
    starts = _start_codes(buf)
    if len(starts) < 2:
        return [], buf

    units = []
    cur_start = None
    cur_key = False
    pending = None

    last_idx = len(starts) - 1
    for k, (sc, nal_hdr) in enumerate(starts):
        kind, key = _nal_classify(buf, nal_hdr, spec)
        if k == last_idx:
            # The last NAL's payload may still be arriving, so we can only use its
            # header to close the PREVIOUS access unit when it opens a new AU.
            if cur_start is not None and kind in ("vcl_first", "lead"):
                units.append((bytes(buf[cur_start:sc]), cur_key))
                cur_start = None
                pending = sc
            elif cur_start is None and pending is None:
                pending = sc
            break

        if kind == "vcl_first":
            if cur_start is not None:
                units.append((bytes(buf[cur_start:sc]), cur_key))
            cur_start = pending if pending is not None else sc
            cur_key = key
            pending = None
        elif kind == "lead":
            if cur_start is not None:
                units.append((bytes(buf[cur_start:sc]), cur_key))
                cur_start = None
                pending = sc
            elif pending is None:
                pending = sc
        elif cur_start is None and pending is None:
            pending = sc

    if cur_start is not None:
        keep = cur_start
    elif pending is not None:
        keep = pending
    else:
        keep = starts[-1][0]
    return units, buf[keep:]


# ---------------------------------------------------------------------------
# Capture process
# ---------------------------------------------------------------------------

class Capture:
    """Runs DroidCapture.exe or ffmpeg and streams encoded access units."""

    MAX_QUEUE = 6

    def __init__(self, cfg, rect, log=None):
        self.cfg = cfg
        self.rect = rect
        self.log = log or (lambda m: None)
        self.encoder = cfg.get("encoder", "h264_nvenc")
        self.codec = codec_of(self.encoder)
        self.proc = None
        self._stop = threading.Event()
        self._first_data = threading.Event()
        self._thread = None
        self.unit_queue = []
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        now = time.monotonic()
        self.stats = {"frames": 0, "bytes": 0, "dropped": 0, "t": now}
        self.error = None
        self.backend_used = None
        self.dda_adapter = None
        self.dda_output = None
        self.dda_gpu = None
        self.last_data = now
        self.err_tail = ""

    def dead(self):
        p = self.proc
        return p is None or p.poll() is not None

    def stalled(self, limit=3.0):
        return (not self.dead()) and (time.monotonic() - self.last_data) > limit

    def access_lost(self):
        return "887a0026" in (self.err_tail or "").lower()

    def _drain_err(self, p):
        try:
            while True:
                chunk = p.stderr.read1(4096)
                if not chunk:
                    break
                self.err_tail = (self.err_tail + chunk.decode("utf-8", "replace"))[-4000:]
        except Exception:
            pass

    def _native_preset(self):
        raw = str(self.cfg.get("preset") or "").strip().lower()
        if raw.startswith("p") and raw[1:].isdigit():
            p = int(raw[1:])
        elif raw in ("fast", "veryfast", "faster", "superfast", "ultrafast"):
            p = 1
        elif raw in ("medium", "slow", "slower", "veryslow"):
            p = 5
        else:
            p = 1
        return max(1, min(7, p))

    def _native_command(self, w, h, fps, gop):
        exe = paths.native_exe()
        if not exe:
            raise RuntimeError(i18n.t("未找到 DroidCapture.exe", "DroidCapture.exe not found"))
        if self.dda_adapter is None or self.dda_output is None:
            pick = pick_native_output(self.rect)
            if pick is None:
                raise RuntimeError(i18n.t(
                    "无法确定这块屏对应哪个原生采集输出（%s）",
                    "Cannot tell which native output is this screen (%s)") % describe_native_outputs())
            self.dda_adapter, self.dda_output = pick
        for a, i, ww, hh, _l, _t, gpu in native_outputs():
            if (a, i) == (self.dda_adapter, self.dda_output):
                self.dda_gpu = gpu
                if (ww, hh) != (int(w), int(h)):
                    self.log("native: %s 是 %dx%d，缩放到 %dx%d" % (_label(a, i), ww, hh, w, h))
        c = self.cfg
        mbps = max(1, int(c.get("bitrate_mbps", 20)))
        q = max(1, min(51, int(c.get("quality", 20) or 20)))
        return [
            exe,
            "--adapter", str(int(self.dda_adapter)),
            "--output", str(int(self.dda_output)),
            "--fps", str(int(fps)),
            "--width", str(int(w)), "--height", str(int(h)),
            "--mbps", str(mbps),
            "--cq", str(q),
            "--gop", str(int(gop)),
            "--preset", str(self._native_preset()),
            "--rc", "cbr" if c.get("rate_control") == "cbr" else "vbr",
            "--pointer", "1" if c.get("draw_mouse") else "0",
            "--codec", "hevc" if self.codec == CODEC_HEVC else "h264",
        ]

    def command(self, backend):
        ff = ffmpeg_exe()
        c = self.cfg
        enc = c.get("encoder", "h264_nvenc")
        kind = ENCODERS.get(enc, ENCODERS["libx264"])["kind"]
        w = int(self.rect["width"])
        h = int(self.rect["height"])
        fps = int(c.get("fps", 60))
        bitrate = "%dM" % int(c.get("bitrate_mbps", 20))
        gop_cfg = c.get("gop")
        gop = int(gop_cfg) if gop_cfg else max(1, fps)
        mouse = "1" if c.get("draw_mouse") else "0"

        if backend == "native":
            return self._native_command(w, h, fps, gop if gop_cfg else 0)

        cmd = [ff, "-hide_banner", "-loglevel", "error", "-nostats"]
        if backend == "ddagrab":
            override = int(c.get("dda_output_idx", -1))
            if override >= 0:
                adapter = int(c.get("dda_adapter", 0))
                idx = override
            else:
                pick = pick_ddagrab_output(self.rect, ff, self.log)
                if pick is None:
                    raise RuntimeError(i18n.t(
                        "无法确定这块屏对应哪个 ddagrab 输出（%s）",
                        "Cannot tell which ddagrab output is this screen (%s)")
                        % describe_outputs(ddagrab_outputs(ff)))
                adapter, idx = pick
            self.dda_adapter = adapter
            self.dda_output = idx
            self.dda_gpu = ddagrab_adapter_names().get(adapter)
            native = None
            for a, i, ww, hh in ddagrab_outputs(ff):
                if (a, i) == (adapter, idx):
                    native = (ww, hh)
            if native and native != (w, h):
                self.log("ddagrab: %s 是 %dx%d，缩放到 %dx%d" %
                         (_label(adapter, idx), native[0], native[1], w, h))
            cmd += ["-init_hw_device", "d3d11va=gpu:%d" % adapter,
                    "-filter_hw_device", "gpu",
                    "-f", "lavfi", "-i",
                    "ddagrab=output_idx=%d:framerate=%d:draw_mouse=%s" % (idx, fps, mouse)]
            drops = r"select=gt(n\,0)"
            if native and native != (w, h):
                drops = "hwdownload,format=bgra,scale=%d:%d,format=nv12,%s" % (w, h, drops)
            cmd += ["-vf", drops]
        else:
            self.dda_adapter = self.dda_output = self.dda_gpu = None
            cmd += ["-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", mouse,
                    "-offset_x", str(int(self.rect["left"])),
                    "-offset_y", str(int(self.rect["top"])),
                    "-video_size", "%dx%d" % (w, h),
                    "-i", "desktop",
                    "-vf", "fps=%d" % fps]

        cmd += ["-c:v", enc]
        codec = self.codec or codec_of(enc)
        rc = c.get("rate_control", "vbr")
        q = int(c.get("quality", 20) or 20)
        cbr = rc == "cbr"
        ceiling = ["-b:v", bitrate, "-maxrate", bitrate, "-bufsize", bitrate]
        profile = {CODEC_H264: "high", CODEC_HEVC: "main"}.get(codec)
        prof_args = ["-profile:v", profile] if profile else []

        if kind == "nvenc":
            preset = c.get("preset") or "p4"
            if preset not in NVENC_PRESETS:
                preset = "p4"
            ctl = (["-rc", "cbr"] if cbr else ["-rc", "vbr", "-cq", str(q)]) + ceiling
            cmd += ["-preset", preset, "-tune", "ll"] + ctl + [
                "-g", str(gop), "-bf", "0", "-zerolatency", "1", "-delay", "0"] + prof_args
            if codec == CODEC_H264:
                cmd += ["-aud", "0", "-surfaces", "4"]
            if c.get("spatial_aq"):
                cmd += ["-spatial-aq", "1"]
        elif kind == "amf":
            ctl = ["-rc", "cbr" if cbr else "vbr_peak"] + ceiling
            if not cbr:
                ctl += ["-qp_i", str(q), "-qp_p", str(q)]
            cmd += ["-usage", "ultralowlatency", "-quality", "speed"] + ctl + [
                "-g", str(gop), "-bf", "0"] + prof_args
        elif kind == "qsv":
            preset = c.get("preset") or "veryfast"
            if preset not in X264_PRESETS:
                preset = "veryfast"
            ctl = (["-b:v", bitrate, "-maxrate", bitrate, "-bufsize", bitrate] if cbr else
                   ["-global_quality", str(q), "-maxrate", bitrate, "-bufsize", bitrate]) + ["-look_ahead", "0"]
            cmd += ["-preset", preset] + ctl + ["-g", str(gop), "-bf", "0"] + prof_args
        elif kind == "x265":
            preset = c.get("preset") or "veryfast"
            if preset not in X265_PRESETS:
                preset = "veryfast"
            ctl = ceiling if cbr else ["-crf", str(q), "-maxrate", bitrate, "-bufsize", bitrate]
            cmd += ["-preset", preset, "-tune", "zerolatency"] + ctl + [
                "-g", str(gop), "-bf", "0"] + prof_args + [
                "-x265-params", "repeat-headers=1:scenecut=0:rc-lookahead=0"]
        elif kind == "svtav1":
            if cbr:
                cmd += ["-preset", "10", "-g", str(gop),
                        "-svtav1-params", "rc=1:pred-struct=1"] + ceiling
            else:
                cmd += ["-preset", "10", "-g", str(gop),
                        "-svtav1-params", "rc=0:pred-struct=1", "-crf", str(q)]
        else:
            preset = c.get("preset") or "veryfast"
            if preset not in X264_PRESETS:
                preset = "veryfast"
            ctl = ceiling if cbr else ["-crf", str(q), "-maxrate", bitrate, "-bufsize", bitrate]
            cmd += ["-preset", preset, "-tune", "zerolatency"] + ctl + [
                "-g", str(gop), "-bf", "0"] + prof_args + [
                "-x264-params", "repeat-headers=1:scenecut=0:rc-lookahead=0"]

        if backend == "gdigrab":
            cmd += ["-pix_fmt", "yuv420p"]
        mux = {CODEC_H264: "h264", CODEC_HEVC: "hevc", CODEC_AV1: "obu"}.get(codec, "h264")
        cmd += ["-f", mux, "-flush_packets", "1", "-"]
        return cmd

    @staticmethod
    def _close_proc_pipes(p):
        for s in (p.stdin, p.stdout, p.stderr):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass

    def start(self):
        ff = ffmpeg_exe()
        want = self.cfg.get("backend", "auto")
        enc = self.cfg.get("encoder", "h264_nvenc")
        info = ENCODERS.get(enc, ENCODERS["libx264"])
        hw = info["hw"]
        kind = info["kind"]
        # DroidCapture.exe is NVENC-only; never route AMD/Intel hardware encoders into it.
        native_ok = bool(kind == "nvenc" and self.codec in (CODEC_H264, CODEC_HEVC)
                         and paths.native_exe())
        if want == "auto":
            order = (["native"] if native_ok else []) + (["ddagrab", "gdigrab"] if hw else ["gdigrab"])
        elif want == "native":
            if native_ok:
                order = ["native"]
            else:
                self.log("原生采集不可用（需要 NVIDIA 显卡 + H.264/HEVC），改用 ffmpeg")
                order = ["ddagrab", "gdigrab"] if hw else ["gdigrab"]
        elif want == "ffmpeg":
            order = ["ddagrab", "gdigrab"] if hw else ["gdigrab"]
        else:
            order = [want]

        last = None
        for backend in order:
            if backend != "native" and not ff:
                last = i18n.t("ffmpeg.exe 未找到", "ffmpeg.exe not found")
                self.log("  ffmpeg.exe 未找到，跳过 " + backend)
                continue
            if backend == "native":
                if not native_ok:
                    self.log("原生采集需要 NVIDIA NVENC（H.264/HEVC），跳过")
                    continue
                outs = native_outputs(refresh=True)
                self.log("原生采集输出: " + describe_native_outputs(outs))
                if not outs:
                    why = native_error() or "?"
                    self.log("  原生采集打不开任何桌面输出: " + why)
                    last = "native: " + why
                    continue
            if backend == "ddagrab":
                if not hw:
                    self.log("ddagrab 需要硬件编码器，跳过")
                    continue
                outs = ddagrab_outputs(ff, refresh=True)
                known = ddagrab_adapter_names()
                if known:
                    self.log("ddagrab 显卡: " + "、".join(
                        '显卡%d "%s"' % (a, n) for a, n in sorted(known.items())))
                self.log("ddagrab 输出: " + describe_outputs(outs))
                if not outs:
                    self.log("  ddagrab 一个输出也打不开，改用 gdigrab 抓桌面")
                    errs = ddagrab_errors()
                    for key in sorted(errs)[:6]:
                        self.log("    显卡%d #%d: %s" % (key[0], key[1], errs[key] or "?"))

            try:
                cmd = self.command(backend)
            except Exception as e:
                self.log("  %s 命令构造失败: %s" % (backend, e))
                last = str(e)
                continue

            self.log("启动采集: " + backend + " / " + enc)
            extra = {"stdin": subprocess.PIPE} if backend == "native" else {}
            try:
                p = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **extra)
            except Exception as e:
                self.log("  %s 进程启动失败: %s" % (backend, e))
                last = str(e)
                continue

            # Start draining stderr and stdout immediately so pipes never fill up,
            # and return as soon as the first chunk arrives instead of sleeping 1.2 s.
            self._stop.clear()
            self._first_data.clear()
            self.err_tail = ""
            self.error = None
            now = time.monotonic()
            self.last_data = now
            self.stats = {"frames": 0, "bytes": 0, "dropped": 0, "t": now}
            self.proc = p
            self.backend_used = backend

            err_t = threading.Thread(target=self._drain_err, args=(p,),
                                     name="ffmpeg-stderr", daemon=True)
            err_t.start()
            rd_t = threading.Thread(target=self._reader, args=(p,),
                                    name="ffmpeg-reader", daemon=True)
            rd_t.start()
            self._thread = rd_t

            deadline = time.monotonic() + 1.2
            while time.monotonic() < deadline:
                if self._first_data.is_set() or p.poll() is not None:
                    break
                time.sleep(0.03)

            if p.poll() is not None:
                self._stop.set()
                with self._cv:
                    self._cv.notify_all()
                err_t.join(timeout=0.5)
                rd_t.join(timeout=0.5)
                self._close_proc_pipes(p)
                self.proc = None
                self._thread = None
                self.backend_used = None
                err = self.err_tail.strip()
                self.log("  %s 启动失败: %s" % (backend, err.splitlines()[-1] if err else "?"))
                last = err or ("exit %s" % p.returncode)
                continue

            self.log("  %s 采集已开始 %dx%d@%d" % (
                backend, self.rect["width"], self.rect["height"], self.cfg.get("fps", 60)))
            return backend

        raise RuntimeError(i18n.t("采集启动失败: %s", "Capture failed to start: %s")
                           % (last or i18n.t("没有可用后端", "no usable backend")))

    def request_idr(self):
        p = self.proc
        if p is None or self.backend_used != "native" or p.poll() is not None:
            return False
        try:
            p.stdin.write(b"i")
            p.stdin.flush()
            return True
        except Exception:
            return False

    def _reader(self, p):
        splitter = _ACCEL.BitstreamSplitter(self.codec) if _ACCEL is not None else None
        buf = bytearray() if splitter is None else None
        fd = p.stdout.fileno()
        while not self._stop.is_set():
            try:
                chunk = os.read(fd, 65536)
            except Exception as e:
                self.error = str(e)
                break
            if not chunk:
                break
            self.last_data = time.monotonic()
            if not self._first_data.is_set():
                self._first_data.set()
            if splitter is not None:
                units = splitter.feed(chunk)
            else:
                buf.extend(chunk)
                units, rem = split_access_units(buf, self.codec)
                buf = rem if isinstance(rem, bytearray) else bytearray(rem)
                if len(buf) > 16 * 1024 * 1024:
                    del buf[:-1024 * 1024]
            if units:
                stamp = now_us()
                with self._cv:
                    for u in units:
                        while len(self.unit_queue) >= self.MAX_QUEUE and not self._stop.is_set():
                            # Wake consumer before waiting so a burst never stalls on get_units timeout.
                            self._cv.notify_all()
                            self._cv.wait(0.05)
                        if self._stop.is_set():
                            break
                        self.unit_queue.append((u[0], u[1], stamp))
                        self.stats["frames"] += 1
                        self.stats["bytes"] += len(u[0])
                    self._cv.notify_all()
        with self._cv:
            self._cv.notify_all()

    def get_units(self, timeout=1.0):
        with self._cv:
            if not self.unit_queue and not self._stop.is_set():
                self._cv.wait(timeout)
            out = self.unit_queue
            self.unit_queue = []
            self._cv.notify_all()
            return out

    def fps(self):
        dt = time.monotonic() - self.stats["t"]
        return self.stats["frames"] / dt if dt > 0 else 0.0

    def alive(self):
        return not self.dead()

    def stop(self):
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        p = self.proc
        self.proc = None
        if p is not None:
            try:
                p.kill()
            except Exception:
                pass
            try:
                p.wait(timeout=3.0)
            except Exception:
                pass
            t = self._thread
            if t is not None and t.is_alive() and t is not threading.current_thread():
                t.join(timeout=1.0)
            self._close_proc_pipes(p)
        self._thread = None
