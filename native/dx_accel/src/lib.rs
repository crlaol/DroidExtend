//! Rust native acceleration module (`_dx_accel`) for DroidExtend.
//!
//! Covers the latency- and CPU-critical host paths while remaining 100%
//! bit-for-bit compatible with the pure-Python fallbacks in `host/`:
//!   - H.264 / HEVC Annex-B & AV1 OBU access-unit splitting (stateless & incremental)
//!   - Thumbnail mean-absolute-difference for ddagrab screen identification
//!   - Cursor slab analysis, backdrop flood-fill removal, fingerprinting, 1bpp->BGRA, BMP24
//!   - 9-byte touch wire decoding & burst MOVE coalescing
//!   - Single-allocation DXS3 frame batch packing

use memchr::memmem;
use pyo3::buffer::PyBuffer;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyByteArray, PyBytes, PyDict, PyList, PyTuple};

const CODEC_H264: &str = "avc";
const CODEC_HEVC: &str = "hevc";
const CODEC_AV1: &str = "av01";

const MODE_KEEP: i32 = 0;
const MODE_FIXED: i32 = 1;
const MODE_DROP: i32 = 2;

const SLAB_SIZE_RATIO: f64 = 0.45;
const SLAB_FILL_RATIO: f64 = 0.85;
const OPAQUE: u8 = 200;
const CLEAR: u8 = 8;

const OBU_SEQUENCE_HEADER: u8 = 1;
const OBU_TEMPORAL_DELIMITER: u8 = 2;

const TOUCH_MOVE: u8 = 2;
const TOUCH_REC_SIZE: usize = 9;

// ---------------------------------------------------------------------------
// Buffer helper (zero-copy view over bytes / bytearray / memoryview)
// ---------------------------------------------------------------------------

