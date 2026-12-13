/* DroidExtend desktop page controller.
   Renders the Material Design 3 tonal shell from Python state snapshots and
   routes user actions through window.pywebview.api without framework overhead. */

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
let S = { snap: null, seq: 0, page: "picture", view: "main", pop: null, maxed: false };

function api() { return (window.pywebview && window.pywebview.api) || null; }
async function call(name, ...args) {
  const a = api();
  if (!a) return null;
  try { return await a[name](...args); } catch (e) { console.error(name, e); return null; }
}

/* ----------------------------------------------------- unified linear icons */
function svgIcon(paths, cls = "ico-sm") {
  return '<svg class="' + cls + '" viewBox="0 0 24 24" aria-hidden="true">' + paths + "</svg>";
}

const ICONS = {
  max: svgIcon('<rect x="5" y="5" width="14" height="14" rx="2.5"/>', "ico"),
  restore: svgIcon('<rect x="5" y="8" width="11" height="11" rx="2"/><path d="M8 8V6a1.5 1.5 0 0 1 1.5-1.5H18A1.5 1.5 0 0 1 19.5 6v8.5A1.5 1.5 0 0 1 18 16h-2"/>', "ico"),
  close: svgIcon('<path d="M6 6l12 12M18 6L6 18"/>', "ico"),
  check: svgIcon('<path d="M5 12.5l4.5 4.5L19 7.5"/>', "ico-xs"),
  chevron: svgIcon('<path d="M6 9l6 6 6-6"/>', "caret"),
  expand: svgIcon('<path d="M15 4h5v5M9 20H4v-5M20 4l-6 6M4 20l6-6"/>', "ico-xs"),
  collapse: svgIcon('<path d="M4 14h6v6M20 10h-6V4M14 10l6-6M10 14l-6 6"/>', "ico-xs"),

  // Settings navigation rail
  picture: svgIcon('<rect x="2.5" y="4" width="19" height="13" rx="2.5"/><path d="M8.5 20h7M12 17v3"/>'),
  codec: svgIcon('<path d="M4 7h10M18 7h2M4 12h4M12 12h8M4 17h12"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="17" r="2"/>'),
  device: svgIcon('<rect x="6.5" y="2.5" width="11" height="19" rx="2.5"/><path d="M10.5 18.5h3"/>'),
  boot: svgIcon('<path d="M12 3v8M7.1 6.6a7.5 7.5 0 1 0 9.8 0"/>'),
  notify: svgIcon('<path d="M6.5 16.5h11l-1.3-2.2V10a4.2 4.2 0 1 0-8.4 0v4.3z"/><path d="M10 19.2a2.2 2.2 0 0 0 4 0"/>'),
  look: svgIcon('<circle cx="12" cy="12" r="8.5"/><path d="M12 3.5a8.5 8.5 0 0 1 0 17z" fill="currentColor" opacity="0.22" stroke="none"/><path d="M12 3.5v17"/>'),
  manual: svgIcon('<path d="M4.5 5.5A2.5 2.5 0 0 1 7 3h12.5v16.5H7a2.5 2.5 0 0 0-2.5 2z"/><path d="M4.5 5.5v14"/>'),
  about: svgIcon('<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.5h.01"/>'),

  // Diagnostic tools
  speed: svgIcon('<path d="M4.5 16.5a8 8 0 1 1 15 0"/><path d="M12 13l4-4"/><circle cx="12" cy="13.5" r="1.4"/>'),
  diag: svgIcon('<path d="M3 12h4l2.2-5 3.6 10 2.2-5H21"/>'),
  cursor: svgIcon('<path d="M6 4l12 7-5.5 1.6L10 18z"/>'),
  clean: svgIcon('<path d="M4 7h16M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2M7 7l1 12a2 2 0 0 0 2 2h4a2 2 0 0 0 2-2l1-12"/>'),
  powerOff: svgIcon('<path d="M12 3v8M7.1 6.6a7.5 7.5 0 1 0 9.8 0"/>'),
  usb: svgIcon('<path d="M12 4v14M9 7l3-3 3 3M7 12v2a2 2 0 0 0 2 2h3M17 11v2a2 2 0 0 1-2 2h-3"/><circle cx="12" cy="19.5" r="1.5"/>'),
  apk: svgIcon('<rect x="6.5" y="2.5" width="11" height="19" rx="2.5"/><path d="M12 8v6M9.5 11.5L12 14l2.5-2.5"/>'),
};

window.setMaxed = (on) => {
  S.maxed = !!on;
  document.body.classList.toggle("maxed", S.maxed);
  const b = $("#btnMax");
  if (b) {
    b.setAttribute("aria-label", S.maxed ? "还原" : "最大化");
    b.setAttribute("data-tip", S.maxed ? "还原" : "最大化");
    b.innerHTML = S.maxed ? ICONS.restore : ICONS.max;
  }
};

async function applySet(field, value) {
  const r = await call("act", "set", { field, value });
  await pump();
  if (S.view === "settings") renderNav();
  return r;
}

/* ------------------------------------------------------------------ drawing */
function setText(id, v) {
  const e = document.getElementById(id);
  const s = v == null ? "" : String(v);
  if (e && e.textContent !== s) e.textContent = s;
}

