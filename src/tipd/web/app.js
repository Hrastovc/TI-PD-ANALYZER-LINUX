"use strict";
const $ = id => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const NOISE = new Set(["GoodCRC", "Ping"]);
const ROW = 24;

let gen = 0, events = [], shown = [], state = {}, status = {}, findings = [], selected = -1;
let T = [], CH = [[], [], [], [], []];                    // time; VBUS mV, IBUS mA, CC1, CC2 receptacle, CC2 plug
let view = null, follow = true, hover = null, dirty = true, tab = "findings", stick = true;

// ---- server connection ----------------------------------------------------------------------
function connect() {
  const es = new EventSource("api/stream");
  es.onmessage = m => receive(JSON.parse(m.data));
  es.onerror = () => { es.close(); showError("Lost the connection to tipd. Retrying."); setTimeout(connect, 1500); gen = 0; };
}

function receive(d) {
  if (d.gen !== gen) {
    gen = d.gen; events = []; shown = []; T = []; CH = [[], [], [], [], []]; view = null; follow = true; stick = true; selected = -1;
    $("detail").replaceChildren();
  }
  for (const r of d.vitals || []) { T.push(r[0]); for (let c = 0; c < 5; c++) CH[c].push(r[c + 1]); }
  if (d.events) { events.push(...d.events); filter(d.events); }
  ({state, status, findings} = d);
  dirty = true;
}

async function post(path, body) {
  showError("");
  const r = await fetch("api/" + path, {method: "POST", headers: {"X-Tipd": "1"}, body});
  const d = await r.json().catch(() => ({error: r.statusText}));
  if (d.error) showError(d.error);
  return !d.error;
}

let localError = "";
function showError(t) { localError = t; dirty = true; }

// ---- header and tiles -----------------------------------------------------------------------
const num = (x, d) => x == null ? "–" : x.toFixed(d);

function drawHeader() {
  const on = !!status.running, a = status.analyzer || {};
  $("rec").classList.toggle("on", on);
  $("rec-label").textContent = on ? "Stop" : "Record";
  $("open").disabled = on;
  $("name").textContent = status.name || "";
  $("device").textContent = a.firmware ? `Analyzer firmware ${a.firmware}` + (a.passive ? "" : `, ${a.mode}`) : "";
  const err = localError || status.error || "";
  $("error").hidden = !err; $("error").textContent = err;
  document.title = (on ? "● " : "") + (state.vbus_mv != null ? num(state.vbus_mv / 1000, 2) + " V – " : "") + "tipd";
}

function tile(label, value, note) { const t = el("div", "tile"); t.append(el("span", "", label), el("b", "", value), el("small", "", note || " ")); t.title = `${value} ${note || ""}`; return t; }

function drawTiles() {
  const s = state, c = s.contract, dp = s.dp, cable = (s.identity || {})["SOP'"];
  const span = f => { const [a, b] = bounds(); let lo = Infinity, hi = -Infinity; for (let i = a; i < b; i++) { const x = CH[f][i]; if (x < lo) lo = x; if (x > hi) hi = x; } return lo <= hi ? `${num(lo / 1000, 2)} to ${num(hi / 1000, 2)} in view` : ""; };
  const v = s.vbus_mv == null;
  $("tiles").replaceChildren(
    tile("VBUS", v ? "–" : num(s.vbus_mv / 1000, 2) + " V", span(0)),
    tile("Current", v ? "–" : num(s.vbus_ma / 1000, 3) + " A", span(1)),
    tile("Power", v ? "–" : num(s.power_mw / 1000, 2) + " W", v ? "" : num(s.energy_mwh, 1) + " mWh in total"),
    tile("Contract", c ? c.text : "none seen", c ? `up to ${num(c.limit_ma / 1000, 2)} A${s.epr ? ", EPR" : ""}` : s.vbus_mv > 5800 ? "negotiated before the capture" : ""),
    tile("CC", s.cc ? s.cc.join(" / ") : v ? "–" : `${num(s.cc1_mv / 1000, 2)} / ${num(s.cc2_mv / 1000, 2)} V`, "CC1 / CC2"),
    tile("Cable", cable ? `${cable.max_ma ? cable.max_ma / 1000 + " A" : cable.type}` : "not identified", cable ? `${cable.vendor || ""} ${cable.speed || ""}` : "asked for only when plugged in"),
    tile("Alt mode", dp && dp.pin ? `DP ${dp.lanes} lanes` : (s.active_modes || []).map(m => m.split(" (")[0]).join(", ") || s.usb_mode || "none seen",
      dp && "hpd" in dp ? `${dp.pin ? `pin ${dp.pin}, ` : ""}HPD ${dp.hpd ? "high" : "low"}, ${dp.irqs} IRQ` : ""));
}

