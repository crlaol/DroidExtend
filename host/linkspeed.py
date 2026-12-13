"""Measure real end-to-end USB link speed over the adb reverse path."""
import socket
import subprocess
import time

import adb as adb_mod
import i18n
from paths import popen

PROBE_PORT = 27199
MAX_SEND = 256 << 20
DRAIN_LIMIT = 60.0


def _say_wrap(log):
    if log is None:
        return lambda m, tag=None: None

    def _emit(msg, tag=None):
        try:
            if tag is not None:
                log(msg, tag)
            else:
                log(msg)
        except TypeError:
            log(msg)

    return _emit


def _count_received(proc, timeout):
    try:
        out, _ = proc.communicate(timeout=timeout)
    except Exception:
        try:
            proc.kill()
            out, _ = proc.communicate(timeout=5)
        except Exception:
            return None
    txt = (out or b"").decode("utf-8", "replace").strip().split()
    for tok in reversed(txt):
        if tok.isdigit():
            return int(tok)
    return None


def measure(adb, serial, seconds=6.0, port=PROBE_PORT, log=None):
    """Return {'mbps','mb_per_s','bytes','seconds','error','sent','verified'}."""
    say = _say_wrap(log)
    out = {"mbps": 0.0, "mb_per_s": 0.0, "bytes": 0, "seconds": 0.0, "error": None,
           "sent": 0, "verified": False}
    if adb is None:
        out["error"] = i18n.t("adb 不可用", "adb is not available")
        return out

    rc, txt = adb.run("-s", serial, "shell", "toybox", "nc", "--help", timeout=15)
    if rc != 0 and "usage" not in (txt or "").lower():
        out["error"] = i18n.t("手机上没有 toybox nc，无法测速",
                              "The phone has no toybox nc, so it cannot be measured")
        return out

    rc, rev_out = adb.reverse(serial, port, port)
    if rc != 0:
        out["error"] = i18n.t("建立测速隧道失败: %s", "Failed to open reverse tunnel: %s") % (rev_out.strip() or rc)
        return out

    srv = None
    proc = None
    conn = None
    try:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", port))
        srv.listen(1)
        srv.settimeout(20)

        proc = popen([adb.exe, "-s", serial, "shell",
                      "toybox nc 127.0.0.1 %d | wc -c" % port],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL, env=adb_mod._env())
        try:
            conn, _addr = srv.accept()
        except socket.timeout:
            out["error"] = i18n.t("手机没有回连（reverse 隧道不通）",
                                  "The phone never called back (reverse tunnel down)")
            return out

        conn.settimeout(10.0)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
        except OSError:
            pass

        chunk = b"\x5a" * 65536
        sent = 0
        start = time.monotonic()
        while time.monotonic() - start < seconds and sent < MAX_SEND:
            try:
                conn.sendall(chunk)
            except OSError as e:
                out["error"] = i18n.t("链路中断: %s", "The link broke: %s") % e
                break
            sent += len(chunk)
        out["sent"] = sent

        try:
            conn.shutdown(socket.SHUT_WR)
        except OSError:
            pass

        if out["error"]:
            say(out["error"], "err")
            return out

        recv = _count_received(proc, DRAIN_LIMIT)
        el = max(time.monotonic() - start, 1e-6)
        if not recv:
            out["error"] = i18n.t("手机没有回报收到多少字节（链路拥塞或隧道中断），本次测速不可信",
                                  "The phone did not confirm received bytes; measurement untrusted")
            say("测速失败: 发出 %.1f MB，手机未回报接收量" % (sent / 1048576.0), "err")
            return out

        out["verified"] = True
        out["bytes"] = recv
        out["seconds"] = el
        out["mb_per_s"] = recv / 1e6 / el
        out["mbps"] = recv * 8.0 / 1e6 / el
        say("链路实测: %.2f MB/s = %.1f Mbps（手机收到 %.1f MB / %.1fs）" % (
            out["mb_per_s"], out["mbps"], recv / 1048576.0, el), "ok")
        return out
    finally:
        for c in (conn, srv):
            if c is not None:
                try:
                    c.close()
                except OSError:
                    pass
        if proc is not None:
            for stream in (proc.stdin, proc.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            if proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except Exception:
                    pass
        try:
            adb.reverse_remove(serial, port)
        except Exception:
            pass


def verdict(mbps):
    if mbps <= 0:
        return i18n.t("未知", "Unknown")
    if mbps < 15:
        return i18n.t("USB 1.1 全速线缆（换一根数据线可大幅提速）",
                      "USB 1.1 full-speed cable (switch to a better data cable)")
    if mbps < 60:
        return i18n.t("USB 1.1/2.0 全速（偏低，换线或换口更好）",
                      "USB 1.1/2.0 full speed (low -- try another cable or port)")
    if mbps < 400:
        return i18n.t("USB 2.0 高速", "USB 2.0 high speed")
    return i18n.t("USB 3.x 级别", "USB 3.x class")