function setDot(kind) {
  const d = $("#dot");
  const pill = $("#statPill");
  const k = kind && kind !== "idle" ? kind : "";
  const dc = "dot" + (k ? " " + k : "");
  const pc = "stat-pill" + (k ? " is-" + k : "");
  if (d && d.className !== dc) d.className = dc;
  if (pill && pill.className !== pc) pill.className = pc;
}

function applyThemeClass(theme) {
  const isLight = (theme === "light") ||
    (theme === "auto" && window.matchMedia("(prefers-color-scheme: light)").matches);
  if (document.body.classList.contains("light") !== isLight) {
    document.body.classList.toggle("light", isLight);
  }
}

function renderMain(s) {
  setText("ver", "v" + (s.version || ""));
  setText("stat", s.statText || "");
  const devEl = $("#dev");
  if (devEl) {
    const devTxt = s.device || "正在检测设备…";
    devEl.textContent = devTxt;
    devEl.title = devTxt;
  }
  const note = $("#note");
  if (note) {
    note.textContent = s.note || "";
    note.title = s.note || "";
  }
  setDot(s.dot);

  const m = s.metrics || {};
  setText("mCap", m.cap === "-" || m.cap == null ? "—" : m.cap);
  setText("mSend", m.send === "-" || m.send == null ? "—" : m.send);
  setText("mPhone", m.phone === "-" || m.phone == null ? "—" : m.phone);
  const latVal = m.lat === "-" || m.lat == null ? "—" : m.lat;
  setText("mLat", latVal);
  const latTile = $("#mLatTile");
  if (latTile) latTile.classList.toggle("live", !!s.streaming && latVal !== "—");

  const dispTxt = s.display || "虚拟显示器 —";
  const gpuTxt = s.gpu || "采集显卡 —";
  setText("dispPath", dispTxt);
  setText("gpuName", gpuTxt);
  const detailWrap = $("#detailWrap");
  if (detailWrap) detailWrap.title = dispTxt + " · " + gpuTxt;
  setText("summary", s.summary || "—");

  const f = s.form || {};
  $("#selRes").querySelector("b").textContent = f.custom ? (f.resCustom || "自定义") : (f.res || "—");
  $("#selHz").querySelector("b").textContent = f.hz ? (f.hz + " Hz") : "—";
  $("#selFps").querySelector("b").textContent = f.fps ? (f.fps + " fps") : "—";
  $("#selBr").querySelector("b").textContent = f.bitrate ? (f.bitrate + " Mbps") : "—";

  $("#customRow").classList.toggle("hidden", !f.custom);
  if (f.custom) {
    if (document.activeElement !== $("#inpW")) $("#inpW").value = f.w;
    if (document.activeElement !== $("#inpH")) $("#inpH").value = f.h;
  }

  const running = !!s.streaming;
  const busy = !!s.busy;
  $("#btnStart").disabled = running || busy;
  $("#btnStop").disabled = !running && !(s.stat === "connecting");
  applyThemeClass(f.theme);
}

/* --------------------------------------------------------------------- log */
function addLogs(lines) {
  const body = $("#logBody");
  if (!body || !lines || !lines.length) return;
  const atBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 30;
  const frag = document.createDocumentFragment();
  for (const l of lines) {
    const d = document.createElement("div");
    d.className = "ln";
    const t = document.createElement("span");
    t.className = "t";
    t.textContent = l.t;
    d.appendChild(t);
    const m = document.createElement("span");
    m.className = l.tag || "";
    m.textContent = l.m;
    d.appendChild(m);
    frag.appendChild(d);
  }
  body.appendChild(frag);
  while (body.childElementCount > 800) body.removeChild(body.firstChild);
  if (atBottom) body.scrollTop = body.scrollHeight;
}

let _pumping = false;
async function pump(force = false) {
  if (_pumping || (!force && document.hidden)) return;
  _pumping = true;
  try {
    const snap = await call("snapshot");
    if (snap && !snap.error) {
      S.snap = snap;
      renderMain(snap);
      offerAsk(snap.ask);
      if ((snap.seq || 0) !== S.seq) {
        const lines = await call("logs", S.seq);
        if (lines && lines.length) {
          S.seq = lines[lines.length - 1].n;
          addLogs(lines);
        }
      }
    }
  } finally {
    _pumping = false;
  }
}

/* ------------------------------------------------------------------ popups */
function closePop() {
  if (S.pop) S.pop.classList.remove("open");
  $("#pop").classList.add("hidden");
  S.pop = null;
}

function openPop(anchor, items, onPick) {
  if (S.pop === anchor) { closePop(); return; }
  closePop();
  const pop = $("#pop");
  pop.innerHTML = "";
  for (const it of items) {
    const d = document.createElement("div");
    d.className = "pi" + (it.on ? " on" : "");
    d.setAttribute("role", "option");
    d.setAttribute("aria-selected", it.on ? "true" : "false");
    const lbl = document.createElement("span");
    lbl.textContent = it.label;
    d.appendChild(lbl);
    if (it.on) {
      const ck = document.createElement("span");
      ck.innerHTML = ICONS.check;
      d.appendChild(ck);
    }
    d.onclick = () => { closePop(); onPick(it.value); };
    pop.appendChild(d);
  }
  pop.classList.remove("hidden");
  anchor.classList.add("open");

  const r = anchor.getBoundingClientRect();
  pop.style.minWidth = Math.max(150, Math.round(r.width)) + "px";
  const pw = pop.offsetWidth;
  const ph = pop.offsetHeight;
  const vw = window.innerWidth;
  const vh = window.innerHeight;

  let left = Math.round(r.left);
  if (left + pw > vw - 10) left = Math.max(10, vw - pw - 10);
  let top = Math.round(r.bottom + 6);
  if (top + ph > vh - 10 && r.top - ph - 6 >= 10) {
    top = Math.round(r.top - ph - 6);
  }
  pop.style.left = left + "px";
  pop.style.top = top + "px";
  S.pop = anchor;
}