// ---- chart ----------------------------------------------------------------------------------
const cv = $("plot"), g = cv.getContext("2d");
const STRIPS = [
  {name: "VBUS", unit: "V", series: [[0, "--v", "VBUS"]], min: 5.5, zero: true},
  {name: "Current", unit: "A", series: [[1, "--i", "Current"]], min: 0.2},
  {name: "CC", unit: "V", series: [[2, "--cc1", "CC1"], [3, "--cc2", "CC2"]], min: 2, zero: true},
];
const PAD = {l: 52, r: 12}, LANE = 18, AXIS = 20;
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const end = () => Math.max(state.t || 0, T.length ? T[T.length - 1] : 0, 1);
const range = () => view || [Math.min(0, T.length ? T[0] : 0), end()];
const lower = (a, x) => { let l = 0, h = a.length; while (l < h) { const m = l + h >> 1; a[m] < x ? l = m + 1 : h = m; } return l; };
const bounds = () => { const [a, b] = range(); return [Math.max(0, lower(T, a) - 1), Math.min(T.length, lower(T, b) + 1)]; };
const X = t => { const [a, b] = range(); return PAD.l + (t - a) / (b - a) * (cv.clientWidth - PAD.l - PAD.r); };
const timeAt = x => { const [a, b] = range(); return a + (x - PAD.l) / (cv.clientWidth - PAD.l - PAD.r) * (b - a); };

function step(span, n) { const raw = span / n, p = 10 ** Math.floor(Math.log10(raw)); return [1, 2, 5, 10].map(k => k * p).find(s => s >= raw); }