fn with_ro_bytes<T, F>(obj: &Bound<'_, PyAny>, f: F) -> PyResult<(T, ())>
where
    F: FnOnce(&[u8]) -> PyResult<T>,
{
    if let Ok(b) = obj.downcast::<PyBytes>() {
        return Ok((f(b.as_bytes())?, ()));
    }
    if let Ok(ba) = obj.downcast::<PyByteArray>() {
        // SAFETY: `f` does not mutate the bytearray or invoke arbitrary Python
        // code that could resize it while the slice is borrowed.
        let slice = unsafe { ba.as_bytes() };
        return Ok((f(slice)?, ()));
    }
    let py_buf: PyBuffer<u8> = PyBuffer::get(obj)?;
    if !py_buf.is_c_contiguous() {
        return Err(PyValueError::new_err("buffer must be C-contiguous"));
    }
    let len = py_buf.item_count();
    let ptr = py_buf.buf_ptr() as *const u8;
    let slice = if len == 0 {
        &[][..]
    } else {
        // SAFETY: PyBuffer holds an active buffer export pin for its lifetime.
        unsafe { std::slice::from_raw_parts(ptr, len) }
    };
    Ok((f(slice)?, ()))
}

// ---------------------------------------------------------------------------
// 1. Bitstream access-unit splitting (H.264 / HEVC Annex-B, AV1 OBU)
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, PartialEq, Eq)]
enum NalKind {
    VclFirst,
    VclCont,
    Lead,
    Other,
    Short,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum CodecKind {
    H264,
    Hevc,
    Av1,
}

#[inline]
fn parse_codec(codec: &str) -> CodecKind {
    match codec {
        CODEC_HEVC => CodecKind::Hevc,
        CODEC_AV1 => CodecKind::Av1,
        CODEC_H264 => CodecKind::H264,
        _ => CodecKind::H264,
    }
}

#[inline]
fn classify_nal(buf: &[u8], nal_hdr: usize, is_hevc: bool) -> (NalKind, bool) {
    let n = buf.len();
    if is_hevc {
        if nal_hdr + 2 > n {
            return (NalKind::Short, false);
        }
        let t = (buf[nal_hdr] >> 1) & 0x3F;
        if t <= 31 {
            let sh = nal_hdr + 2;
            if sh >= n {
                return (NalKind::Short, false);
            }
            let first = (buf[sh] & 0x80) != 0;
            let key = (16..=21).contains(&t);
            return (if first { NalKind::VclFirst } else { NalKind::VclCont }, key);
        }
        if matches!(t, 32 | 33 | 34 | 35 | 39) {
            return (NalKind::Lead, false);
        }
        (NalKind::Other, false)
    } else {
        if nal_hdr + 1 > n {
            return (NalKind::Short, false);
        }
        let t = buf[nal_hdr] & 0x1F;
        if (1..=5).contains(&t) {
            let sh = nal_hdr + 1;
            if sh >= n {
                return (NalKind::Short, false);
            }
            let first = (buf[sh] & 0x80) != 0;
            let key = t == 5;
            return (if first { NalKind::VclFirst } else { NalKind::VclCont }, key);
        }
        if matches!(t, 6..=9) {
            return (NalKind::Lead, false);
        }
        (NalKind::Other, false)
    }
}

/// Core Annex-B splitter returning ranges `[(start, end, is_key)]` and `keep` offset.
fn split_annexb_ranges(buf: &[u8], is_hevc: bool) -> (Vec<(usize, usize, bool)>, usize) {
    let finder = memmem::Finder::new(b"\x00\x00\x01");
    let mut starts: Vec<(usize, usize)> = Vec::new();
    let mut prev_hdr: usize = 0;
    let mut search_from: usize = 0;
    while search_from < buf.len() {
        let Some(rel) = finder.find(&buf[search_from..]) else {
            break;
        };
        let i = search_from + rel;
        let sc = if i > prev_hdr && buf[i - 1] == 0 {
            i - 1
        } else {
            i
        };
        let hdr = i + 3;
        starts.push((sc, hdr));
        prev_hdr = hdr;
        search_from = hdr;
    }

    if starts.len() < 2 {
        return (Vec::new(), 0);
    }

    let mut ranges: Vec<(usize, usize, bool)> = Vec::with_capacity(starts.len() / 2 + 1);
    let mut cur_start: Option<usize> = None;
    let mut cur_key = false;
    let mut pending: Option<usize> = None;
    let last_idx = starts.len() - 1;

    for (k, &(sc, nal_hdr)) in starts.iter().enumerate() {
        let (kind, key) = classify_nal(buf, nal_hdr, is_hevc);
        if k == last_idx {
            if let Some(cs) = cur_start {
                if matches!(kind, NalKind::VclFirst | NalKind::Lead) {
                    ranges.push((cs, sc, cur_key));
                    cur_start = None;
                    pending = Some(sc);
                }
            } else if pending.is_none() {
                pending = Some(sc);
            }
            break;
        }

        match kind {
            NalKind::VclFirst => {
                if let Some(cs) = cur_start {
                    ranges.push((cs, sc, cur_key));
                }
                cur_start = Some(pending.unwrap_or(sc));
                cur_key = key;
                pending = None;
            }
            NalKind::Lead => {
                if let Some(cs) = cur_start {
                    ranges.push((cs, sc, cur_key));
                    cur_start = None;
                    pending = Some(sc);
                } else if pending.is_none() {
                    pending = Some(sc);
                }
            }
            NalKind::VclCont | NalKind::Other | NalKind::Short => {
                if cur_start.is_none() && pending.is_none() {
                    pending = Some(sc);
                }
            }
        }
    }

    let keep = cur_start
        .or(pending)
        .unwrap_or(starts[last_idx].0);
    (ranges, keep)
}

/// Core AV1 raw OBU splitter returning ranges `[(start, end, is_key)]` and `keep` offset.
fn split_av1_ranges(buf: &[u8]) -> (Vec<(usize, usize, bool)>, usize) {
    let n = buf.len();
    let mut i: usize = 0;
    let mut ranges: Vec<(usize, usize, bool)> = Vec::new();
    let mut cur_start: Option<usize> = None;
    let mut cur_key = false;
    let mut last_end: usize = 0;

    while i < n {
        let b0 = buf[i];
        if (b0 & 0x80) != 0 {
            i += 1;
            continue;
        }
        let obu_type = (b0 >> 3) & 0x0F;
        let mut p = i + 1 + if (b0 & 0x04) != 0 { 1 } else { 0 };
        if (b0 & 0x02) == 0 || p >= n {
            break;
        }
        let mut size: usize = 0;
        let mut shift: u32 = 0;
        let mut ok = false;
        while p < n {
            let byte = buf[p];
            p += 1;
            size |= ((byte & 0x7F) as usize) << shift;
            shift += 7;
            if (byte & 0x80) == 0 {
                ok = true;
                break;
            }
            if shift > 28 {
                break;
            }
        }
        if !ok {
            break;
        }
        let Some(end) = p.checked_add(size) else {
            break;
        };
        if end > n {
            break;
        }

        if obu_type == OBU_TEMPORAL_DELIMITER {
            if let Some(cs) = cur_start {
                ranges.push((cs, last_end, cur_key));
            }
            cur_start = Some(i);
            cur_key = false;
        } else if cur_start.is_none() {
            cur_start = Some(i);
        }
        if obu_type == OBU_SEQUENCE_HEADER {
            cur_key = true;
        }
        last_end = end;
        i = end;
    }

    let keep = cur_start.unwrap_or(last_end);
    (ranges, keep)
}

#[pyfunction]
#[pyo3(signature = (buf, codec = "avc"))]
fn split_access_units(
    py: Python<'_>,
    buf: &Bound<'_, PyAny>,
    codec: &str,
) -> PyResult<(Py<PyList>, PyObject)> {
    let kind = parse_codec(codec);
    let ((units, rem_obj), _) = with_ro_bytes(buf, |data| {
        let (ranges, keep) = match kind {
            CodecKind::H264 => split_annexb_ranges(data, false),
            CodecKind::Hevc => split_annexb_ranges(data, true),
            CodecKind::Av1 => split_av1_ranges(data),
        };
        let out = PyList::empty(py);
        for (s, e, is_key) in ranges {
            out.append((PyBytes::new(py, &data[s..e]), is_key))?;
        }
        let rem_obj = if buf.is_instance_of::<PyByteArray>() {
            PyByteArray::new(py, &data[keep..]).into_any().unbind()
        } else {
            PyBytes::new(py, &data[keep..]).into_any().unbind()
        };
        Ok((out.unbind(), rem_obj))
    })?;
    Ok((units, rem_obj))
}

/// Stateful streaming bitstream splitter for `Capture._reader`.
///
/// Retains the unconsumed buffer and scan cursor in Rust across `os.read()` chunks
/// so multi-chunk keyframes are scanned in O(N) instead of O(N^2) with zero
/// per-chunk Python `bytearray` copying.
#[pyclass]
struct BitstreamSplitter {
    codec: CodecKind,
    buf: Vec<u8>,
    /// Start codes already located in `buf` as `(sc, hdr)` (Annex-B modes).
    starts: Vec<(usize, usize)>,
    /// Next byte index in `buf` to scan for `\x00\x00\x01`.
    scan_pos: usize,
    /// `prev_hdr` corresponding to the last entry in `starts`.
    prev_hdr: usize,
    max_buf: usize,
}

#[pymethods]
impl BitstreamSplitter {
    #[new]
    #[pyo3(signature = (codec = "avc", max_buf = 16 * 1024 * 1024))]
    fn new(codec: &str, max_buf: usize) -> Self {
        Self {
            codec: parse_codec(codec),
            buf: Vec::with_capacity(256 * 1024),
            starts: Vec::with_capacity(64),
            scan_pos: 0,
            prev_hdr: 0,
            max_buf,
        }
    }