const WAIT_CHOICES = [0, 30, 60, 120, 300];
function waitLabel(v) { return v === 0 ? "一直等" : ("等 " + v + " 秒"); }

const LISTS = {
  res: (f) => f.resList,
  hz: (f) => (f.hzList || []).map((v) => ({ v: v, zh: v + " Hz" })),
  fps: (f) => (f.fpsList || []).map((v) => ({ v: v, zh: v + " fps" })),
  bitrate: (f) => (f.bitrateList || []).map((v) => ({ v: v, zh: v + " Mbps" })),
  quality: (f) => (f.qualityList || []).map((v) => ({ v: v, zh: "Q " + v })),
  preset: (f) => f.presetList,
  encoder: (f) => f.encList,
  backend: (f) => f.backendList,
  position: (f) => f.positionList,
  rc: (f) => f.rcList,
  vddOffMode: (f) => f.vddOffModeList,
  autoStreamWait: () => WAIT_CHOICES.map((v) => ({ v: v, zh: waitLabel(v) })),
};

function itemLabel(x) {
  if (x && typeof x === "object") return x.zh || x.label || x.v;
  return String(x);
}
function itemValue(x) { return (x && typeof x === "object") ? x.v : x; }

function bindSelects() {
  for (const el of $$(".sel[data-k]")) {
    if (el.dataset.selBound) continue;
    el.dataset.selBound = "1";
    el.addEventListener("mousedown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const f = (S.snap && S.snap.form) || {};
      const get = LISTS[el.dataset.k];
      if (!get) return;
      const items = get(f) || [];
      const cur = el.dataset.k === "res"
        ? ((f.custom && f.resCustom) || f.res) : f[el.dataset.k];
      openPop(el, items.map((x) => ({
        label: itemLabel(x),
        value: itemValue(x),
        on: String(itemValue(x)) === String(cur),
      })), (v) => applySet(el.dataset.k, v));
    });
  }
}

/* ------------------------------------------------------------------ window */
function bindWindow() {
  const tb = $("#tb");
  tb.addEventListener("mousedown", (e) => {
    if (e.button !== 0 || e.target.closest(".wbtn")) return;
    e.preventDefault();
    call("drag", 2);
  });
  tb.addEventListener("dblclick", (e) => {
    if (e.target.closest(".wbtn")) return;
    call("win", "dbl");
  });
  tb.addEventListener("contextmenu", (e) => {
    if (e.target.closest(".wbtn")) return;
    e.preventDefault();
    call("win", "menu");
  });
  $("#btnMin").onclick = () => call("win", "min");
  $("#btnMax").onclick = () => call("win", "max");
  $("#btnClose").onclick = async () => {
    const r = await call("win", "close");
    if (r === "ask") askClose();
  };
  $("#btnMenu").onclick = () => showView(S.view === "settings" ? "main" : "settings");
}

/* ---------------------------------------------------------------- settings */
const NAV = [
  ["picture", "画面"],
  ["codec", "编码与画质"],
  ["device", "设备"],
  ["boot", "启动与退出"],
  ["notify", "通知"],
  ["look", "外观"],
  ["manual", "使用说明"],
  ["about", "关于"],
];

function showView(v) {
  closePop();
  S.view = v;
  $("#main").classList.toggle("hidden", v !== "main");
  $("#settings").classList.toggle("hidden", v !== "settings");
  const btnMenu = $("#btnMenu");
  if (btnMenu) btnMenu.classList.toggle("active", v === "settings");
  if (v === "settings") renderNav();
}

function renderNav() {
  const nav = $("#nav");
  nav.innerHTML = "";
  for (const [k, label] of NAV) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "navitem" + (k === S.page ? " on" : "");
    b.innerHTML = (ICONS[k] || "") + "<span>" + label + "</span>";
    b.onclick = () => { S.page = k; renderNav(); renderPage(); };
    nav.appendChild(b);
  }
  renderPage();
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function section(title) {
  const wrap = el("div", "sec");
  wrap.appendChild(el("div", "sec-title", title));
  const card = el("div", "sec-card");
  wrap.appendChild(card);
  wrap.card = card;
  return wrap;
}

function settingRow(label, desc, ctrlEl) {
  const row = el("div", "srow");
  const txt = el("div", "srow-text");
  txt.appendChild(el("div", "srow-lab", label));
  if (desc) txt.appendChild(el("div", "srow-desc", desc));
  row.appendChild(txt);
  if (ctrlEl) {
    const ctrl = el("div", "srow-ctrl");
    ctrl.appendChild(ctrlEl);
    row.appendChild(ctrl);
  }
  return row;
}

function stackRow(label, desc, contentEl) {
  const row = el("div", "srow stack");
  if (label || desc) {
    const txt = el("div", "srow-text");
    if (label) txt.appendChild(el("div", "srow-lab", label));
    if (desc) txt.appendChild(el("div", "srow-desc", desc));
    row.appendChild(txt);
  }
  if (contentEl) row.appendChild(contentEl);
  return row;
}