function drawChart() {
  const w = cv.clientWidth, h = cv.clientHeight, dpr = devicePixelRatio || 1;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
  g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
  if (follow && status.running && view) { const len = view[1] - view[0], e = end(); view = [e - len, e]; }
  const [t0, t1] = range(), ink = css("--ink"), ink2 = css("--ink2"), line = css("--line"), [i0, i1] = bounds();
  g.font = "12px system-ui,sans-serif"; g.textBaseline = "middle"; g.lineJoin = "round";
  const sh = (h - LANE - AXIS) / STRIPS.length;
  // time grid
  const st = step(t1 - t0, Math.max(3, w / 130)), dec = Math.max(0, -Math.floor(Math.log10(st) + 1e-9));
  g.textAlign = "center";
  for (let t = Math.ceil(t0 / st) * st; t <= t1; t += st) {
    const x = X(t); g.strokeStyle = line; g.lineWidth = 1; g.beginPath(); g.moveTo(x, LANE); g.lineTo(x, h - AXIS); g.stroke();
    if (x > PAD.l + 10 && x < w - 24) { g.fillStyle = ink2; g.fillText(t.toFixed(dec) + " s", x, h - AXIS / 2); }
  }
  // message lane
  g.textAlign = "right"; g.fillStyle = ink2; g.fillText("PD", PAD.l - 8, LANE / 2);
  let lastX = -9;
  for (let i = lower(eventTimes(), t0); i < events.length && events[i].t <= t1; i++) {
    const e = events[i], x = Math.round(X(e.t)) + .5; if (NOISE.has(e.name)) continue;
    if (x - lastX < 1 && !e.level) continue; lastX = x;
    g.strokeStyle = e.level === "error" ? css("--bad") : e.level ? css("--warn") : ink2; g.lineWidth = i === selected || e.level ? 2 : 1;
    g.beginPath(); g.moveTo(x, e.level ? 1 : 4); g.lineTo(x, LANE - 2); g.stroke();
  }
  STRIPS.forEach((s, k) => {
    const top = LANE + k * sh + 18, bot = LANE + (k + 1) * sh - 4;
    let lo = s.zero ? 0 : Infinity, hi = s.zero ? s.min * 1000 : -Infinity;
    for (const [c] of s.series) for (let i = i0; i < i1; i++) { const y = CH[c][i]; if (y < lo) lo = y; if (y > hi) hi = y; }
    if (lo > hi) { lo = 0; hi = s.min * 1000; }
    if (!s.zero) { if (hi - lo < s.min * 1000) { const m = (hi + lo) / 2; lo = m - s.min * 500; hi = m + s.min * 500; } }
    const pad = (hi - lo) * .06; hi += pad; if (!s.zero) lo -= pad;
    const Y = y => bot - (y - lo) / (hi - lo) * (bot - top), ys = step((hi - lo) / 1000, 2.5), yd = Math.max(0, -Math.floor(Math.log10(ys) + 1e-9));
    g.textAlign = "right";
    for (let y = Math.ceil(lo / 1000 / ys) * ys; y <= hi / 1000; y += ys) {
      const p = Math.round(Y(y * 1000)) + .5; g.strokeStyle = line; g.lineWidth = 1; g.beginPath(); g.moveTo(PAD.l, p); g.lineTo(w - PAD.r, p); g.stroke();
      g.fillStyle = ink2; g.fillText((Math.abs(y) < 1e-9 ? 0 : y).toFixed(yd), PAD.l - 8, p);
    }
    g.save(); g.beginPath(); g.rect(PAD.l, top - 2, w - PAD.l - PAD.r, bot - top + 4); g.clip();
    for (const [c, color] of s.series) {
      g.strokeStyle = css(color); g.lineWidth = 2; g.beginPath();
      const px = (w - PAD.l - PAD.r), many = i1 - i0 > px * 2; let pen = false;
      if (!many) for (let i = i0; i < i1; i++) { const gap = i > i0 && T[i] - T[i - 1] > .25; const x = X(T[i]), y = Y(CH[c][i]); pen && !gap ? g.lineTo(x, y) : g.moveTo(x, y); pen = true; }
      else for (let q = 0, i = i0; q < px && i < i1; q++) {      // min and max of every pixel column, so dips stay visible
        const lim = t0 + (q + 1) / px * (t1 - t0); let a = Infinity, b = -Infinity;
        for (; i < i1 && T[i] <= lim; i++) { const y = CH[c][i]; if (y < a) a = y; if (y > b) b = y; }
        if (a <= b) { pen ? g.lineTo(PAD.l + q, Y(b)) : g.moveTo(PAD.l + q, Y(b)); g.lineTo(PAD.l + q, Y(a)); pen = true; }
      }
      g.stroke();
    }
    g.restore();
    // strip title doubles as the legend
    g.textAlign = "left"; let lx = PAD.l + 8;
    const names = s.series.length > 1 ? s.series : [[0, s.series[0][1], `${s.name}`]];
    const items = names.map(([, color, n]) => [color, `${n} (${s.unit})`]);
    const total = items.reduce((a, [, t]) => a + g.measureText(t).width + 34, 0);
    g.fillStyle = css("--panel"); g.fillRect(PAD.l + 2, top - 18, total, 15);
    for (const [color, t] of items) { g.strokeStyle = css(color); g.lineWidth = 2; g.beginPath(); g.moveTo(lx, top - 10); g.lineTo(lx + 14, top - 10); g.stroke(); g.fillStyle = ink; g.fillText(t, lx + 20, top - 10); lx += g.measureText(t).width + 34; }
  });
  const mark = (t, color) => { const x = X(t); if (x < PAD.l || x > w - PAD.r) return; g.strokeStyle = color; g.lineWidth = 1; g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h - AXIS); g.stroke(); };
  if (selected >= 0 && events[selected]) mark(events[selected].t, css("--accent"));
  if (hover != null) mark(hover, ink2);
  $("range").textContent = T.length || events.length ? `${num(t0, 2)} to ${num(t1, 2)} s` : "";
  $("follow").setAttribute("aria-pressed", follow);
}

let times = [], timesGen = -1;
function eventTimes() { if (timesGen !== gen) { times = []; timesGen = gen; } while (times.length < events.length) times.push(events[times.length].t); return times; }

