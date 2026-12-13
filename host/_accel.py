"""Optional Rust native accelerator loader (`host/_dx_accel.pyd`).

Set `DROIDEXTEND_NO_RUST=1` to force pure-Python fallbacks for A/B benchmarking
or testing. When the compiled extension is absent, `ACCEL` is None and every
caller falls back seamlessly to its original pure-Python implementation.
"""
import os


def load():
    if os.environ.get("DROIDEXTEND_NO_RUST") == "1":
        return None
    try:
        import _dx_accel
        return _dx_accel
    except Exception:
        return None


ACCEL = load()