    fn clear(&mut self) {
        self.buf.clear();
        self.starts.clear();
        self.scan_pos = 0;
        self.prev_hdr = 0;
    }

    fn buffered_len(&self) -> usize {
        self.buf.len()
    }

    fn feed(&mut self, py: Python<'_>, chunk: &Bound<'_, PyAny>) -> PyResult<Py<PyList>> {
        let (_, _) = with_ro_bytes(chunk, |data| {
            self.buf.extend_from_slice(data);
            Ok(())
        })?;

        let out = PyList::empty(py);
        match self.codec {
            CodecKind::Av1 => {
                let (ranges, keep) = split_av1_ranges(&self.buf);
                for (s, e, is_key) in ranges {
                    out.append((PyBytes::new(py, &self.buf[s..e]), is_key))?;
                }
                if keep > 0 {
                    self.buf.drain(..keep);
                }
                if self.buf.len() > self.max_buf {
                    let drop_n = self.buf.len() - (1024 * 1024).min(self.max_buf);
                    self.buf.drain(..drop_n);
                }
            }
            CodecKind::H264 | CodecKind::Hevc => {
                let is_hevc = self.codec == CodecKind::Hevc;
                let finder = memmem::Finder::new(b"\x00\x00\x01");
                // Back up up to 2 bytes so a start code split across chunk boundary is never missed.
                let mut search_from = self.scan_pos.saturating_sub(2).max(self.prev_hdr);
                while search_from < self.buf.len() {
                    let Some(rel) = finder.find(&self.buf[search_from..]) else {
                        break;
                    };
                    let i = search_from + rel;
                    let sc = if i > self.prev_hdr && self.buf[i - 1] == 0 {
                        i - 1
                    } else {
                        i
                    };
                    let hdr = i + 3;
                    self.starts.push((sc, hdr));
                    self.prev_hdr = hdr;
                    search_from = hdr;
                }
                self.scan_pos = self.buf.len();

                if self.starts.len() >= 2 {
                    let mut cur_start: Option<usize> = None;
                    let mut cur_key = false;
                    let mut pending: Option<usize> = None;
                    let last_idx = self.starts.len() - 1;

                    for (k, &(sc, nal_hdr)) in self.starts.iter().enumerate() {
                        let (kind, key) = classify_nal(&self.buf, nal_hdr, is_hevc);
                        if k == last_idx {
                            if let Some(cs) = cur_start {
                                if matches!(kind, NalKind::VclFirst | NalKind::Lead) {
                                    out.append((PyBytes::new(py, &self.buf[cs..sc]), cur_key))?;
                                    cur_start = None;
                                    pending = Some(sc);
                                }
                            } else if pending.is_none() {
                                pending = Some(sc);
                            }
                            break;
                        }
                        match kind {
                            NalKind::VclFirst => {
                                if let Some(cs) = cur_start {
                                    out.append((PyBytes::new(py, &self.buf[cs..sc]), cur_key))?;
                                }
                                cur_start = Some(pending.unwrap_or(sc));
                                cur_key = key;
                                pending = None;
                            }
                            NalKind::Lead => {
                                if let Some(cs) = cur_start {
                                    out.append((PyBytes::new(py, &self.buf[cs..sc]), cur_key))?;
                                    cur_start = None;
                                    pending = Some(sc);
                                } else if pending.is_none() {
                                    pending = Some(sc);
                                }
                            }
                            NalKind::VclCont | NalKind::Other | NalKind::Short => {
                                if cur_start.is_none() && pending.is_none() {
                                    pending = Some(sc);
                                }
                            }
                        }
                    }

                    let keep = cur_start
                        .or(pending)
                        .unwrap_or(self.starts[last_idx].0);
                    if keep > 0 {
                        self.buf.drain(..keep);
                        // Retain only starts at or after `keep`, shifted left by `keep`.
                        let first_kept = self.starts.partition_point(|&(sc, _)| sc < keep);
                        if first_kept > 0 {
                            self.starts.drain(..first_kept);
                        }
                        for (sc, hdr) in &mut self.starts {
                            *sc -= keep;
                            *hdr -= keep;
                        }
                        self.prev_hdr = self.starts.last().map(|&(_, h)| h).unwrap_or(0);
                        self.scan_pos = self.buf.len();
                    }
                }

                if self.buf.len() > self.max_buf {
                    let tail = (1024 * 1024).min(self.max_buf);
                    let drop_n = self.buf.len() - tail;
                    self.buf.drain(..drop_n);
                    self.starts.clear();
                    self.prev_hdr = 0;
                    self.scan_pos = 0;
                }
            }
        }

        Ok(out.unbind())
    }
}

// ---------------------------------------------------------------------------
// 2. Thumbnail mean-absolute-difference (`host/capture.py::_meandiff`)
// ---------------------------------------------------------------------------

#[pyfunction]
fn meandiff(a: &Bound<'_, PyAny>, b: &Bound<'_, PyAny>) -> PyResult<f64> {
    let (res, _) = with_ro_bytes(a, |sa| {
        let (v, _) = with_ro_bytes(b, |sb| {
            let n = sa.len().min(sb.len());
            if n == 0 {
                return Err(PyValueError::new_err("empty buffer"));
            }
            let mut sum: u64 = 0;
            for i in 0..n {
                sum += sa[i].abs_diff(sb[i]) as u64;
            }
            Ok(sum as f64 / sa.len() as f64)
        })?;
        Ok(v)
    })?;
    Ok(res)
}

// ---------------------------------------------------------------------------
// 3. Cursor slab analysis & fingerprinting (`host/cursor_fix.py`)
// ---------------------------------------------------------------------------

struct AnalyseResult {
    mode: i32,
    why: &'static str,
    opaque: Option<usize>,
    empty: Option<usize>,
    noalpha: Option<bool>,
    bbox: Option<(usize, usize, usize, usize)>,
    size_ratio: Option<f64>,
    fill_ratio: Option<f64>,
    bg: Option<String>,
    cleared: Option<usize>,
    kept: Option<usize>,
    inverted: Option<bool>,
}

fn analyse_bgra_in_place(w: usize, h: usize, a: &mut [u8]) -> AnalyseResult {
    let n = w * h;
    let mut res = AnalyseResult {
        mode: MODE_KEEP,
        why: "",
        opaque: None,
        empty: None,
        noalpha: None,
        bbox: None,
        size_ratio: None,
        fill_ratio: None,
        bg: None,
        cleared: None,
        kept: None,
        inverted: None,
    };

    if w < 3 || h < 3 || a.len() < n * 4 {
        res.why = "the shape is too small to judge";
        return res;
    }

    let mut empty: usize = 0;
    for i in 0..n {
        if a[i * 4 + 3] <= CLEAR {
            empty += 1;
        }
    }
    let noalpha = empty * 100 >= n * 99;
    if noalpha {
        for i in 0..n {
            a[i * 4 + 3] = 255;
        }
    }

    let mut opaque: usize = 0;
    let mut minx = w;
    let mut miny = h;
    let mut maxx: isize = -1;
    let mut maxy: isize = -1;
    for y in 0..h {
        let base = y * w;
        for x in 0..w {
            if a[(base + x) * 4 + 3] < OPAQUE {
                continue;
            }
            opaque += 1;
            if x < minx {
                minx = x;
            }
            if (x as isize) > maxx {
                maxx = x as isize;
            }
            if y < miny {
                miny = y;
            }
            if (y as isize) > maxy {
                maxy = y as isize;
            }
        }
    }

    res.opaque = Some(opaque);
    res.empty = Some(empty);
    res.noalpha = Some(noalpha);
    if opaque == 0 {
        res.why = "not one opaque pixel in it";
        return res;
    }

    let maxx = maxx as usize;
    let maxy = maxy as usize;
    let bbox_area = (maxx - minx + 1) * (maxy - miny + 1);
    let fill = opaque as f64 / bbox_area as f64;
    let size = bbox_area as f64 / n as f64;
    res.bbox = Some((minx, miny, maxx, maxy));
    res.size_ratio = Some((size * 1000.0).round_ties_even() / 1000.0);
    res.fill_ratio = Some((fill * 1000.0).round_ties_even() / 1000.0);

    if !(size >= SLAB_SIZE_RATIO && fill >= SLAB_FILL_RATIO) {
        res.why = "an ordinary cursor: thin, so drawn as it is";
        return res;
    }

    // Flat 32x32x32 colour histogram with insertion-order tie breaking (matches Python dict).
    let mut counts = vec![0u32; 32768];
    let mut order: Vec<u16> = Vec::with_capacity(64);
    for i in 0..n {
        let off = i * 4;
        if a[off + 3] < OPAQUE {
            continue;
        }
        let idx = (((a[off] >> 3) as usize) << 10)
            | (((a[off + 1] >> 3) as usize) << 5)
            | ((a[off + 2] >> 3) as usize);
        if counts[idx] == 0 {
            order.push(idx as u16);
        }
        counts[idx] += 1;
    }
    if order.is_empty() {
        res.why = "no colour to remove";
        return res;
    }
    let mut best_idx = order[0] as usize;
    let mut best_cnt = counts[best_idx];
    for &idx16 in &order[1..] {
        let idx = idx16 as usize;
        let c = counts[idx];
        if c > best_cnt {
            best_cnt = c;
            best_idx = idx;
        }
    }

    let bg0 = ((best_idx >> 10) << 3) as i32;
    let bg1 = (((best_idx >> 5) & 31) << 3) as i32;
    let bg2 = ((best_idx & 31) << 3) as i32;
    res.bg = Some(format!("#{:02X}{:02X}{:02X}", bg0, bg1, bg2));

    let mut seen = vec![0u8; n];
    let mut stack: Vec<usize> = Vec::with_capacity((maxx - minx + maxy - miny + 2) * 2);

    let mut seed = |idx: usize| {
        if seen[idx] != 0 || a[idx * 4 + 3] < CLEAR {
            return;
        }
        seen[idx] = 1;
        stack.push(idx);
    };

    for x in minx..=maxx {
        seed(miny * w + x);
        seed(maxy * w + x);
    }
    for y in miny..=maxy {
        seed(y * w + minx);
        seed(y * w + maxx);
    }

    #[inline]
    fn painted(a: &[u8], k: usize, bg0: i32, bg1: i32, bg2: i32) -> bool {
        let off = k * 4;
        if a[off + 3] < CLEAR {
            return false;
        }
        (a[off] as i32 - bg0).abs() <= 32
            && (a[off + 1] as i32 - bg1).abs() <= 32
            && (a[off + 2] as i32 - bg2).abs() <= 32
    }

    let mut cleared: usize = 0;
    while let Some(i) = stack.pop() {
        let off = i * 4;
        a[off] = 0;
        a[off + 1] = 0;
        a[off + 2] = 0;
        a[off + 3] = 0;
        cleared += 1;

        let y = i / w;
        let x = i - y * w;
        if x > 0 {
            let k = i - 1;
            if seen[k] == 0 && painted(a, k, bg0, bg1, bg2) {
                seen[k] = 1;
                stack.push(k);
            }
        }
        if x + 1 < w {
            let k = i + 1;
            if seen[k] == 0 && painted(a, k, bg0, bg1, bg2) {
                seen[k] = 1;
                stack.push(k);
            }
        }
        if y > 0 {
            let k = i - w;
            if seen[k] == 0 && painted(a, k, bg0, bg1, bg2) {
                seen[k] = 1;
                stack.push(k);
            }
        }
        if y + 1 < h {
            let k = i + w;
            if seen[k] == 0 && painted(a, k, bg0, bg1, bg2) {
                seen[k] = 1;
                stack.push(k);
            }
        }
    }

    if cleared == 0 {
        res.why = "the slab is sealed off: nothing to remove";
        return res;
    }

    if noalpha {
        for i in 0..n {
            if seen[i] == 0 {
                a[i * 4 + 3] = 255;
            }
        }
    }

    let mut kept: usize = 0;
    for i in 0..n {
        if a[i * 4 + 3] != 0 {
            kept += 1;
        }
    }
    res.cleared = Some(cleared);
    res.kept = Some(kept);

    if kept < 4 {
        for i in 0..n {
            a[i * 4 + 3] = 0;
        }
        res.mode = MODE_DROP;
        res.why = "one solid slab with no glyph in it: not drawn";
        return res;
    }

    let mut inverted = false;
    if bg0 * 29 + bg1 * 150 + bg2 * 77 < 128 * 256 {
        inverted = true;
        for (i, &s) in seen.iter().enumerate().take(n) {
            let off = i * 4;
            if s != 0 || a[off + 3] == 0 {
                continue;
            }
            a[off] = 255 - a[off];
            a[off + 1] = 255 - a[off + 1];
            a[off + 2] = 255 - a[off + 2];
        }
    }

    res.mode = MODE_FIXED;
    res.inverted = Some(inverted);
    res.why = "the slab was removed and the glyph kept";
    res
}

fn build_analyse_dict<'py>(
    py: Python<'py>,
    w: i64,
    h: i64,
    r: AnalyseResult,
    out_pixels: Option<Vec<u8>>,
) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("width", w)?;
    d.set_item("height", h)?;
    d.set_item("mode", r.mode)?;
    if let Some(v) = r.opaque {
        d.set_item("opaque", v)?;
    }
    if let Some(v) = r.empty {
        d.set_item("empty", v)?;
    }
    if let Some(v) = r.noalpha {
        d.set_item("noalpha", v)?;
    }
    if let Some((minx, miny, maxx, maxy)) = r.bbox {
        d.set_item("bbox", (minx, miny, maxx, maxy))?;
    }
    if let Some(v) = r.size_ratio {
        d.set_item("size_ratio", v)?;
    }
    if let Some(v) = r.fill_ratio {
        d.set_item("fill_ratio", v)?;
    }
    if let Some(ref v) = r.bg {
        d.set_item("bg", v)?;
    }
    if let Some(v) = r.cleared {
        d.set_item("cleared", v)?;
    }
    if let Some(v) = r.kept {
        d.set_item("kept", v)?;
    }
    if let Some(v) = r.inverted {
        d.set_item("inverted", v)?;
    }
    d.set_item("why", r.why)?;
    if let Some(px) = out_pixels {
        d.set_item("pixels", PyByteArray::new(py, &px))?;
    }
    Ok(d.unbind())
}