function drawTip(px, py) {
  const tip = $("tip"); if (hover == null || !T.length) { tip.hidden = true; return; }
  let i = lower(T, hover); if (i > 0 && (i >= T.length || hover - T[i - 1] < T[i] - hover)) i--;
  const rows = [["--v", num(CH[0][i] / 1000, 2) + " V", "VBUS"], ["--i", num(CH[1][i] / 1000, 3) + " A", "current"], ["", num(CH[0][i] * Math.abs(CH[1][i]) / 1e6, 2) + " W", "power"],
    ["--cc1", num(CH[2][i] / 1000, 2) + " V", "CC1"], ["--cc2", num(CH[3][i] / 1000, 2) + " V", "CC2"]];
  tip.replaceChildren(el("span", "hint", num(T[i], 3) + " s"), ...rows.map(([c, v, n]) => { const d = el("div"), k = el("i"); if (c) k.style.background = `var(${c})`; d.append(k, el("b", "", v), el("span", "", n)); return d; }));
  tip.hidden = false;
  const box = $("charts").clientWidth; tip.style.left = Math.max(0, px + 16 + tip.offsetWidth > box ? px - tip.offsetWidth - 16 : px + 16) + "px";
  tip.style.top = cv.offsetTop + Math.max(0, Math.min(py - 20, cv.clientHeight - tip.offsetHeight)) + "px";
}

function setView(a, b) {
  const e = end(), len = Math.min(Math.max(b - a, .002), e); a = Math.max(0, Math.min(a, e - len));
  view = len >= e ? null : [a, a + len]; follow = !view || a + len >= e - 1e-6; dirty = true;
}
cv.addEventListener("wheel", ev => { ev.preventDefault(); const t = timeAt(ev.offsetX), [a, b] = range(), k = Math.exp(ev.deltaY * .0015); setView(t - (t - a) * k, t + (b - t) * k); }, {passive: false});
const touches = new Map(); let moved = 0;
cv.addEventListener("pointerdown", ev => { cv.setPointerCapture(ev.pointerId); touches.set(ev.pointerId, ev.offsetX); moved = 0; });
cv.addEventListener("pointermove", ev => {
  const last = touches.get(ev.pointerId);
  if (last != null) {
    const [a, b] = range(), w = cv.clientWidth - PAD.l - PAD.r;
    if (touches.size === 1) { moved += Math.abs(ev.offsetX - last); if (moved > 4) { const d = (last - ev.offsetX) / w * (b - a); setView(a + d, b + d); } }
    else { const other = [...touches].find(([id]) => id !== ev.pointerId)[1], k = Math.abs(last - other) / Math.max(8, Math.abs(ev.offsetX - other)), t = timeAt(other); moved = 99; setView(t - (t - a) * k, t + (b - t) * k); }
    touches.set(ev.pointerId, ev.offsetX);
  }
  hover = timeAt(ev.offsetX); drawTip(ev.offsetX, ev.offsetY); dirty = true;
});
const release = ev => { if (touches.delete(ev.pointerId) && ev.type === "pointerup" && moved <= 4) nearest(timeAt(ev.offsetX)); };
cv.addEventListener("pointerup", release); cv.addEventListener("pointercancel", release);
cv.addEventListener("pointerleave", () => { hover = null; $("tip").hidden = true; dirty = true; });
function nearest(t) { let best = -1; for (const i of shown) if (best < 0 || Math.abs(events[i].t - t) < Math.abs(events[best].t - t)) best = i; if (best >= 0) select(best); }

