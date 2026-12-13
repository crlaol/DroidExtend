"""Monotonic microsecond clock for frame timestamps."""
import time


def now_us():
    """Microseconds on a monotonic clock.  Only differences are meaningful."""
    return time.monotonic_ns() // 1000