#[pyfunction]
#[pyo3(signature = (w, h, px, apply = false))]
fn cursor_analyse(
    py: Python<'_>,
    w: i64,
    h: i64,
    px: &Bound<'_, PyAny>,
    apply: bool,
) -> PyResult<Py<PyDict>> {
    if w < 3 || h < 3 {
        let d = PyDict::new(py);
        d.set_item("width", w)?;
        d.set_item("height", h)?;
        d.set_item("mode", MODE_KEEP)?;
        d.set_item("why", "the shape is too small to judge")?;
        return Ok(d.unbind());
    }
    let wu = w as usize;
    let hu = h as usize;

    if apply {
        if let Ok(ba) = px.downcast::<PyByteArray>() {
            // SAFETY: No Python callbacks run while mutating the bytearray buffer.
            let slice = unsafe { ba.as_bytes_mut() };
            let r = analyse_bgra_in_place(wu, hu, slice);
            return build_analyse_dict(py, w, h, r, None);
        }
    }

    let (mut copy, _) = with_ro_bytes(px, |data| Ok(data.to_vec()))?;
    let r = analyse_bgra_in_place(wu, hu, &mut copy);
    let out_pixels = if !apply && r.mode == MODE_FIXED {
        Some(copy)
    } else {
        None
    };
    build_analyse_dict(py, w, h, r, out_pixels)
}