function switchRow(label, desc, on, onChange) {
  const row = el("label", "srow switch-row");
  const txt = el("div", "srow-text");
  txt.appendChild(el("div", "srow-lab", label));
  if (desc) txt.appendChild(el("div", "srow-desc", desc));
  row.appendChild(txt);

  const sw = el("span", "md-switch");
  const inp = document.createElement("input");
  inp.type = "checkbox";
  inp.checked = !!on;
  inp.onchange = () => onChange(inp.checked);
  const track = el("span", "md-switch-track");
  sw.append(inp, track);
  row.appendChild(sw);
  return row;
}

function segControl(options, cur, onPick, full = false) {
  const seg = el("div", "seg" + (full ? " full" : ""));
  for (const [val, label] of options) {
    const on = String(val) === String(cur);
    const b = el("button", "seg-btn" + (on ? " on" : ""));
    b.type = "button";
    b.innerHTML = (on ? ICONS.check : "") + "<span>" + label + "</span>";
    b.onclick = () => { if (!on) onPick(val); };
    seg.appendChild(b);
  }
  return seg;
}

function radioRow(name, value, cur, label, onPick) {
  const row = el("label", "srow radio-row");
  const txt = el("div", "srow-text");
  txt.appendChild(el("div", "srow-lab", label));
  row.appendChild(txt);
  const i = document.createElement("input");
  i.type = "radio";
  i.className = "md-radio";
  i.name = name;
  i.value = value;
  i.checked = String(value) === String(cur);
  i.onchange = () => onPick(value);
  row.appendChild(i);
  return row;
}

function selectBox(key, text) {
  const d = el("button", "sel");
  d.type = "button";
  d.dataset.k = key;
  d.setAttribute("aria-haspopup", "listbox");
  d.appendChild(el("b", null, text));
  const ic = document.createElement("span");
  ic.innerHTML = ICONS.chevron;
  d.appendChild(ic.firstChild);
  return d;
}

function labelOf(list, v) {
  for (const it of (list || [])) if (String(itemValue(it)) === String(v)) return itemLabel(it);
  return String(v);
}

function renderPage() {
  const box = $("#pages");
  box.innerHTML = "";
  const f = (S.snap && S.snap.form) || {};
  if (S.page === "picture") renderPicture(box, f);
  else if (S.page === "codec") renderCodec(box, f);
  else if (S.page === "device") renderDevice(box, f);
  else if (S.page === "boot") renderBoot(box, f);
  else if (S.page === "notify") renderNotify(box, f);
  else if (S.page === "look") renderLook(box, f);
  else if (S.page === "manual") renderManual(box, f);
  else if (S.page === "about") renderAbout(box, f);
  bindSelects();
  bindInputs();
}

function renderPicture(box, f) {
  const s1 = section("显示模式");
  s1.card.appendChild(settingRow(
    "投屏模式",
    "扩展显示器会新增一块独立屏幕；镜像则直接复制当前主屏",
    segControl([["extend", "扩展显示器"], ["mirror", "镜像桌面"]], f.mode, (v) => applySet("mode", v))
  ));
  s1.card.appendChild(switchRow(
    "跟着手机面板走（推荐）",
    "连接时自动按手机或平板屏幕比例与刷新率对齐",
    f.matchPhone,
    (on) => applySet("matchPhone", on)
  ));
  box.appendChild(s1);

  const s2 = section("屏幕尺寸与刷新率");
  s2.card.appendChild(settingRow(
    "分辨率",
    "仅列出虚拟显示驱动声明支持的模式，或选择自定义",
    selectBox("res", f.custom ? (f.resCustom || "自定义") : f.res)
  ));
  if (f.custom) {
    const w = el("div", "dual");
    const iw = el("input", "inp"); iw.value = f.w; iw.dataset.k = "w"; iw.setAttribute("aria-label", "宽度");
    const ih = el("input", "inp"); ih.value = f.h; ih.dataset.k = "h"; ih.setAttribute("aria-label", "高度");
    w.append(iw, el("span", "x", "×"), ih);
    s2.card.appendChild(settingRow("自定义尺寸", "单位：像素（px）", w));
  }
  const hz = el("div", "dual");
  hz.appendChild(selectBox("hz", f.hz + " Hz"));
  hz.appendChild(selectBox("fps", f.fps + " fps"));
  s2.card.appendChild(settingRow("刷新率 / 编码帧率", "虚拟屏刷新率与视频编码帧率", hz));
  box.appendChild(s2);

  const s3 = section("屏幕位置");
  s3.card.appendChild(settingRow(
    "虚拟屏位置",
    "决定鼠标从主屏哪一侧滑入扩展屏",
    selectBox("position", labelOf(f.positionList, f.position))
  ));
  if (f.position === "custom") {
    const w = el("div", "dual");
    const ix = el("input", "inp"); ix.value = f.posX; ix.dataset.k = "posX"; ix.setAttribute("aria-label", "X 坐标");
    const iy = el("input", "inp"); iy.value = f.posY; iy.dataset.k = "posY"; iy.setAttribute("aria-label", "Y 坐标");
    w.append(el("span", "x", "X"), ix, el("span", "x", "Y"), iy);
    s3.card.appendChild(settingRow("自定义坐标", "相对主屏左上角的桌面偏移坐标", w));
  }
  box.appendChild(s3);
}