// ---- message list (only visible rows exist in the page) ------------------------------------------
function passes(e) {
  const f = $("sop").value, q = $("search").value.trim().toLowerCase();
  if (!$("crc").checked && NOISE.has(e.name)) return false;
  if (f === "SOP" && e.sop !== "SOP" || f === "cable" && !/^SOP'/.test(e.sop) || f === "bad" && !e.level && !e.retry) return false;
  return !q || `${e.name} ${e.summary} ${e.from} ${e.sop}`.toLowerCase().includes(q);
}
function filter(fresh) { if (!fresh) shown = []; for (const e of fresh || events) if (passes(e)) shown.push(e.i); }
function refilter() { filter(); dirty = true; if (selected >= 0) reveal(); }

function drawList() {
  const list = $("list"); $("space").style.height = shown.length * ROW + "px";
  if (stick && status.running) list.scrollTop = shown.length * ROW;
  const a = Math.max(0, Math.floor(list.scrollTop / ROW) - 4), b = Math.min(shown.length, a + Math.ceil(list.clientHeight / ROW) + 8);
  $("rows").style.top = a * ROW + "px";
  $("rows").replaceChildren(...shown.slice(a, b).map((i, k) => {
    const e = events[i], prev = a + k > 0 ? events[shown[a + k - 1]] : null, dt = prev ? e.t - prev.t : 0;
    const r = el("div", ["row", e.from, e.level, NOISE.has(e.name) && "noise", i === selected && "sel"].filter(Boolean).join(" "));
    const m = el("span"); m.append(el("b", "", e.name), "  " + e.summary);
    if (e.retry) m.append(el("em", "", "retry")); if (e.acked === false) m.append(el("em", "", "no GoodCRC"));
    m.title = `${e.name} ${e.summary}`;
    r.append(el("span", "", e.t.toFixed(6)), el("span", "", !prev ? "" : dt < 1 ? (dt * 1000).toFixed(dt < .1 ? 2 : 1) + " ms" : dt.toFixed(2) + " s"), el("span", "", e.sop), el("span", "f-" + e.from, e.from), m);
    r.setAttribute("role", "option"); r.setAttribute("aria-selected", i === selected); r.onclick = () => select(i); return r;
  }));
  $("count").textContent = events.length ? `${shown.length} of ${events.length}` : "";
}
$("list").addEventListener("scroll", () => { const l = $("list"); stick = l.scrollTop + l.clientHeight >= l.scrollHeight - ROW; dirty = true; });
$("list").addEventListener("keydown", ev => {
  const d = {ArrowDown: 1, ArrowUp: -1, PageDown: 15, PageUp: -15}[ev.key]; if (!d) return; ev.preventDefault();
  const at = shown.indexOf(selected); select(shown[Math.max(0, Math.min(shown.length - 1, at < 0 ? 0 : at + d))]);
});
function reveal() { const k = shown.indexOf(selected), l = $("list"); if (k < 0) return; const y = k * ROW; if (y < l.scrollTop || y > l.scrollTop + l.clientHeight - ROW) l.scrollTop = y - l.clientHeight / 2; }

async function select(i) {
  if (i == null) return; selected = i; stick = false; reveal(); show("detail");
  const [a, b] = range(), t = events[i].t; if (view && (t < a || t > b)) setView(t - (b - a) / 2, t + (b - a) / 2);
  dirty = true;
  const e = await (await fetch("api/event?i=" + i)).json(); if (selected !== i || e.error) return;
  const tree = el("div", "tree"), branch = (n, top) => {
    const label = [el("span", "n", n.name + (n.value ? ": " : "")), n.value, n.bits ? el("small", "", `  [${n.bits}]`) : ""];
    if (!n.children) { const d = el("div"); d.append(...label); return d; }
    const d = el("details"), s = el("summary"); d.open = !top || n.name !== "Header"; s.append(...label); d.append(s, ...n.children.map(c => branch(c))); return d;
  };
  tree.append(...e.fields.map(n => branch(n, true)));
  const facts = el("dl"); const add = (k, v) => v && facts.append(el("dt", "", k), el("dd", "", v));
  add("Time", e.t.toFixed(6) + " s"); add("Sent by", [e.from, e.sop && "on " + e.sop].filter(Boolean).join(" ")); add("PD revision", e.rev); add("Length on wire", e.us ? e.us + " µs" : "");
  $("detail").replaceChildren(el("h3", "", `${e.name} ${e.summary}`), facts, ...(e.fields.length ? [el("h3", "", "Fields"), tree] : []), el("h3", "", "Raw record"), el("div", "hex", e.raw.match(/../g).join(" ")));
}

// ---- side panes -----------------------------------------------------------------------------
function show(name) { tab = name; for (const b of document.querySelectorAll("nav button")) { const on = b.dataset.tab === name; b.setAttribute("aria-selected", on); $(b.dataset.tab).hidden = !on; } dirty = true; }
document.querySelectorAll("nav button").forEach(b => b.onclick = () => show(b.dataset.tab));
const memo = {};
function pane(id, data, build) { const k = JSON.stringify(data); if (memo[id] === k) return; memo[id] = k; $(id).replaceChildren(...build()); }
function group(title, rows) { rows = rows.filter(r => r[1]); if (!rows.length) return []; const d = el("dl"); for (const [a, b] of rows) d.append(el("dt", "", a), el("dd", "", b)); return [el("h3", "", title), d]; }

function drawPanes() {
  const problems = findings.filter(f => f.level !== "info").length;
  document.querySelector("[data-tab=findings]").textContent = problems ? `Findings (${problems})` : "Findings";
  pane("findings", findings, () => findings.length ? findings.map(f => {
    const b = el("button", "finding " + f.level); b.append(el("b", "", f.level), " " + f.text + " ", el("small", "", `at ${num(f.t, 3)} s` + (f.count > 1 ? `, ${f.count} times` : "")));
    b.onclick = () => { if (f.event >= 0) select(f.event); else { const [a, c] = range(); setView(f.t - (c - a) / 8, f.t + (c - a) / 8); } }; return b;
  }) : [el("p", "empty", status.running || events.length || T.length ? "No problems found so far." : "Press Record to capture, or open a capture file.")]);
  const s = state, ident = Object.entries(s.identity || {}), {t, vbus_mv, vbus_ma, cc1_mv, cc2_mv, cc2_plug_mv, power_mw, energy_mwh, flow, counts, ...slow} = s;
  pane("link", [slow, s.pd_counts], () => {
    const out = [
      ...group("Power", [["Contract", s.contract && s.contract.text], ["Source offers", (s.source_caps || []).join("\n")], ["Sink accepts", (s.sink_caps || []).join("\n")]]),
      ...group("Ports", Object.entries(s.data_role || {}).map(([k, v]) => [k, `${v}, PD ${(s.revision || {})[k]}`])),
      ...ident.flatMap(([who, d]) => group(who.startsWith("SOP'") ? "Cable" : `Device (${who.slice(4)})`, [["Maker", `${d.vendor || "unknown"} (${d.vid.toString(16).padStart(4, "0")})`], ["Product", `${d.product || ""} ${d.pid.toString(16).padStart(4, "0")}`.trim()],
        ["Type", d.type], ["Rating", d.max_ma && `${d.max_ma / 1000} A, ${d.max_v} V${d.epr ? ", EPR" : ""}`], ["Speed", d.speed], ["Length", d.length]])),
      ...group("Alternate modes", [...Object.entries(s.svids || {}).map(([k, v]) => [k.slice(0, 4).trim() === "SOP" ? k.slice(4) || k : k, v.join(", ")]), ["Entered", (s.active_modes || []).join(", ")], ["USB mode", s.usb_mode],
        ["DP pins", s.dp && s.dp.pin && `${s.dp.pin}: ${s.dp.use}`]]),
      ...group("Message counts", Object.entries(s.pd_counts || {}).map(([k, v]) => [k, String(v)]))];
    return out.length ? out : [el("p", "empty", "Nothing negotiated during this capture. Replug the USB-C connector while recording.")];
  });
  const h = status.host || {};
  pane("dut", [h, status.dut], () => {
    const b = el("button", "", h.at ? "Read again" : `Read from ${status.dut || "this computer"}`);
    b.onclick = async () => { b.disabled = true; b.textContent = "Reading"; await post("dut"); memo.dut = ""; dirty = true; };
    const note = el("p", "empty", status.dut ? "Reads the USB-C, display and USB state over ssh and compares it with the capture. Reading DisplayPort MST state can make a dock send Attention messages."
      : "Shows this computer's own USB-C state. Start tipd web with --dut HOST to inspect the device under test over ssh.");
    return [b, note, ...(h.groups || []).flatMap(([t, rows]) => group(t, rows))];
  });
}

// ---- controls -------------------------------------------------------------------------------
$("rec").onclick = () => post(status.running ? "stop" : "start");
$("open").onclick = () => $("file").click();
$("file").onchange = async () => { const f = $("file").files[0]; if (f) await post("open?name=" + encodeURIComponent(f.name), f); $("file").value = ""; };
$("save").onchange = () => { const f = $("save").value; $("save").value = ""; if (f) location.href = "api/save?format=" + f; };
$("fit").onclick = () => { view = null; follow = true; dirty = true; };
$("follow").onclick = () => { follow = !follow; if (follow && view) { const n = view[1] - view[0], e = end(); view = [e - n, e]; } if (!follow && !view) view = [0, end()]; stick = follow; dirty = true; };
for (const id of ["search", "sop", "crc"]) $(id).addEventListener("input", refilter);
addEventListener("resize", () => dirty = true);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => dirty = true);
addEventListener("dragover", e => e.preventDefault());
addEventListener("drop", e => { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f) post("open?name=" + encodeURIComponent(f.name), f); });

function frame() { if (dirty) { dirty = false; drawHeader(); drawTiles(); drawChart(); drawList(); drawPanes(); } requestAnimationFrame(frame); }
show("findings"); connect(); frame();