#[pyfunction]
fn cursor_fingerprint(w: i64, h: i64, px: &Bound<'_, PyAny>) -> PyResult<String> {
    if w <= 0 || h <= 0 {
        return Ok(String::new());
    }
    let wu = w as usize;
    let hu = h as usize;
    let n = wu * hu;
    let (res, _) = with_ro_bytes(px, |data| {
        if data.len() < n * 4 {
            return Ok(String::new());
        }
        let mut empty: usize = 0;
        let mut seen = [false; 4096];
        let mut count: usize = 0;
        for i in 0..n {
            let off = i * 4;
            if data[off + 3] <= CLEAR {
                empty += 1;
                continue;
            }
            let key = (((data[off] >> 4) as usize) << 8)
                | (((data[off + 1] >> 4) as usize) << 4)
                | ((data[off + 2] >> 4) as usize);
            if !seen[key] {
                seen[key] = true;
                count += 1;
                if count > 40 {
                    break;
                }
            }
        }
        let cover = (n - empty) * 20 / n;
        Ok(format!("{}x{}-{}-{}", wu, hu, cover, count.min(40)))
    })?;
    Ok(res)
}

// ---------------------------------------------------------------------------
// 4. Cursor monochrome conversion & BMP24 export (`host/cursor_learn.py`)
// ---------------------------------------------------------------------------