function renderCodec(box, f) {
  const s1 = section("编码器");
  s1.card.appendChild(settingRow(
    "视频编码器",
    "优先使用独立显卡硬件编码（NVENC / AMF）以降低 CPU 占用",
    selectBox("encoder", labelOf(f.encList, f.encoder))
  ));
  s1.card.appendChild(settingRow(
    "编码预设",
    "速度与压缩率平衡档位",
    selectBox("preset", f.preset)
  ));
  box.appendChild(s1);

  const s2 = section("码率与画质");
  s2.card.appendChild(settingRow(
    "码率控制",
    "VBR 适合办公桌面，CBR 在高速动态画面下更稳定",
    selectBox("rc", labelOf(f.rcList, f.rc))
  ));
  s2.card.appendChild(settingRow(
    "码率上限",
    "VBR 模式下为峰值上限，静止桌面几乎不占带宽",
    selectBox("bitrate", f.bitrate + " Mbps")
  ));
  s2.card.appendChild(settingRow(
    "画质参数（Q）",
    "数值越小画质越锐利，18–20 接近视觉无损",
    selectBox("quality", "Q " + f.quality)
  ));
  box.appendChild(s2);
}

function renderDevice(box, f) {
  const s1 = section("采集与触控");
  s1.card.appendChild(settingRow(
    "画面采集方式",
    "自动优先走原生零拷贝采集器，不可用时回落 ffmpeg",
    selectBox("backend", labelOf(f.backendList, f.backend))
  ));
  s1.card.appendChild(switchRow(
    "显示鼠标指针",
    "原生采集会直接合成光标并自动去除周边黑底",
    f.drawMouse,
    (on) => applySet("drawMouse", on)
  ));
  s1.card.appendChild(switchRow(
    "手机触摸控制电脑鼠标",
    "投屏中可随时开关，不影响视频流连接",
    f.touch,
    (on) => applySet("touch", on)
  ));
  s1.card.appendChild(switchRow(
    "每次重新安装手机端 APK",
    "开启后每次开始投屏都会强制覆盖安装随包 APK",
    f.reinstallApk,
    (on) => applySet("reinstallApk", on)
  ));
  box.appendChild(s1);

  const s2 = section("虚拟显示器驱动");
  const dispText = S.snap ? (S.snap.display || "未检测到虚拟显示器") : "—";
  s2.card.appendChild(settingRow("当前显示器状态", dispText, null));
  const btns = el("div", "btns");
  const b1 = el("button", "btn tonal-accent", "安装 / 修复驱动");
  b1.type = "button";
  b1.onclick = () => call("act", "installDriver");
  const b2 = el("button", "btn tonal", "卸载驱动");
  b2.type = "button";
  b2.onclick = () => call("act", "uninstallDriver");
  btns.append(b1, b2);
  s2.card.appendChild(stackRow(null, "安装或修复会请求一次管理员权限（UAC），完成后无需重启电脑", btns));
  box.appendChild(s2);

  const s3 = section("诊断与工具");
  const grid = el("div", "tool-grid");
  const tip = el("div", "dnote", "诊断不弹窗：点击即在后台运行，过程和结果实时输出在主界面的运行日志中。");
  const diag = (icon, label, action, busy, span2 = false) => {
    const b = el("button", "tool-btn" + (span2 ? " span2" : ""));
    b.type = "button";
    const lbl = el("span", null, label);
    b.innerHTML = icon;
    b.appendChild(lbl);
    b.onclick = async () => {
      if (b.dataset.on === "1") return;
      b.dataset.on = "1";
      b.classList.add("busy");
      lbl.textContent = busy;
      tip.textContent = "已开始：" + label + "。请返回主界面查看运行日志输出。";
      try { await call("act", action); } catch (e) {}
      setTimeout(() => {
        b.dataset.on = "0";
        b.classList.remove("busy");
        lbl.textContent = label;
      }, 3500);
    };
    return b;
  };
  grid.append(
    diag(ICONS.speed, "测一下数据线速度", "linkspeed", "正在测速…"),
    diag(ICONS.diag, "诊断连接", "diagnose", "正在诊断…"),
    diag(ICONS.cursor, "光标绘制检测", "cursorCheck", "正在检测…"),
    diag(ICONS.clean, "清理残留的虚拟屏", "cleanupOrphans", "正在清理…"),
    diag(ICONS.powerOff, "彻底关闭虚拟屏", "vddOff", "正在关闭…"),
    diag(ICONS.usb, "安装 USB 驱动", "installUsbDriver", "正在打开…"),
    diag(ICONS.apk, "重装手机端 App", "installApk", "正在安装…", true)
  );
  const toolWrap = el("div", "srow stack");
  toolWrap.append(grid, tip);
  s3.card.appendChild(toolWrap);
  box.appendChild(s3);
}

