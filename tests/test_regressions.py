"""Regression tests covering critical bug fixes across capture, settings, update, adb, vdd."""
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "host")
if HOST not in sys.path:
    sys.path.insert(0, HOST)

import adb
import capture
import session
import settings
import vdd
import win_display as wd


class BitstreamSplitTests(unittest.TestCase):
    def test_four_byte_start_codes_and_sps_pps_bind_to_following_idr(self):
        # P-frame (type 1, first_mb=0 -> 0x80), then SPS (7), PPS (8), IDR (5), then next P-frame (1).
        sc4 = b"\x00\x00\x00\x01"
        p1 = sc4 + b"\x41\x9a\x11\x22"
        sps = sc4 + b"\x67\x42\x00\x1f"
        pps = sc4 + b"\x68\xce\x3c\x80"
        idr = sc4 + b"\x65\x88\xaa\xbb"
        p2 = sc4 + b"\x41\x9a\x33"

        units, rem = capture.split_access_units(p1 + sps + pps + idr + p2, capture.CODEC_H264)
        self.assertEqual(len(units), 2)
        # P1 must NOT absorb trailing 0x00 or the following SPS/PPS!
        self.assertEqual(units[0], (p1, False))
        # SPS + PPS + IDR must be bundled into one keyframe AU!
        self.assertEqual(units[1], (sps + pps + idr, True))
        # Incomplete next P-frame stays in remainder cleanly.
        self.assertEqual(rem, p2)

    def test_multi_slice_picture_is_not_split_prematurely(self):
        sc4 = b"\x00\x00\x00\x01"
        slice1 = sc4 + b"\x41\x80\xaa"  # first_mb=0 (top bit 1)
        slice2 = sc4 + b"\x41\x40\xbb"  # continuation slice (top bit 0)
        next_pic = sc4 + b"\x41\x80\xcc"

        units, rem = capture.split_access_units(slice1 + slice2, capture.CODEC_H264)
        self.assertEqual(units, [])
        self.assertEqual(rem, slice1 + slice2)

        units2, rem2 = capture.split_access_units(rem + next_pic, capture.CODEC_H264)
        self.assertEqual(units2, [(slice1 + slice2, False)])
        self.assertEqual(rem2, next_pic)

    def test_hevc_vps_sps_pps_bind_to_irap(self):
        sc4 = b"\x00\x00\x00\x01"
        # HEVC NAL header: type = (b0 >> 1) & 0x3F
        # TRAIL_R (1) -> b0=0x02, first_slice=1 (0x80)
        p1 = sc4 + b"\x02\x01\x80\x11"
        # VPS (32) -> 0x40, SPS (33) -> 0x42, PPS (34) -> 0x44
        vps = sc4 + b"\x40\x01\xaa"
        sps = sc4 + b"\x42\x01\xbb"
        pps = sc4 + b"\x44\x01\xcc"
        # IDR_W_RADL (19) -> 0x26, first_slice=1 (0x80)
        idr = sc4 + b"\x26\x01\x80\xdd"
        p2 = sc4 + b"\x02\x01\x80\x22"

        units, rem = capture.split_access_units(p1 + vps + sps + pps + idr + p2, capture.CODEC_HEVC)
        self.assertEqual(len(units), 2)
        self.assertEqual(units[0], (p1, False))
        self.assertEqual(units[1], (vps + sps + pps + idr, True))
        self.assertEqual(rem, p2)

    def test_av1_preserves_in_progress_temporal_unit(self):
        # OBU header: bit6..3 = type, bit1 = has_size_field (0x02)
        td = bytes([0x12, 0x00])             # type 2 (TD), size 0
        seq = bytes([0x0A, 0x02, 0xAA, 0xBB])  # type 1 (SEQ), size 2
        frm = bytes([0x32, 0x02, 0x11, 0x22])  # type 6 (FRAME), size 2
        partial = bytes([0x32, 0x05, 0x99])    # incomplete frame (needs 5 bytes, only 1 arrived)

        units, rem = capture.split_access_units(td + seq + frm + td + frm + partial, capture.CODEC_AV1)
        self.assertEqual(units, [(td + seq + frm, True)])
        # The in-progress second temporal unit (td + frm + partial) MUST NOT be discarded!
        self.assertEqual(rem, td + frm + partial)