#[pyfunction]
fn mono_bgra_from_rows(
    py: Python<'_>,
    mask: &Bound<'_, PyAny>,
    w: usize,
    h: usize,
) -> PyResult<(Py<PyByteArray>, Py<PyDict>)> {
    let rows = mask.downcast::<PyList>()?;
    let mut px = vec![0u8; w * h * 4];
    let mut c_clear: usize = 0;
    let mut c_black: usize = 0;
    let mut c_white: usize = 0;
    let mut c_invert: usize = 0;

    for y in 0..h {
        let and_row = rows.get_item(y)?;
        let xor_row = rows.get_item(y + h)?;
        let and_list = and_row.downcast::<PyList>()?;
        let xor_list = xor_row.downcast::<PyList>()?;
        for x in 0..w {
            let and_bit = and_list.get_item(x)?.extract::<i32>()? != 0;
            let xor_bit = xor_list.get_item(x)?.extract::<i32>()? != 0;
            let i = (y * w + x) * 4;
            if and_bit && !xor_bit {
                c_clear += 1;
            } else if !and_bit && xor_bit {
                px[i] = 255;
                px[i + 1] = 255;
                px[i + 2] = 255;
                px[i + 3] = 255;
                c_white += 1;
            } else if !and_bit && !xor_bit {
                px[i + 3] = 255;
                c_black += 1;
            } else {
                c_invert += 1;
            }
        }
    }

    let counts = PyDict::new(py);
    counts.set_item("clear", c_clear)?;
    counts.set_item("black", c_black)?;
    counts.set_item("white", c_white)?;
    counts.set_item("invert", c_invert)?;
    Ok((PyByteArray::new(py, &px).unbind(), counts.unbind()))
}