function renderBoot(box, f) {
  const s1 = section("开机启动");
  s1.card.appendChild(switchRow(
    "开机自动启动 DroidExtend",
    "登录后自动在后台运行程序",
    f.autostart,
    (on) => applySet("autostart", on)
  ));
  s1.card.appendChild(switchRow(
    "开机后自动开始投屏",
    "检测到手机接入后自动拉起虚拟屏并开始投屏",
    f.autoStream,
    (on) => applySet("autoStream", on)
  ));
  s1.card.appendChild(settingRow(
    "等待手机超时时间",
    "开机自动投屏最多等待手机接入的时长",
    selectBox("autoStreamWait", waitLabel(f.autoStreamWait))
  ));
  box.appendChild(s1);

  const s2 = section("关闭窗口行为");
  s2.card.appendChild(settingRow(
    "点击关闭按钮时",
    "收进托盘可保持投屏不断开",
    segControl([["ask", "每次问我"], ["tray", "收进托盘"], ["quit", "直接退出"]],
      f.closeAction, (x) => applySet("closeAction", x))
  ));
  box.appendChild(s2);

  const s3 = section("退出时对虚拟屏的处理");
  for (const it of (f.vddOffModeList || [])) {
    s3.card.appendChild(radioRow("vddOffMode", it.v, f.vddOffMode, it.zh,
      (x) => applySet("vddOffMode", x)));
  }
  box.appendChild(s3);
}

function renderNotify(box, f) {
  const s1 = section("Windows 系统通知");
  const cur = f.notify || {};
  s1.card.appendChild(switchRow(
    "启用系统通知",
    "窗口收进托盘时仍通过 Windows 通知中心提醒关键状态",
    cur.master,
    (on) => applySet("notify", Object.assign({}, cur, { master: on }))
  ));

  const testBtn = el("button", "btn tonal", "发一条测试通知");
  testBtn.type = "button";
  testBtn.onclick = () => call("act", "testNotify");
  s1.card.appendChild(settingRow("通知连通性测试", "若收不到通知，请检查 Windows 专注助手或应用通知权限", testBtn));
  box.appendChild(s1);

  const s2 = section("通知事件分类");
  const kinds = [
    ["stream", "开机自动投屏开始"],
    ["manual", "手动点击开始投屏"],
    ["fail", "投屏失败或意外中断"],
    ["driver", "虚拟显示器驱动事件"],
    ["apk", "手机端 App 需要更新"],
    ["misc", "其它提示（等待设备、测速等）"],
  ];
  for (const [k, label] of kinds) {
    s2.card.appendChild(switchRow(label, null, !!cur[k], (on) => {
      const nv = Object.assign({}, cur);
      nv[k] = on;
      applySet("notify", nv);
    }));
  }
  box.appendChild(s2);
}

function renderLook(box, f) {
  const s1 = section("外观主题");
  s1.card.appendChild(settingRow(
    "界面颜色模式",
    "浅色通透或深色克制，均采用低饱和度 Material 表面层级",
    segControl([["auto", "跟随系统"], ["light", "浅色"], ["dark", "深色"]],
      f.theme, (x) => applySet("theme", x))
  ));
  box.appendChild(s1);
}

function renderManual(box) {
  const s1 = section("快速上手三步");
  const steps = el("div", "step-list");
  const list = [
    "手机或平板上安装 DroidExtend App —— 首次点击开始投屏时电脑端会自动推送安装。",
    "使用支持数据传输的 USB 线连接电脑，并在手机开发者选项中开启并允许 USB 调试。",
    "返回主界面点击「开始投屏」。若尚未安装虚拟显示器驱动，请先在「设备」页点击一次安装。",
  ];
  list.forEach((text, idx) => {
    const item = el("div", "step-item");
    item.appendChild(el("span", "step-num", String(idx + 1)));
    item.appendChild(el("div", "step-txt", text));
    steps.appendChild(item);
  });
  s1.card.appendChild(steps);
  box.appendChild(s1);

  const s2 = section("完整文档与支持");
  const b = el("div", "btns");
  const open = el("button", "btn primary", "打开使用说明");
  open.type = "button";
  open.onclick = () => openDoc("manual");
  const home = el("button", "btn tonal", "项目主页");
  home.type = "button";
  home.onclick = () => call("act", "open_url", { url: "https://github.com/Blank2007/DroidExtend" });
  const iss = el("button", "btn tonal", "反馈问题");
  iss.type = "button";
  iss.onclick = () => call("act", "open_url", { url: "https://github.com/Blank2007/DroidExtend/issues" });
  b.append(open, home, iss);
  s2.card.appendChild(stackRow(
    "进阶指南",
    "画质与延迟取舍、连不上排查方法、触摸手势与托盘行为均收录在完整说明中。",
    b
  ));
  box.appendChild(s2);
}