class SettingsPersistenceTests(unittest.TestCase):
    def test_theme_and_auto_extra_persist_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "settings.json")
            with mock.patch.object(settings, "path", return_value=p):
                d = settings.load()
                d["theme"] = "light"
                d["auto_extra"] = "--minimized --stream"
                settings.save(d)
                loaded = settings.load()
                self.assertEqual(loaded["theme"], "light")
                self.assertEqual(loaded["auto_extra"], "--minimized --stream")


class AdbParsingTests(unittest.TestCase):
    def test_cold_daemon_banner_not_parsed_as_device(self):
        banner = (
            "* daemon not running; starting now at tcp:5037\n"
            "* daemon started successfully\n"
            "List of devices attached\n"
            "abc123\tdevice model:Pixel_8\n"
            "def456\tno permissions (missing udev rules)\n"
        )
        a = adb.Adb("adb")
        with mock.patch.object(a, "run", return_value=(0, banner)):
            rows = a.devices()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["serial"], "abc123")
        self.assertEqual(rows[0]["state"], "device")
        self.assertEqual(rows[1]["serial"], "def456")
        self.assertEqual(rows[1]["state"], "no permissions")

    def test_reverse_remove_all_handles_none_serial(self):
        a = adb.Adb("adb")
        with mock.patch.object(a, "run", return_value=(0, "")) as m:
            rc, _ = a.reverse_remove_all(None)
        self.assertEqual(rc, 0)
        m.assert_called_once_with("reverse", "--remove-all", timeout=15)


class VddPnputilParserTests(unittest.TestCase):
    def test_parses_english_and_chinese_pnputil_output(self):
        en = (
            "Microsoft PnP Utility\n\n"
            "Instance ID:                ROOT\\DISPLAY\\0001\n"
            "Device Description:         OrayIddDriver Device\n"
            "Status:                     Started\n"
            "Hardware IDs:               Root\\OrayIddDriver\n\n"
            "Instance ID:                ROOT\\DISPLAY\\0003\n"
            "Device Description:         Virtual Display Driver\n"
            "Status:                     Started\n"
            "Hardware IDs:               Root\\MttVDD\n"
        )
        rows = vdd._parse_pnputil_display(en)
        self.assertEqual(rows, [{"id": r"ROOT\DISPLAY\0003", "status": "OK", "name": "Virtual Display Driver"}])

        zh = (
            "Microsoft PnP 实用工具\n\n"
            "实例 ID:                    ROOT\\DISPLAY\\0003\n"
            "设备描述:                   Virtual Display Driver\n"
            "状态:                       已禁用\n"
            "硬件 ID:                    Root\\MttVDD\n"
        )
        rows_zh = vdd._parse_pnputil_display(zh)
        self.assertEqual(rows_zh, [{"id": r"ROOT\DISPLAY\0003", "status": "Error", "name": "Virtual Display Driver"}])


class CoreBridgeIntegrationTests(unittest.TestCase):
    def test_core_and_bridge_startup_snapshot_and_settings_roundtrip(self):
        webui_dir = os.path.join(HOST, "webui")
        if webui_dir not in sys.path:
            sys.path.insert(0, webui_dir)
        import applog
        import bridge
        import core

        with tempfile.TemporaryDirectory() as tmp:
            sp = os.path.join(tmp, "settings.json")
            with mock.patch.object(settings, "path", return_value=sp), \
                 mock.patch.object(applog, "start", return_value=None), \
                 mock.patch.object(core.Core, "_check_last_run", return_value=None), \
                 mock.patch.object(core.Core, "_probe_env", return_value=None), \
                 mock.patch.object(core.Core, "_tick_loop", return_value=None):
                c = core.Core()
                try:
                    b = bridge.Bridge(c)
                    snap = b.snapshot()
                    self.assertNotIn("error", snap)
                    self.assertNotIn("update", snap)
                    self.assertNotIn("checkUpdates", snap["form"])
                    self.assertFalse(hasattr(c, "check_update"))
                    self.assertFalse(hasattr(c, "auto_check_update"))
                    self.assertEqual(snap["form"]["theme"], "auto")
                    self.assertTrue(b.act("set", {"field": "theme", "value": "light"}))
                    snap2 = b.snapshot()
                    self.assertEqual(snap2["form"]["theme"], "light")
                    self.assertEqual(settings.load()["theme"], "light")
                    self.assertGreater(len(b.logs(0)), 0)
                    self.assertEqual(b.logs(snap2["seq"]), [])
                    self.assertTrue(b.act("privacy")["body"])
                    self.assertTrue(b.act("doc", {"which": "manual"})["body"])
                    self.assertTrue(b.act("doc", {"which": "about"})["body"])
                finally:
                    c._closing = True


