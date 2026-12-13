"""Rolling log file (DroidExtend.log) stored alongside settings.json."""
import os
import threading
import time

import paths

NAME = "DroidExtend.log"
MAX_BYTES = 2 * 1024 * 1024       # rotate at 2 MB, keep one .1 backup
_lock = threading.Lock()
_fh = None
_path = None
_written = 0


def path():
    """Full path of the log file, whether or not it is open yet."""
    with _lock:
        if _path:
            return _path
    return os.path.join(paths.data_dir(), NAME)


def _rotate_file(target):
    try:
        if os.path.exists(target) and os.path.getsize(target) > MAX_BYTES:
            old = target + ".1"
            try:
                os.remove(old)
            except OSError:
                pass
            os.replace(target, old)
    except Exception:
        pass


def start(prefix=""):
    """Open the log for this run. Safe to call more than once."""
    global _fh, _path, _written
    with _lock:
        if _fh is not None:
            return _path
        try:
            d = paths.data_dir()
            os.makedirs(d, exist_ok=True)
            target = os.path.join(d, NAME)
            _rotate_file(target)
            _fh = open(target, "a", encoding="utf-8", errors="replace")
            _path = target
            _written = os.path.getsize(target) if os.path.exists(target) else 0
            hdr = "\n=== %s %s ===\n" % (
                time.strftime("%Y-%m-%d %H:%M:%S"), prefix or "DroidExtend")
            _fh.write(hdr)
            _fh.flush()
            _written += len(hdr.encode("utf-8", "replace"))
        except Exception:
            _fh = None
            _path = None
            _written = 0
        return _path


def write(text):
    """Append one block safely with live size-capped rotation."""
    global _fh, _written
    with _lock:
        if _fh is None:
            return
        try:
            if not text.endswith("\n"):
                text = text + "\n"
            _fh.write(text)
            _fh.flush()
            _written += len(text.encode("utf-8", "replace"))
            if _written > MAX_BYTES and _path:
                _fh.close()
                _rotate_file(_path)
                _fh = open(_path, "a", encoding="utf-8", errors="replace")
                _written = 0
        except Exception:
            pass


def line(text, tag=None):
    """Append one stamped line."""
    prefix = "[%s] " % tag if tag else ""
    write("%s %s%s" % (time.strftime("%H:%M:%S"), prefix, text))


def close():
    global _fh, _path, _written
    with _lock:
        if _fh is not None:
            try:
                _fh.close()
            except Exception:
                pass
            _fh = None
        _path = None
        _written = 0
