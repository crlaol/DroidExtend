"""Atomic settings persistence (settings.json in paths.data_dir())."""
import json
import os
import tempfile
import threading

import paths
from session import DEFAULTS

_SAVE_LOCK = threading.Lock()


def path():
    """Where settings.json lives."""
    return os.path.join(paths.data_dir(), "settings.json")


def where():
    return path()


KEYS = (
    "width", "height", "hz", "fps", "bitrate_mbps", "rate_control", "quality",
    "encoder", "preset", "backend", "position", "mode", "draw_mouse",
    "install_apk", "reinstall_apk", "match_phone",
    "pos_x", "pos_y", "touch",
)

EXTRA = (
    "window", "custom_res",
    "language", "theme", "privacy_accepted", "autostart", "auto_extra",
    "vdd_off_mode", "close_action",
    "auto_stream", "auto_stream_wait",
    "notify", "notify_stream", "notify_manual", "notify_fail",
    "notify_driver", "notify_apk", "notify_misc",
    "pointer_default",
)

_EXTRA_DEFAULTS = {
    "window": "",
    "custom_res": "",
    "language": "auto",
    "theme": "auto",
    "privacy_accepted": "",
    "autostart": False,
    "auto_extra": "",
    "vdd_off_mode": "deep",
    "close_action": "ask",
    "auto_stream": False,
    "auto_stream_wait": 60,
    "notify": True,
    "notify_stream": True,
    "notify_manual": False,
    "notify_fail": True,
    "notify_driver": True,
    "notify_apk": True,
    "notify_misc": True,
    "pointer_default": False,
}

_ALLOWED = frozenset(KEYS) | frozenset(EXTRA)
_TYPES = {k: type(DEFAULTS[k]) for k in KEYS if k in DEFAULTS}
_TYPES.update({k: type(v) for k, v in _EXTRA_DEFAULTS.items()})


def load():
    """Return full settings dict: defaults overlaid with settings.json."""
    out = {k: DEFAULTS[k] for k in KEYS if k in DEFAULTS}
    out.update(_EXTRA_DEFAULTS)
    try:
        with open(path(), "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception:
        return out
    if not isinstance(data, dict):
        return out
    for k, v in data.items():
        if k not in _ALLOWED:
            continue
        want = _TYPES.get(k)
        if want is bool:
            out[k] = bool(v)
        elif want is int:
            try:
                out[k] = int(v)
            except (TypeError, ValueError):
                continue
        elif want is str:
            out[k] = str(v)
        else:
            out[k] = v
    if not out.get("pointer_default"):
        out["draw_mouse"] = True
        out["pointer_default"] = True
    return out


def save(data):
    """Write whitelisted settings atomically. Returns saved path, or None."""
    payload = {}
    for k in KEYS + EXTRA:
        if k in data:
            v = data[k]
            if isinstance(v, (bool, int, float, str)) or v is None:
                payload[k] = v
    with _SAVE_LOCK:
        tmp = None
        try:
            target = path()
            d = os.path.dirname(target)
            os.makedirs(d, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=d, prefix=".settings-", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
            return target
        except Exception:
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            return None