#[pyfunction]
fn mono_bgra_from_bits(
    py: Python<'_>,
    raw: &Bound<'_, PyAny>,
    width_bytes: usize,
    w: usize,
    h: usize,
) -> PyResult<(Py<PyByteArray>, Py<PyDict>)> {
    let ((px, c_clear, c_black, c_white, c_invert), _) = with_ro_bytes(raw, |data| {
        if data.len() < width_bytes * h * 2 {
            return Err(PyValueError::new_err("mask buffer too short"));
        }
        let mut px = vec![0u8; w * h * 4];
        let mut c_clear: usize = 0;
        let mut c_black: usize = 0;
        let mut c_white: usize = 0;
        let mut c_invert: usize = 0;
        for y in 0..h {
            let and_line = &data[y * width_bytes..(y + 1) * width_bytes];
            let xor_line = &data[(y + h) * width_bytes..(y + h + 1) * width_bytes];
            for x in 0..w {
                let shift = 7 - (x & 7);
                let byte_idx = x >> 3;
                let and_bit = ((and_line[byte_idx] >> shift) & 1) != 0;
                let xor_bit = ((xor_line[byte_idx] >> shift) & 1) != 0;
                let i = (y * w + x) * 4;
                if and_bit && !xor_bit {
                    c_clear += 1;
                } else if !and_bit && xor_bit {
                    px[i] = 255;
                    px[i + 1] = 255;
                    px[i + 2] = 255;
                    px[i + 3] = 255;
                    c_white += 1;
                } else if !and_bit && !xor_bit {
                    px[i + 3] = 255;
                    c_black += 1;
                } else {
                    c_invert += 1;
                }
            }
        }
        Ok((px, c_clear, c_black, c_white, c_invert))
    })?;

    let counts = PyDict::new(py);
    counts.set_item("clear", c_clear)?;
    counts.set_item("black", c_black)?;
    counts.set_item("white", c_white)?;
    counts.set_item("invert", c_invert)?;
    Ok((PyByteArray::new(py, &px).unbind(), counts.unbind()))
}

#[pyfunction]
#[pyo3(signature = (w, h, px, back = (206, 208, 212)))]
fn bmp24_encode(
    py: Python<'_>,
    w: usize,
    h: usize,
    px: &Bound<'_, PyAny>,
    back: (u8, u8, u8),
) -> PyResult<Py<PyBytes>> {
    let stride = (w * 3 + 3) & !3;
    let data_len = stride * h;
    let total_len = 54 + data_len;
    let (res, _) = with_ro_bytes(px, |src| {
        if src.len() < w * h * 4 {
            return Err(PyValueError::new_err("pixel buffer too short"));
        }
        let py_bytes = PyBytes::new_with(py, total_len, |out| {
            // 14-byte BITMAPFILEHEADER
            out[0] = b'B';
            out[1] = b'M';
            out[2..6].copy_from_slice(&(total_len as u32).to_le_bytes());
            out[6..10].fill(0);
            out[10..14].copy_from_slice(&54u32.to_le_bytes());
            // 40-byte BITMAPINFOHEADER
            out[14..18].copy_from_slice(&40u32.to_le_bytes());
            out[18..22].copy_from_slice(&(w as i32).to_le_bytes());
            out[22..26].copy_from_slice(&(h as i32).to_le_bytes());
            out[26..28].copy_from_slice(&1u16.to_le_bytes());
            out[28..30].copy_from_slice(&24u16.to_le_bytes());
            out[30..34].fill(0);
            out[34..38].copy_from_slice(&(data_len as u32).to_le_bytes());
            out[38..54].fill(0);

            let br0 = back.0 as f64;
            let bg1 = back.1 as f64;
            let bb2 = back.2 as f64;

            let mut dst = 54;
            for y in (0..h).rev() {
                let row_off = y * w * 4;
                for x in 0..w {
                    let i = row_off + x * 4;
                    let b = src[i] as f64;
                    let g = src[i + 1] as f64;
                    let r = src[i + 2] as f64;
                    let f = src[i + 3] as f64 / 255.0;
                    let inv = 1.0 - f;
                    out[dst] = (b * f + bb2 * inv) as u8;
                    out[dst + 1] = (g * f + bg1 * inv) as u8;
                    out[dst + 2] = (r * f + br0 * inv) as u8;
                    dst += 3;
                }
                let pad = stride - w * 3;
                for p in 0..pad {
                    out[dst + p] = 0;
                }
                dst += pad;
            }
            Ok(())
        })?;
        Ok(py_bytes.unbind())
    })?;
    Ok(res)
}