class SurgicalCcdAttachTests(unittest.TestCase):
    @staticmethod
    def _make_topology():
        adp_gpu = wd.LUID(0xF65B, 0)
        adp_vdd = wd.LUID(0xABCD, 0)

        p_ext = wd.PATH_INFO()
        p_ext.flags = wd.PATH_ACTIVE
        p_ext.sourceInfo.adapterId = adp_gpu
        p_ext.sourceInfo.id = 0
        p_ext.sourceInfo.modeInfoIdx = 1
        p_ext.targetInfo.adapterId = adp_gpu
        p_ext.targetInfo.id = 4165
        p_ext.targetInfo.modeInfoIdx = 0
        p_ext.targetInfo.outputTechnology = 10  # DISPLAYPORT_EXTERNAL
        p_ext.targetInfo.rotation = 1
        p_ext.targetInfo.scaling = 1
        p_ext.targetInfo.targetAvailable = 1

        # Turned-off laptop internal display (must NEVER be activated!)
        p_laptop = wd.PATH_INFO()
        p_laptop.flags = 0
        p_laptop.sourceInfo.adapterId = adp_gpu
        p_laptop.sourceInfo.id = 1
        p_laptop.sourceInfo.modeInfoIdx = wd.PATH_MODE_IDX_INVALID
        p_laptop.targetInfo.adapterId = adp_gpu
        p_laptop.targetInfo.id = 8388688
        p_laptop.targetInfo.modeInfoIdx = wd.PATH_MODE_IDX_INVALID
        p_laptop.targetInfo.outputTechnology = 0x80000000  # INTERNAL
        p_laptop.targetInfo.rotation = 1
        p_laptop.targetInfo.scaling = 128
        p_laptop.targetInfo.targetAvailable = 1

        # Inactive available MttVDD virtual display
        p_vdd = wd.PATH_INFO()
        p_vdd.flags = 0
        p_vdd.sourceInfo.adapterId = adp_vdd
        p_vdd.sourceInfo.id = 0
        p_vdd.sourceInfo.modeInfoIdx = wd.PATH_MODE_IDX_INVALID
        p_vdd.targetInfo.adapterId = adp_vdd
        p_vdd.targetInfo.id = 0
        p_vdd.targetInfo.modeInfoIdx = wd.PATH_MODE_IDX_INVALID
        p_vdd.targetInfo.outputTechnology = 0xFFFFFFFF  # INDIRECT_WIRED
        p_vdd.targetInfo.rotation = 1
        p_vdd.targetInfo.scaling = 128
        p_vdd.targetInfo.targetAvailable = 1

        m_tgt = wd.MODE_INFO()
        m_tgt.infoType = 2
        m_tgt.id = 4165
        m_tgt.adapterId = adp_gpu

        m_src = wd.MODE_INFO()
        m_src.infoType = wd.MODE_INFO_TYPE_SOURCE
        m_src.id = 0
        m_src.adapterId = adp_gpu
        m_src.u.sourceMode.width = 2560
        m_src.u.sourceMode.height = 1440
        m_src.u.sourceMode.pixelFormat = wd.PIXELFORMAT_32BPP
        m_src.u.sourceMode.position = wd.POINTL(0, 0)

        src_names = {
            (adp_gpu, 0): r"\\.\DISPLAY1",
            (adp_gpu, 1): r"\\.\DISPLAY2",
            (adp_vdd, 0): r"\\.\DISPLAY36",
        }
        tgt_names = {
            (adp_gpu, 4165): "H27T22S-3 Pro",
            (adp_gpu, 8388688): r"\\?\DISPLAY#CSO1509#...",
            (adp_vdd, 0): r"\\?\DISPLAY#MTT1337#...",
        }
        return [p_ext, p_laptop, p_vdd], [m_tgt, m_src], src_names, tgt_names

    def test_attach_ccd_activates_only_virtual_and_never_wakes_off_laptop_screen(self):
        paths, modes, src_names, tgt_names = self._make_topology()
        calls = []

        def fake_set(n_paths, parr, n_modes, marr, flags):
            supplied = [parr[i] for i in range(n_paths)]
            calls.append((n_paths, supplied, n_modes, flags))
            return 0

        with mock.patch.object(wd, "_query", return_value=(paths, modes)), \
             mock.patch.object(wd, "source_name", side_effect=lambda p: src_names.get((p.sourceInfo.adapterId, p.sourceInfo.id), "")), \
             mock.patch.object(wd, "target_name", side_effect=lambda p: tgt_names.get((p.targetInfo.adapterId, p.targetInfo.id), "")), \
             mock.patch.object(wd.user32, "SetDisplayConfig", side_effect=fake_set):
            rc = wd.attach(r"\\.\DISPLAY36", True, prefer=(2880, 1800, 144))

        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1)
        n_paths, supplied, n_modes, flags = calls[0]
        self.assertEqual(n_paths, 2)
        self.assertEqual(n_modes, 2)
        self.assertTrue(flags & wd.SDC_USE_SUPPLIED_DISPLAY_CONFIG)
        self.assertFalse(flags & wd.SDC_TOPOLOGY_EXTEND)
        target_ids = [(p.targetInfo.adapterId.LowPart, p.targetInfo.id) for p in supplied]
        self.assertEqual(target_ids, [(0xF65B, 4165), (0xABCD, 0)])
        # Laptop internal display (8388688) MUST NOT be in supplied paths!
        self.assertNotIn((0xF65B, 8388688), target_ids)
        # Active external monitor keeps its exact mode indices; virtual display is activated.
        self.assertEqual(supplied[0].sourceInfo.modeInfoIdx, 1)
        self.assertEqual(supplied[0].targetInfo.modeInfoIdx, 0)
        self.assertTrue(supplied[1].flags & wd.PATH_ACTIVE)
        self.assertEqual(supplied[1].sourceInfo.modeInfoIdx, wd.PATH_MODE_IDX_INVALID)

    def test_attach_ccd_falls_back_through_pass2_and_pass3_without_waking_laptop(self):
        paths, modes, src_names, tgt_names = self._make_topology()
        calls = []

        def fake_set(n_paths, parr, n_modes, marr, flags):
            supplied = [parr[i] for i in range(n_paths)]
            m_list = [marr[i] for i in range(n_modes)] if marr and n_modes else []
            calls.append((n_paths, supplied, m_list, flags))
            return 0 if len(calls) == 3 else 87

        with mock.patch.object(wd, "_query", return_value=(paths, modes)), \
             mock.patch.object(wd, "source_name", side_effect=lambda p: src_names.get((p.sourceInfo.adapterId, p.sourceInfo.id), "")), \
             mock.patch.object(wd, "target_name", side_effect=lambda p: tgt_names.get((p.targetInfo.adapterId, p.targetInfo.id), "")), \
             mock.patch.object(wd, "available_modes", return_value=[(2880, 1800, 144), (1920, 1080, 60)]), \
             mock.patch.object(wd.user32, "SetDisplayConfig", side_effect=fake_set):
            rc = wd.attach(r"\\.\DISPLAY36", True, prefer=(2880, 1800, 144))

        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 3)
        # Pass 2 appended an explicit SOURCE_MODE for 2880x1800 placed right of 2560x1440.
        self.assertEqual(len(calls[1][2]), 3)
        added_sm = calls[1][2][2].u.sourceMode
        self.assertEqual((added_sm.width, added_sm.height, added_sm.position.x, added_sm.position.y),
                         (2880, 1800, 2560, 0))
        # Pass 3 cleared modeInfoIdx on ONLY the 2 supplied paths with numModes=0.
        self.assertEqual(calls[2][0], 2)
        self.assertEqual(calls[2][2], [])
        for p in calls[2][1]:
            self.assertEqual(p.sourceInfo.modeInfoIdx, wd.PATH_MODE_IDX_INVALID)
            self.assertEqual(p.targetInfo.modeInfoIdx, wd.PATH_MODE_IDX_INVALID)
            self.assertNotEqual(p.targetInfo.id, 8388688)

    def test_attach_ccd_prunes_pnp_woken_laptop_when_vdd_inactive(self):
        paths, modes, src_names, tgt_names = self._make_topology()
        # Simulate Windows PnP waking the laptop screen (2560x1440 @ 2560,-1440) when MttVDD enabled!
        p_ext, p_laptop, p_vdd = paths
        p_laptop.flags = wd.PATH_ACTIVE
        p_laptop.targetInfo.modeInfoIdx = 2
        p_laptop.sourceInfo.modeInfoIdx = 3

        m_lap_tgt = wd.MODE_INFO()
        m_lap_tgt.infoType = 2
        m_lap_tgt.id = 8388688
        m_lap_tgt.adapterId = p_laptop.targetInfo.adapterId

        m_lap_src = wd.MODE_INFO()
        m_lap_src.infoType = wd.MODE_INFO_TYPE_SOURCE
        m_lap_src.id = 1
        m_lap_src.adapterId = p_laptop.sourceInfo.adapterId
        m_lap_src.u.sourceMode.width = 2560
        m_lap_src.u.sourceMode.height = 1440
        m_lap_src.u.sourceMode.pixelFormat = wd.PIXELFORMAT_32BPP
        m_lap_src.u.sourceMode.position = wd.POINTL(2560, -1440)
        modes_with_laptop = modes + [m_lap_tgt, m_lap_src]

        # Baseline captured BEFORE enabling MttVDD contained ONLY external Display 2.
        baseline = {(0, 0xF65B, 4165)}
        calls = []

        def fake_set(n_paths, parr, n_modes, marr, flags):
            supplied = [parr[i] for i in range(n_paths)]
            m_list = [marr[i] for i in range(n_modes)] if marr and n_modes else []
            calls.append((n_paths, supplied, m_list, flags))
            # Reject Pass 1 to also verify Pass 2 uses Display 2's right edge (2560), not dropped laptop (5120)!
            return 0 if len(calls) == 2 else 87

        with mock.patch.object(wd, "_query", return_value=(paths, modes_with_laptop)), \
             mock.patch.object(wd, "source_name", side_effect=lambda p: src_names.get((p.sourceInfo.adapterId, p.sourceInfo.id), "")), \
             mock.patch.object(wd, "target_name", side_effect=lambda p: tgt_names.get((p.targetInfo.adapterId, p.targetInfo.id), "")), \
             mock.patch.object(wd, "available_modes", return_value=[(2880, 1800, 144)]), \
             mock.patch.object(wd.user32, "SetDisplayConfig", side_effect=fake_set):
            rc = wd.attach(r"\\.\DISPLAY36", True, prefer=(2880, 1800, 144), keep_targets=baseline)

        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 2)
        for n_paths, supplied, _m_list, flags in calls:
            self.assertEqual(n_paths, 2)
            self.assertTrue(flags & wd.SDC_SAVE_TO_DATABASE)
            target_ids = [(p.targetInfo.adapterId.LowPart, p.targetInfo.id) for p in supplied]
            self.assertEqual(target_ids, [(0xF65B, 4165), (0xABCD, 0)])
            self.assertNotIn((0xF65B, 8388688), target_ids)
        # Pass 2 position must be 2560 (Display 2 right edge), NOT 5120 (dropped laptop right edge).
        added_sm = calls[1][2][-1].u.sourceMode
        self.assertEqual((added_sm.position.x, added_sm.position.y), (2560, 0))

    def test_attach_ccd_prunes_pnp_woken_laptop_even_when_vdd_already_active(self):
        paths, modes, src_names, tgt_names = self._make_topology()
        p_ext, p_laptop, p_vdd = paths
        p_laptop.flags = wd.PATH_ACTIVE
        p_vdd.flags = wd.PATH_ACTIVE

        baseline = {(0, 0xF65B, 4165)}
        calls = []

        def fake_set(n_paths, parr, n_modes, marr, flags):
            calls.append([parr[i] for i in range(n_paths)])
            return 0

        with mock.patch.object(wd, "_query", return_value=(paths, modes)), \
             mock.patch.object(wd, "source_name", side_effect=lambda p: src_names.get((p.sourceInfo.adapterId, p.sourceInfo.id), "")), \
             mock.patch.object(wd, "target_name", side_effect=lambda p: tgt_names.get((p.targetInfo.adapterId, p.targetInfo.id), "")), \
             mock.patch.object(wd.user32, "SetDisplayConfig", side_effect=fake_set):
            rc = wd.attach(r"\\.\DISPLAY36", True, prefer=(2880, 1800, 144), keep_targets=baseline)

        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1)
        target_ids = [(p.targetInfo.adapterId.LowPart, p.targetInfo.id) for p in calls[0]]
        self.assertEqual(target_ids, [(0xF65B, 4165), (0xABCD, 0)])

    def test_prune_unexpected_turns_off_woken_laptop_only(self):
        paths, modes, src_names, tgt_names = self._make_topology()
        p_ext, p_laptop, p_vdd = paths
        p_laptop.flags = wd.PATH_ACTIVE
        p_vdd.flags = wd.PATH_ACTIVE
        baseline = {(0, 0xF65B, 4165)}
        calls = []

        def fake_set(n_paths, parr, n_modes, marr, flags):
            calls.append([parr[i] for i in range(n_paths)])
            return 0

        with mock.patch.object(wd, "_query", return_value=(paths, modes)), \
             mock.patch.object(wd, "source_name", side_effect=lambda p: src_names.get((p.sourceInfo.adapterId, p.sourceInfo.id), "")), \
             mock.patch.object(wd, "target_name", side_effect=lambda p: tgt_names.get((p.targetInfo.adapterId, p.targetInfo.id), "")), \
             mock.patch.object(wd.user32, "SetDisplayConfig", side_effect=fake_set):
            pruned = wd.prune_unexpected(baseline, allow_device=r"\\.\DISPLAY36")

        self.assertEqual(pruned, [r"\\?\DISPLAY#CSO1509#..."])
        self.assertEqual(len(calls), 1)
        target_ids = [(p.targetInfo.adapterId.LowPart, p.targetInfo.id) for p in calls[0]]
        self.assertEqual(target_ids, [(0xF65B, 4165), (0xABCD, 0)])

    def test_put_on_desktop_never_calls_extend_topology_and_prunes_woken_screen(self):
        s = session.Session()
        baseline = {(0, 0xF65B, 4165)}
        # Even if virtual display already has a rect, an unexpected active target forces attach()!
        rect = {"left": 2560, "top": 0, "width": 2880, "height": 1800, "hz": 144}
        unexpected = iter([["laptop"], []])
        with mock.patch.object(s, "_vdd_live_name", return_value=r"\\.\DISPLAY36"), \
             mock.patch.object(wd, "desktop_rect", return_value=rect), \
             mock.patch.object(wd, "unexpected_active_targets", side_effect=lambda *_a, **_kw: next(unexpected)), \
             mock.patch.object(wd, "attach", return_value=0) as m_attach, \
             mock.patch.object(wd, "extend_topology", side_effect=AssertionError("must not call extend_topology")), \
             mock.patch.object(session.time, "sleep", return_value=None):
            got = s._put_on_desktop(r"\\.\DISPLAY36", 2880, 1800, 144, keep_targets=baseline)
        self.assertEqual(got, r"\\.\DISPLAY36")
        m_attach.assert_called_once_with(
            r"\\.\DISPLAY36", True, prefer=(2880, 1800, 144), keep_targets=baseline)


class WindowCaptionGeometryTests(unittest.TestCase):
    def test_buttons_width_clears_settings_button_and_tooltip(self):
        webui_dir = os.path.join(HOST, "webui")
        if webui_dir not in sys.path:
            sys.path.insert(0, webui_dir)
        import window as fx

        # CSS math: 10px right padding + 4 * 32px .wbtn + 3 * (8px gap + 2px margin-left) = 168px.
        css_buttons_w = 10 + 4 * 32 + 3 * (8 + 2)
        self.assertEqual(css_buttons_w, 168)
        self.assertGreaterEqual(fx.BUTTONS_W, css_buttons_w + 10)
        self.assertEqual(fx.CAPTION_H, 44)


if __name__ == "__main__":
    unittest.main()