function renderAbout(box) {
  const s1 = section("版本信息");
  s1.card.appendChild(settingRow(
    "DroidExtend " + ((S.snap && S.snap.version) || ""),
    "手机端 App 随主程序一起分发，连接时自动校验并更新",
    null
  ));
  const b1 = el("div", "btns");
  const log = el("button", "btn tonal", "更新日志");
  log.type = "button";
  log.onclick = () => openDoc("changelog");
  const abt = el("button", "btn tonal", "关于本程序");
  abt.type = "button";
  abt.onclick = () => openDoc("about");
  b1.append(log, abt);
  s1.card.appendChild(stackRow(null, null, b1));
  box.appendChild(s1);

  const s2 = section("文件目录与开源许可");
  const dirs = el("div", "btns");
  for (const [label, which] of [["打开程序目录", "root"], ["打开配置目录", "config"]]) {
    const b = el("button", "btn tonal", label);
    b.type = "button";
    b.onclick = () => call("act", "openDir", { which });
    dirs.appendChild(b);
  }
  const lic = el("button", "btn tonal", "第三方组件许可");
  lic.type = "button";
  lic.onclick = () => openDoc("license");
  dirs.appendChild(lic);
  s2.card.appendChild(stackRow(
    "本地目录与组件声明",
    "包含虚拟显示器驱动（MIT）、FFmpeg（GPL）、adb（Apache）等组件许可原文。",
    dirs
  ));
  box.appendChild(s2);

  const s3 = section("项目链接与隐私");
  const links = el("div", "btns");
  const LINKS = [
    ["GitHub 仓库", "https://github.com/Blank2007/DroidExtend"],
    ["问题反馈", "https://github.com/Blank2007/DroidExtend/issues"],
    ["使用说明", "https://github.com/Blank2007/DroidExtend#readme"],
  ];
  for (const [label, url] of LINKS) {
    const a = el("button", "btn tonal", label);
    a.type = "button";
    a.onclick = () => call("act", "open_url", { url });
    links.appendChild(a);
  }
  s3.card.appendChild(stackRow("在线资源", null, links));

  const b5 = el("div", "btns");
  const pv = el("button", "btn tonal", "隐私政策与使用条款");
  pv.type = "button";
  pv.onclick = () => openDoc("privacy");
  const dn = el("button", "btn tonal-accent", "请作者喝杯奶茶");
  dn.type = "button";
  dn.onclick = () => openDonate();
  b5.append(pv, dn);
  s3.card.appendChild(stackRow(
    "隐私承诺与支持",
    "所有画面与输入数据仅在本机与手机之间经 USB 传输，不收集、不上传任何内容。",
    b5
  ));
  box.appendChild(s3);

  const s4 = section("维护与重置");
  const reset = el("button", "btn danger", "重置设置");
  reset.type = "button";
  reset.onclick = () => call("act", "resetSettings");
  s4.card.appendChild(settingRow(
    "恢复默认参数",
    "清除已保存的 settings.json 并将画面、编码与启动选项还原为默认值",
    reset
  ));
  box.appendChild(s4);
}

/* -------------------------------------------------------------------- boot */
function bindInputs() {
  for (const e of $$("input[data-k]")) {
    if (e.dataset.bound) continue;
    e.dataset.bound = "1";
    e.addEventListener("change", () => applySet(e.dataset.k, e.value));
  }
}

document.addEventListener("mousedown", (e) => {
  if (!e.target.closest("#pop") && !e.target.closest(".sel")) closePop();
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (S.pop) { closePop(); return; }
    const m = document.querySelector(".modal[data-dismiss='1']");
    if (m) m.remove();
  }
});

window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
  const theme = S.snap && S.snap.form && S.snap.form.theme;
  if (theme === "auto") applyThemeClass("auto");
});

function initApp() {
  showView("main");
  setTimeout(() => {
    const a = document.activeElement;
    if (a && a.blur) a.blur();
  }, 0);
  askTermsIfNeeded().catch(() => {});
  bindWindow();
  bindSelects();
  bindInputs();
  $("#btnBack").onclick = () => showView("main");
  $("#btnDone").onclick = () => showView("main");
  $("#btnStart").onclick = () => call("act", "start");
  $("#btnStop").onclick = () => call("act", "stop");

  for (const b of $$(".lact")) {
    b.onclick = () => {
      const a = b.dataset.act;
      if (a === "clearLog") { $("#logBody").innerHTML = ""; return; }
      if (a === "copyLog") {
        const text = $("#logBody").innerText;
        if (navigator.clipboard) navigator.clipboard.writeText(text).catch(() => {});
        const span = b.querySelector("span");
        b.classList.add("copied");
        if (span) span.textContent = "已复制";
        clearTimeout(b._t);
        b._t = setTimeout(() => {
          b.classList.remove("copied");
          if (span) span.textContent = "复制";
        }, 1500);
        return;
      }
      if (a === "saveLog") { call("act", "saveLog"); return; }
      const lg = $(".logwrap");
      const on = lg.classList.toggle("expanded");
      b.innerHTML = (on ? ICONS.collapse : ICONS.expand) + "<span>" + (on ? "收起" : "展开") + "</span>";
    };
  }
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) pump(true);
  });
  pump(true);
  setInterval(() => { if (!document.hidden) pump(); }, 500);
}

window.addEventListener("pywebviewready", initApp);

/* ------------------------------------------------------------------ modals */
async function askTermsIfNeeded() {
  const snap = await call("snapshot");
  if (!snap || !snap.terms) return;
  const d = await call("act", "privacy");
  const wrap = el("div", "modal");
  const box = el("div", "box big");
  box.appendChild(el("div", "ttl", (d && d.title) || "使用条款与隐私说明"));
  box.appendChild(el("div", "msg", "第一次使用前请阅读以下条款，同意后将不再弹出。"));
  const body = el("div", "docbody");
  body.textContent = (d && d.body) || "";
  box.appendChild(body);
  const acts = el("div", "acts");
  const no = el("button", "btn ghost", "不同意，退出");
  no.type = "button";
  no.onclick = () => call("act", "quit");
  const yes = el("button", "btn primary", "同意并继续");
  yes.type = "button";
  yes.onclick = async () => {
    yes.disabled = true;
    await call("act", "acceptTerms");
    wrap.remove();
  };
  acts.append(no, yes);
  box.appendChild(acts);
  wrap.appendChild(box);
  document.body.appendChild(wrap);
}

