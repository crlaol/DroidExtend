"""Build the Rust native accelerator (`host/_dx_accel.pyd` / `.so`).

Usage:
    python native/build.py
    python native/build.py --debug
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CRATE = os.path.join(HERE, "dx_accel")
HOST = os.path.join(ROOT, "host")


def build(release=True):
    env = dict(os.environ)
    env.setdefault("PYO3_PYTHON", sys.executable)
    cmd = ["cargo", "build", "--manifest-path", os.path.join(CRATE, "Cargo.toml")]
    if release:
        cmd.append("--release")
    print("Running:", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)

    profile = "release" if release else "debug"
    target_dir = os.path.join(CRATE, "target", profile)
    if sys.platform == "win32":
        src = os.path.join(target_dir, "_dx_accel.dll")
        dst = os.path.join(HOST, "_dx_accel.pyd")
    elif sys.platform == "darwin":
        src = os.path.join(target_dir, "lib_dx_accel.dylib")
        dst = os.path.join(HOST, "_dx_accel.so")
    else:
        src = os.path.join(target_dir, "lib_dx_accel.so")
        dst = os.path.join(HOST, "_dx_accel.so")

    if not os.path.isfile(src):
        raise FileNotFoundError("Compiled Rust artifact not found: %s" % src)
    shutil.copy2(src, dst)
    print("Built:", dst, "(%d bytes)" % os.path.getsize(dst), flush=True)
    return dst


if __name__ == "__main__":
    build(release=("--debug" not in sys.argv))
