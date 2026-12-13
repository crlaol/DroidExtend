"""Locate the portable toolchain and data folder shipped next to this program."""
import os
import shutil
import subprocess
import sys

if getattr(sys, "frozen", False):
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
DIST = os.path.join(ROOT, "dist")

_DATA_DIR = None
_EXE_CACHE = {}


def _usable(d):
    """True if d exists and we may write into it (does not create d)."""
    if not d or not os.path.isdir(d):
        return False
    try:
        probe = os.path.join(d, ".de-write-test")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("")
        os.remove(probe)
        return True
    except Exception:
        return False


def data_dir(refresh=False):
    """Folder holding settings.json, DroidExtend.log, updates and scratch files."""
    global _DATA_DIR
    if _DATA_DIR is not None and not refresh:
        return _DATA_DIR
    env = os.environ.get("DROIDEXTEND_HOME")
    if env and _usable(env):
        _DATA_DIR = os.path.abspath(env)
        return _DATA_DIR
    _DATA_DIR = ROOT
    return _DATA_DIR


_CREATE_NO_WINDOW = 0x08000000
if sys.platform == "win32":
    _NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", _CREATE_NO_WINDOW)
else:
    _NO_WINDOW = 0


def popen(cmd, **kw):
    """subprocess.Popen that never flashes a console window."""
    kw.setdefault("creationflags", _NO_WINDOW)
    kw.setdefault("stdin", subprocess.DEVNULL)
    if sys.platform == "win32" and "startupinfo" not in kw:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kw["startupinfo"] = si
    return subprocess.Popen(cmd, **kw)


def _resolve(key, *resolvers):
    """Evaluate path candidates lazily and cache positive hits."""
    cached = _EXE_CACHE.get(key)
    if cached and os.path.exists(cached):
        return cached
    for r in resolvers:
        cand = r() if callable(r) else r
        if cand and os.path.exists(cand):
            _EXE_CACHE[key] = cand
            return cand
    return None


def adb_exe():
    return _resolve(
        "adb",
        os.path.join(TOOLS, "platform-tools", "adb.exe"),
        os.path.join(TOOLS, "sdk", "platform-tools", "adb.exe"),
        lambda: shutil.which("adb"),
    )


def native_exe():
    """Bundled zero-copy capture/encode helper (tools/native/DroidCapture.exe)."""
    return _resolve(
        "native",
        os.path.join(TOOLS, "native", "DroidCapture.exe"),
        lambda: shutil.which("DroidCapture"),
    )


def ffmpeg_exe():
    return _resolve(
        "ffmpeg",
        os.path.join(TOOLS, "ffmpeg", "bin", "ffmpeg.exe"),
        lambda: shutil.which("ffmpeg"),
    )


def java_home():
    return _resolve(
        "java",
        lambda: os.environ.get("JAVA_HOME", ""),
        os.path.join(TOOLS, "jdk"),
    )


def sdk_dir():
    d = os.path.join(TOOLS, "sdk")
    return d if os.path.isdir(d) else None


def apk_path():
    return _resolve(
        "apk",
        os.path.join(DIST, "DroidExtend.apk"),
        os.path.join(ROOT, "DroidExtend.apk"),
    )