function askClose() {
  const wrap = el("div", "modal");
  wrap.dataset.dismiss = "1";
  const box = el("div", "box");
  box.appendChild(el("div", "ttl", "关闭 DroidExtend"));
  box.appendChild(el("div", "msg", "要把窗口收进系统托盘（保持投屏继续），还是直接退出程序？"));
  const opt = el("label", "opt");
  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.className = "md-chk";
  opt.append(cb, el("span", null, "记住这个选择"));
  box.appendChild(opt);
  const acts = el("div", "acts");
  const done = async (how) => {
    wrap.remove();
    if (cb.checked) {
      await call("act", "set", { field: "closeAction", value: how === "quit" ? "quit" : "tray" });
    }
    if (how === "quit") call("act", "quit");
    else call("win", "tray");
  };
  const cancel = el("button", "btn ghost", "取消");
  cancel.type = "button";
  cancel.onclick = () => wrap.remove();
  const tray = el("button", "btn tonal", "收进托盘");
  tray.type = "button";
  tray.onclick = () => done("tray");
  const quit = el("button", "btn primary", "直接退出");
  quit.type = "button";
  quit.onclick = () => done("quit");
  acts.append(cancel, tray, quit);
  box.appendChild(acts);
  wrap.appendChild(box);
  wrap.onmousedown = (e) => { if (e.target === wrap) wrap.remove(); };
  document.body.appendChild(wrap);
}

async function openDoc(which) {
  const d = which === "privacy" ? await call("act", "privacy")
    : await call("act", "doc", { which });
  if (!d || !d.body) return;
  const wrap = el("div", "modal");
  wrap.dataset.dismiss = "1";
  const box = el("div", "box big");
  const head = el("div", "dh");
  head.appendChild(el("div", "ttl", d.title || ""));
  const x = el("button", "icon-btn");
  x.type = "button";
  x.setAttribute("aria-label", "关闭");
  x.innerHTML = ICONS.close;
  x.onclick = () => wrap.remove();
  head.appendChild(x);
  box.appendChild(head);
  const body = el("div", "docbody");
  body.textContent = d.body;
  box.appendChild(body);
  const acts = el("div", "acts");
  for (const [label, url] of (d.links || [])) {
    const b = el("button", "btn tonal", label);
    b.type = "button";
    b.onclick = () => call("act", "open_url", { url });
    acts.appendChild(b);
  }
  const close = el("button", "btn primary", "关闭");
  close.type = "button";
  close.onclick = () => wrap.remove();
  acts.appendChild(close);
  box.appendChild(acts);
  wrap.appendChild(box);
  wrap.onmousedown = (e) => { if (e.target === wrap) wrap.remove(); };
  document.body.appendChild(wrap);
}

function openDonate() {
  const wrap = el("div", "modal");
  wrap.dataset.dismiss = "1";
  const box = el("div", "box big");
  const head = el("div", "dh");
  head.appendChild(el("div", "ttl", "请作者喝杯奶茶"));
  const x = el("button", "icon-btn");
  x.type = "button";
  x.setAttribute("aria-label", "关闭");
  x.innerHTML = ICONS.close;
  x.onclick = () => wrap.remove();
  head.appendChild(x);
  box.appendChild(head);
  const msg = el("div", "msg");
  msg.textContent = "DroidExtend 免费、没有广告、没有内购、没有功能锁，代码全在 GitHub 上。"
    + "如果它帮你省下了一块便携屏，或者只是觉得好用，可以请作者喝一杯奶茶，"
    + "或者资助一点 token —— 这个项目确实是 AI 写的，token 就是它的电费。"
    + "不捐也完全没问题，功能一个都不会少。";
  box.appendChild(msg);
  const row = el("div", "qr");
  for (const [file, label] of [["assets/donate-wechat.png", "微信支付"],
                               ["assets/donate-alipay.png", "支付宝"]]) {
    const cell = el("div", "qrc");
    const img = el("img");
    img.src = file;
    img.alt = label;
    cell.append(img, el("div", "qrcap", label));
    row.appendChild(cell);
  }
  box.appendChild(row);
  const acts = el("div", "acts");
  const ok = el("button", "btn primary", "关闭");
  ok.type = "button";
  ok.onclick = () => wrap.remove();
  acts.appendChild(ok);
  box.appendChild(acts);
  wrap.appendChild(box);
  wrap.onmousedown = (e) => { if (e.target === wrap) wrap.remove(); };
  document.body.appendChild(wrap);
}

let askSeen = 0;
function offerAsk(a) {
  if (!a || !a.id || a.id === askSeen) return;
  if (!document.getElementById("btnStart")) return;
  askSeen = a.id;
  const p = a.payload || {};
  const wrap = el("div", "modal");
  const box = el("div", "box");
  box.appendChild(el("div", "ttl", "手机端 App 需要更新"));
  const msg = el("div", "msg");
  msg.textContent = "手机上是 " + (p.old || "旧版本") + "，程序里带的是 "
    + (p.name || p.new || "新版本") + "。更新会先卸载旧版本再安装，手机上的偏好设置不会丢失。";
  box.appendChild(msg);
  const acts = el("div", "acts");
  const no = el("button", "btn ghost", "这次不更新");
  no.type = "button";
  no.onclick = () => {
    wrap.remove();
    call("act", "answer", { id: a.id, ok: false });
  };
  const yes = el("button", "btn primary", "立即更新");
  yes.type = "button";
  yes.onclick = () => {
    wrap.remove();
    call("act", "answer", { id: a.id, ok: true });
  };
  acts.append(no, yes);
  box.appendChild(acts);
  wrap.appendChild(box);
  document.body.appendChild(wrap);
}