// ---------------------------------------------------------------------------
// 5. Touch wire decoding & burst MOVE coalescing (`host/touch.py`)
// ---------------------------------------------------------------------------

#[pyfunction]
fn decode_touch_batch(
    py: Python<'_>,
    buf: &Bound<'_, PyAny>,
) -> PyResult<(Py<PyList>, usize, usize, usize)> {
    let ((keep, received, merged, consumed), _) = with_ro_bytes(buf, |data| {
        let count = data.len() / TOUCH_REC_SIZE;
        let consumed = count * TOUCH_REC_SIZE;
        let mut keep: Vec<(u8, u16, u16, u32)> = Vec::with_capacity(count.min(64));
        let mut merged: usize = 0;
        let mut off: usize = 0;
        while off < consumed {
            let action = data[off];
            let x = u16::from_le_bytes([data[off + 1], data[off + 2]]);
            let y = u16::from_le_bytes([data[off + 3], data[off + 4]]);
            let z = u32::from_le_bytes([
                data[off + 5],
                data[off + 6],
                data[off + 7],
                data[off + 8],
            ]);
            off += TOUCH_REC_SIZE;

            if action == TOUCH_MOVE {
                if let Some(last) = keep.last_mut() {
                    if last.0 == TOUCH_MOVE {
                        *last = (action, x, y, z);
                        merged += 1;
                        continue;
                    }
                }
            }
            keep.push((action, x, y, z));
        }
        Ok((keep, count, merged, consumed))
    })?;

    let out = PyList::empty(py);
    for rec in keep {
        out.append(rec)?;
    }
    Ok((out.unbind(), received, merged, consumed))
}

// ---------------------------------------------------------------------------
// 6. DXS3 frame batch packing (`host/server.py`)
// ---------------------------------------------------------------------------

#[pyfunction]
fn pack_dxs3_frames(
    py: Python<'_>,
    units: &Bound<'_, PyAny>,
    default_ts: u64,
) -> PyResult<(Py<PyBytes>, usize, usize)> {
    // Support list or tuple of (data, is_key[, ts]) tuples.
    let seq = units.try_iter()?;
    let mut items: Vec<(PyObject, u64, usize)> = Vec::new();
    let mut total_wire: usize = 0;
    let mut total_payload: usize = 0;

    for item in seq {
        let item = item?;
        let tup = item.downcast::<PyTuple>()?;
        let data_obj = tup.get_item(0)?;
        let ts: u64 = if tup.len() > 2 {
            tup.get_item(2)?.extract::<u64>()?
        } else {
            default_ts
        };
        let dlen = data_obj.len()?;
        total_wire += 12 + dlen;
        total_payload += dlen;
        items.push((data_obj.unbind(), ts, dlen));
    }

    let count = items.len();
    let py_bytes = PyBytes::new_with(py, total_wire, |out| {
        let mut pos = 0usize;
        for (data_obj, ts, dlen) in &items {
            let bound = data_obj.bind(py);
            out[pos..pos + 4].copy_from_slice(&(*dlen as u32).to_le_bytes());
            out[pos + 4..pos + 12].copy_from_slice(&ts.to_le_bytes());
            pos += 12;
            let _ = with_ro_bytes(bound, |slice| {
                out[pos..pos + slice.len()].copy_from_slice(slice);
                pos += slice.len();
                Ok(())
            })?;
        }
        Ok(())
    })?;

    Ok((py_bytes.unbind(), count, total_payload))
}

#[pymodule]
fn _dx_accel(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(split_access_units, m)?)?;
    m.add_class::<BitstreamSplitter>()?;
    m.add_function(wrap_pyfunction!(meandiff, m)?)?;
    m.add_function(wrap_pyfunction!(cursor_analyse, m)?)?;
    m.add_function(wrap_pyfunction!(cursor_fingerprint, m)?)?;
    m.add_function(wrap_pyfunction!(mono_bgra_from_rows, m)?)?;
    m.add_function(wrap_pyfunction!(mono_bgra_from_bits, m)?)?;
    m.add_function(wrap_pyfunction!(bmp24_encode, m)?)?;
    m.add_function(wrap_pyfunction!(decode_touch_batch, m)?)?;
    m.add_function(wrap_pyfunction!(pack_dxs3_frames, m)?)?;
    Ok(())
}
