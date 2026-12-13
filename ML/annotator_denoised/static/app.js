"use strict";

const COLORS = { SB: "#1f77b4", MB: "#ff7f0e", CRS: "#2ca02c", HS: "#d62728", CS: "#9467bd", UNC: "#7f7f7f",
                 "not BS": "#424242" };
const TRUE_TYPES = ["SB", "MB", "CRS", "HS", "CS", "not BS"];
const $ = (id) => document.getElementById(id);

const S = {
  recs: [], rec: null, name: null, ann: null, annotator: "",
  t0: 0, data: null, seq: 0, sel: null,          // sel: {kind: "auto"|"added", id | index}
  audio: null, playFrom: 0, drag: null, saveTimer: null,
};

// ------------------------------------------------------------------ utils
async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).error || msg; } catch (e) { /* not json */ }
    throw new Error(msg);
  }
  return r.headers.get("content-type").includes("json") ? r.json() : r;
}
function status(msg, err = false) { $("status").textContent = msg; $("status").className = err ? "err" : ""; }
function fmtT(t, dec = 1) {
  const m = Math.floor(t / 60), s = t - 60 * m;
  return `${m}:${s.toFixed(dec).padStart(dec ? 3 + dec : 2, "0")}`;
}
function parseT(s) {
  s = s.trim();
  if (!s) return null;
  const p = s.split(":").map(Number);
  if (p.some(isNaN)) return null;
  return p.length === 2 ? p[0] * 60 + p[1] : p[0];
}
function winLen() { return Number($("winLen").value); }
function labelling() { return $("labelMode").checked; }
function modelShown() { return !labelling(); }
function duration() { return S.rec ? S.rec.duration_s : 0; }
function fitCanvas(c) {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.round(c.clientWidth * dpr), h = Math.round(c.clientHeight * dpr);
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  return dpr;
}
function visibleEvents() {
  if (!S.rec) return [];
  const showRej = $("showRej").checked;
  return S.rec.events.filter((e) => showRej || !e.rejected);
}
function eventsIn(t0, t1) { return visibleEvents().filter((e) => e.end_s > t0 && e.start_s < t1); }
function addedIn(t0, t1) {
  return (S.ann ? S.ann.added : []).map((a, i) => ({ ...a, index: i })).filter((a) => a.end_s > t0 && a.start_s < t1);
}
function verdictOf(e) { return S.ann && S.ann.events[e.id] ? S.ann.events[e.id] : null; }
function selectedEvent() {
  if (!S.sel || !S.rec) return null;
  if (S.sel.kind === "auto") return S.rec.events.find((e) => e.id === S.sel.id) || null;
  const a = S.ann.added[S.sel.index];
  return a ? { ...a, index: S.sel.index, added: true } : null;
}
function typeColor(t) { return COLORS[t] || "#7f7f7f"; }

// ------------------------------------------------------------------ recordings
async function refreshRecordings(keep) {
  S.recs = await api(`/api/recordings?annotator=${encodeURIComponent(S.annotator)}`);
  const sel = $("recording");
  const cur = keep || sel.value || localStorage.getItem("bs_last_rec");
  sel.innerHTML = "";
  for (const r of S.recs) {
    const o = document.createElement("option");
    o.value = r.name;
    const dur = r.duration_s != null ? fmtT(r.duration_s, 0) : "?";
    let label = `${r.name}  [${dur}`;
    if (r.classified) label += `, ${r.n_events} BS`;
    if (r.n_reviewed) label += `, ${r.n_reviewed} reviewed`;
    if (r.complete_s) label += `, ${(r.complete_s / 60).toFixed(1)} min complete`;
    if (r.split) label += `, ${r.split}`;
    if (r.error) label += ", unreadable";
    o.textContent = label + "]";
    sel.appendChild(o);
  }
  if (cur && S.recs.some((r) => r.name === cur)) sel.value = cur;
}

async function loadRecording(name) {
  if (!name) return;
  if (!S.annotator) { status("enter your annotator name first", true); $("annotator").focus(); return; }
  stopAudio();
  const info = S.recs.find((r) => r.name === name);
  const mins = info && info.duration_s ? (info.duration_s / 60).toFixed(1) : "?";
  status(`classifying ${name} (${mins} min)… a long recording takes a while the first time`);
  $("load").disabled = true;
  try {
    const rec = await api("/api/load", { method: "POST", body: JSON.stringify({ name, gate: labelling() ? 0 : 1 }) });
    const ann = await api(`/api/annotations?annotator=${encodeURIComponent(S.annotator)}&name=${encodeURIComponent(name)}`);
    S.rec = rec; S.ann = ann; S.name = name; S.sel = null;
    S.ann.events = S.ann.events || {}; S.ann.added = S.ann.added || []; S.ann.complete = S.ann.complete || [];
    localStorage.setItem("bs_last_rec", name);
    const saved = Number(localStorage.getItem(`bs_t0_${name}`));
    S.t0 = isFinite(saved) && saved < rec.duration_s ? saved : 0;
    const kept = rec.events.filter((e) => !e.rejected).length;
    const thr = (rec.threshold_db != null ? `${rec.threshold_db.toFixed(1)} dB (${rec.reference})` : rec.threshold)
      + (rec.raw ? "" : " · no raw version");
    const gate = labelling() ? "LABELLING MODE (model gate off)"
      : rec.model_thr != null ? `model gate ≥ ${rec.model_thr}` : "model gate off";
    const info2 = S.recs.find((r) => r.name === name);
    $("split").value = info2 ? info2.split || "" : "";
    status(`${name}: ${kept} BS, ${rec.events.length - kept} rejected · threshold ${thr} · ${gate}`);
    updateProgress();
    await refreshRecordings(name);
    await showWindow();
  } catch (e) {
    status(`could not load ${name}: ${e.message}`, true);
  } finally {
    $("load").disabled = false;
  }
}

// ------------------------------------------------------------------ windows
async function showWindow() {
  if (!S.rec) return;
  const L = winLen();
  S.t0 = Math.max(0, Math.min(S.t0, Math.max(0, duration() - 0.001)));
  localStorage.setItem(`bs_t0_${S.name}`, S.t0);
  const seq = ++S.seq;
  fitCanvas($("wave"));
  const width = Math.min(3000, $("wave").width);
  const q = new URLSearchParams({ name: S.name, start: S.t0, dur: L, width, fmax: $("fmax").value, specch: $("specCh").value,
    model: modelShown() ? 1 : 0 });
  updateWinInfo();
  try {
    const d = await api(`/api/window?${q}`);
    if (seq !== S.seq) return;                       // a newer request is on its way
    S.data = d;
    S.specImg = makeSpecImage(d.spec);
    $("specLabel").textContent = ({ ambient: "Ambient", raw: "Raw body" }[d.spec.channel] || "Denoised body") + " spectrogram";
    if ($("auto").checked) setAutoScale();
    drawAll();
  } catch (e) {
    if (seq === S.seq) status(`window error: ${e.message}`, true);
  }
}
function updateWinInfo() {
  const L = winLen(), n = Math.max(1, Math.ceil(duration() / L));
  const i = Math.floor(S.t0 / L) + 1;
  const done = S.ann && windowComplete();
  $("winInfo").textContent = `${fmtT(S.t0)} – ${fmtT(Math.min(S.t0 + L, duration()))}  (${i}/${n})${done ? "  ✔" : ""}`;
  $("winInfo").className = done ? "complete" : "";
  $("complete").className = done ? "on" : "";
  $("complete").textContent = done ? "✔ window complete" : "☐ window complete";
}
function step(dir) {
  const L = winLen();
  let t = S.t0 + dir * L;
  if ($("skipEmpty").checked) {
    const evs = visibleEvents();
    while (t >= 0 && t < duration() && !evs.some((e) => e.end_s > t && e.start_s < t + L)) t += dir * L;
    if (t < 0 || t >= duration()) return;
  }
  if (t < 0 || t >= duration()) return;
  S.t0 = t;
  showWindow();
}
function goToTime(t, center = false) {
  const L = winLen();
  S.t0 = center ? Math.max(0, t - L / 2) : Math.floor(t / L) * L;
  showWindow();
}
function ensureVisible(e) {
  const L = winLen();
  if (e.start_s < S.t0 || e.end_s > S.t0 + L) {
    S.t0 = Math.floor(e.start_s / L) * L;
    if (e.end_s > S.t0 + L) S.t0 = Math.max(0, e.start_s - 0.5);
    showWindow();
  } else drawAll();
}

// ------------------------------------------------------------------ amplitude
function scale() { return Math.pow(10, Number($("gain").value)); }
function setAutoScale() {
  if (!S.data || !S.data.body) return;
  const peak = Math.max(S.data.body.peak, 1e-6);
  $("gain").value = Math.ceil(Math.log10(peak * 1.05) / 0.05) * 0.05;   // round up to the slider step: never clip
  updateScaleLabel();
}
function updateScaleLabel() {
  const s = scale();
  $("scaleVal").textContent = s >= 0.01 ? s.toFixed(3) : s.toExponential(1);
}

// ------------------------------------------------------------------ drawing
function drawAll() { drawWave(); drawSpec(); drawOverview(); renderLists(); renderSelected(); updateWinInfo(); }

function xOf(t, W) { return ((t - S.t0) / winLen()) * W; }
function tOf(x, W) { return S.t0 + (x / W) * winLen(); }

function drawTimeGrid(ctx, W, H, dpr, labels) {
  const L = winLen();
  const stepT = L <= 2 ? 0.1 : L <= 5 ? 0.5 : L <= 20 ? 1 : L <= 30 ? 2 : 5;
  ctx.strokeStyle = "#e6e6e6"; ctx.fillStyle = "#666"; ctx.lineWidth = 1;
  ctx.font = `${10 * dpr}px system-ui`;
  for (let t = Math.ceil(S.t0 / stepT) * stepT; t <= S.t0 + L + 1e-9; t += stepT) {
    const x = Math.round(xOf(t, W)) + 0.5;
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke();
    if (labels) ctx.fillText(fmtT(t, stepT < 1 ? 1 : 0), x + 2, H - 3 * dpr);
  }
}

function drawEventSpans(ctx, W, H, dpr, withLabels) {
  const L = winLen();
  for (const e of eventsIn(S.t0, S.t0 + L)) {
    const x0 = xOf(e.start_s, W), x1 = Math.max(xOf(e.end_s, W), x0 + 2);
    const v = verdictOf(e);
    const col = e.rejected ? "#9e9e9e" : typeColor(e.type);
    ctx.globalAlpha = e.rejected ? 0.12 : 0.2;
    ctx.fillStyle = col; ctx.fillRect(x0, 0, x1 - x0, H);
    ctx.globalAlpha = 1;
    if (withLabels) {
      ctx.fillStyle = col; ctx.fillRect(x0, 0, x1 - x0, 13 * dpr);
      ctx.fillStyle = "#fff"; ctx.font = `bold ${10 * dpr}px system-ui`;
      const lab = e.rejected ? `rej:${e.rejected}` : e.type;
      ctx.fillText(lab, x0 + 2, 10 * dpr);
      if (v) {                                         // verdict bar under the label
        ctx.fillStyle = v.verdict === "correct" ? "#2e7d32" : "#c62828";
        ctx.fillRect(x0, 13 * dpr, x1 - x0, 5 * dpr);
        if (v.verdict === "wrong" && v.true_type) {
          ctx.fillStyle = "#c62828"; ctx.font = `bold ${10 * dpr}px system-ui`;
          ctx.fillText(`→${v.true_type}`, x0 + 2, 29 * dpr);
        }
      }
    }
    if (S.sel && S.sel.kind === "auto" && S.sel.id === e.id) {
      ctx.strokeStyle = "#000"; ctx.lineWidth = 2 * dpr; ctx.setLineDash([]);
      ctx.strokeRect(x0, 1, x1 - x0, H - 2);
    }
  }
  for (const a of addedIn(S.t0, S.t0 + L)) {
    const x0 = xOf(a.start_s, W), x1 = Math.max(xOf(a.end_s, W), x0 + 2);
    ctx.globalAlpha = 0.18; ctx.fillStyle = "#e91e63"; ctx.fillRect(x0, 0, x1 - x0, H); ctx.globalAlpha = 1;
    ctx.strokeStyle = "#e91e63"; ctx.lineWidth = (S.sel && S.sel.kind === "added" && S.sel.index === a.index ? 3 : 1.5) * dpr;
    ctx.setLineDash([5 * dpr, 3 * dpr]); ctx.strokeRect(x0, 1, x1 - x0, H - 2); ctx.setLineDash([]);
    if (withLabels) {
      ctx.fillStyle = "#e91e63"; ctx.font = `bold ${10 * dpr}px system-ui`;
      ctx.fillText(`+${a.true_type || "?"}`, x0 + 2, 10 * dpr);
    }
  }
}

function drawCursor(ctx, W, H, dpr) {
  if (S.audio && !S.audio.paused) {
    const x = xOf(S.playFrom + S.audio.currentTime, W);
    ctx.strokeStyle = "#000"; ctx.lineWidth = 1.5 * dpr;
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke();
  }
  if (S.drag) {
    const x0 = xOf(Math.min(S.drag.t0, S.drag.t1), W), x1 = xOf(Math.max(S.drag.t0, S.drag.t1), W);
    ctx.fillStyle = "rgba(233,30,99,0.25)"; ctx.fillRect(x0, 0, x1 - x0, H);
  }
}

function drawLane(ctx, sig, y0, h, W, color, label, dpr, own = false) {
  const mid = y0 + h / 2, s = own && sig ? Math.max(sig.peak * 1.05, 1e-7) : scale();
  ctx.strokeStyle = "#ddd"; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(0, mid + 0.5); ctx.lineTo(W, mid + 0.5); ctx.stroke();
  ctx.font = `${11 * dpr}px system-ui`;
  if (!sig) return;
  const n = sig.min.length, half = h / 2 - 2;
  ctx.strokeStyle = color; ctx.lineWidth = Math.max(1, (W / n) * 0.9);
  ctx.beginPath();
  let clipped = false;
  for (let i = 0; i < n; i++) {
    const x = ((i + 0.5) / n) * W;
    let a = sig.max[i] / s, b = sig.min[i] / s;
    if (a > 1 || b < -1) clipped = true;
    a = Math.min(1, Math.max(-1, a)); b = Math.min(1, Math.max(-1, b));
    ctx.moveTo(x, mid - a * half); ctx.lineTo(x, mid - b * half + 0.5);
  }
  ctx.stroke();
  ctx.fillStyle = color; ctx.font = `bold ${11 * dpr}px system-ui`;
  ctx.fillText(`${label}: peak ${sig.peak.toExponential(1)}  rms ${sig.rms.toExponential(1)}`
               + `${own ? "  (own scale ±" + s.toExponential(1) + ")" : ""}${clipped ? "  (clipped at this scale)" : ""}`, 4 * dpr, y0 + 12 * dpr);
  if (y0 > 40 * dpr) { ctx.strokeStyle = "#bbb"; ctx.beginPath(); ctx.moveTo(0, y0 + 0.5); ctx.lineTo(W, y0 + 0.5); ctx.stroke(); }
}

function drawModelLane(ctx, m, y0, h, W, dpr) {
  ctx.fillStyle = "rgba(255,255,255,0.75)"; ctx.fillRect(0, y0, W, h);
  ctx.strokeStyle = "#bbb"; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(0, y0 + 0.5); ctx.lineTo(W, y0 + 0.5); ctx.stroke();
  const pad = 3 * dpr, yOf = (v) => y0 + h - pad - v * (h - 2 * pad);
  const thr = m.thr;
  for (let i = 0; i < m.s.length; i++) {          // one bar per 10 ms frame
    const v = m.s[i];
    if (v == null) continue;
    const t = m.t0 + i / m.fps, x0 = xOf(t, W), x1 = xOf(t + 1 / m.fps, W);
    if (x1 < 0 || x0 > W) continue;
    ctx.fillStyle = thr != null && v >= thr ? "#00897b" : "#b0bec5";
    ctx.fillRect(x0, yOf(v), Math.max(x1 - x0, 1), yOf(0) - yOf(v));
  }
  if (thr != null) {
    ctx.strokeStyle = "#c62828"; ctx.setLineDash([4 * dpr, 3 * dpr]); ctx.lineWidth = dpr;
    ctx.beginPath(); ctx.moveTo(0, yOf(thr)); ctx.lineTo(W, yOf(thr)); ctx.stroke(); ctx.setLineDash([]);
  }
  ctx.fillStyle = "#00695c"; ctx.font = `bold ${11 * dpr}px system-ui`;
  ctx.fillText(`model score (FISC-net)${thr != null ? "  gate " + thr : "  gate off"}`, 4 * dpr, y0 + 12 * dpr);
}

function drawWave() {
  const c = $("wave"), dpr = fitCanvas(c), ctx = c.getContext("2d");
  const W = c.width, H = c.height;
  ctx.clearRect(0, 0, W, H);
  if (!S.data) return;
  drawTimeGrid(ctx, W, H, dpr, true);
  drawEventSpans(ctx, W, H, dpr, true);
  const model = modelShown() && $("showModel").checked && S.data.model ? 56 * dpr : 0;
  const top = 34 * dpr, axis = 16 * dpr + model;
  if (model) drawModelLane(ctx, S.data.model, H - axis, model, W, dpr);
  const lanes = [[S.data.body, "#c62828", "denoised body", false]];
  if ($("showRaw").checked && S.data.raw) lanes.push([S.data.raw, "#6d4c41", "raw body (same scale)", false]);
  if ($("showAmb").checked && S.data.ambient) lanes.push([S.data.ambient, "#1565c0", "ambient", $("ambScale").checked]);
  const h = (H - top - axis) / lanes.length;
  lanes.forEach(([sig, color, label, own], i) => drawLane(ctx, sig, top + i * h, h, W, color, label, dpr, own));
  drawCursor(ctx, W, H, dpr);
}

// viridis-like colour map
const VIRIDIS = [[68, 1, 84], [72, 40, 120], [62, 74, 137], [49, 104, 142], [38, 130, 142], [31, 158, 137],
                 [53, 183, 121], [109, 205, 89], [180, 222, 44], [253, 231, 37]];
const LUT = (() => {
  const lut = new Uint8ClampedArray(256 * 3);
  for (let i = 0; i < 256; i++) {
    const f = (i / 255) * (VIRIDIS.length - 1), k = Math.min(Math.floor(f), VIRIDIS.length - 2), r = f - k;
    for (let j = 0; j < 3; j++) lut[3 * i + j] = VIRIDIS[k][j] * (1 - r) + VIRIDIS[k + 1][j] * r;
  }
  return lut;
})();

function makeSpecImage(spec) {
  const raw = atob(spec.b64), cv = document.createElement("canvas");
  cv.width = spec.cols; cv.height = spec.rows;
  const ctx = cv.getContext("2d"), img = ctx.createImageData(spec.cols, spec.rows);
  for (let i = 0; i < raw.length; i++) {
    const v = raw.charCodeAt(i);
    img.data[4 * i] = LUT[3 * v]; img.data[4 * i + 1] = LUT[3 * v + 1]; img.data[4 * i + 2] = LUT[3 * v + 2];
    img.data[4 * i + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  return { canvas: cv, fmax: spec.fmax };
}

function drawSpec() {
  const c = $("spec"), dpr = fitCanvas(c), ctx = c.getContext("2d");
  const W = c.width, H = c.height;
  ctx.clearRect(0, 0, W, H);
  if (!S.specImg) return;
  ctx.imageSmoothingEnabled = true;
  ctx.drawImage(S.specImg.canvas, 0, 0, W, H);
  // event boundaries
  for (const e of eventsIn(S.t0, S.t0 + winLen())) {
    const x0 = xOf(e.start_s, W), x1 = xOf(e.end_s, W);
    ctx.strokeStyle = e.rejected ? "rgba(255,255,255,0.4)" : typeColor(e.type);
    ctx.lineWidth = (S.sel && S.sel.id === e.id ? 2.5 : 1.2) * dpr;
    ctx.strokeRect(x0, 1, Math.max(x1 - x0, 1), H - 2);
  }
  for (const a of addedIn(S.t0, S.t0 + winLen())) {
    ctx.strokeStyle = "#e91e63"; ctx.setLineDash([5 * dpr, 3 * dpr]); ctx.lineWidth = 1.5 * dpr;
    ctx.strokeRect(xOf(a.start_s, W), 1, xOf(a.end_s, W) - xOf(a.start_s, W), H - 2); ctx.setLineDash([]);
  }
  // frequency axis
  ctx.fillStyle = "#fff"; ctx.font = `${10 * dpr}px system-ui`;
  const fmax = S.specImg.fmax, fstep = fmax <= 1600 ? 250 : fmax <= 4100 ? 500 : 1000;
  for (let f = fstep; f < fmax; f += fstep) {
    const y = H - (f / fmax) * H;
    ctx.fillRect(0, y, 5 * dpr, 1);
    ctx.fillText(`${f} Hz`, 7 * dpr, y + 4 * dpr);
  }
  drawCursor(ctx, W, H, dpr);
}

function drawOverview() {
  const c = $("overview"), dpr = fitCanvas(c), ctx = c.getContext("2d");
  const W = c.width, H = c.height, D = duration();
  ctx.clearRect(0, 0, W, H);
  if (!S.rec || !D) return;
  ctx.fillStyle = "rgba(46,125,50,0.18)";                  // complete windows
  for (const [a, b] of S.ann.complete || []) ctx.fillRect((a / D) * W, 0, Math.max(((b - a) / D) * W, 1), H);
  // reviewed coverage per pixel column
  for (const e of S.rec.events) {
    if (e.rejected && !$("showRej").checked) continue;
    const x = (e.start_s / D) * W;
    ctx.fillStyle = e.rejected ? "#c8c8c8" : typeColor(e.type);
    ctx.fillRect(x, e.rejected ? H * 0.55 : H * 0.3, Math.max(1, dpr), H * (e.rejected ? 0.25 : 0.45));
    const v = verdictOf(e);
    if (v) {
      ctx.fillStyle = v.verdict === "correct" ? "#2e7d32" : "#c62828";
      ctx.fillRect(x, 2 * dpr, Math.max(1, dpr), H * 0.18);
    }
  }
  for (const a of S.ann.added) {
    ctx.fillStyle = "#e91e63"; ctx.fillRect((a.start_s / D) * W, H * 0.78, Math.max(2, 2 * dpr), H * 0.2);
  }
  const x0 = (S.t0 / D) * W, x1 = (Math.min(S.t0 + winLen(), D) / D) * W;
  ctx.strokeStyle = "#000"; ctx.lineWidth = 2 * dpr;
  ctx.strokeRect(x0, 1, Math.max(x1 - x0, 3 * dpr), H - 2);
  ctx.fillStyle = "#333"; ctx.font = `${10 * dpr}px system-ui`;
  const stepMin = D > 1800 ? 5 : D > 600 ? 2 : D > 120 ? 1 : 0.25;
  for (let m = stepMin; m * 60 < D; m += stepMin) {
    const x = (m * 60 / D) * W;
    ctx.fillRect(x, H - 6 * dpr, 1, 6 * dpr);
    ctx.fillText(`${m}′`, x + 2, H - 2 * dpr);
  }
}

// ------------------------------------------------------------------ lists
function renderLists() {
  const L = winLen(), list = $("eventList"), all = visibleEvents();
  list.innerHTML = "";
  const evs = eventsIn(S.t0, S.t0 + L);
  if (!evs.length) list.innerHTML = '<div class="muted">no detected events in this window</div>';
  for (const e of evs) {
    const v = verdictOf(e), idx = all.indexOf(e) + 1;
    const row = document.createElement("div");
    row.className = "ev" + (e.rejected ? " rej" : "") + (v ? " " + v.verdict : "")
      + (S.sel && S.sel.kind === "auto" && S.sel.id === e.id ? " sel" : "");
    const badge = "<span>" + (e.rejected ? `<span class="badge" style="background:#9e9e9e" title="rejected">${e.rejected}</span>`
      : `<span class="badge" style="background:${typeColor(e.type)}">${e.type}</span>`)
      + (e.model_peak != null && modelShown() ? `<span class="mscore" title="highest FISC-net model score during the event">m ${e.model_peak.toFixed(2)}</span>` : "") + "</span>";
    row.innerHTML = `<span class="muted">${idx}</span><span>${fmtT(e.start_s, 2)}</span>
      <span>${Math.round(e.duration_s * 1000)} ms</span>${badge}
      <span class="ctrl">
        <button class="ok ${v && v.verdict === "correct" ? "on" : ""}" title="correct (C)">✓</button>
        <button class="bad ${v && v.verdict === "wrong" ? "on" : ""}" title="wrong (W)">✗</button>
        <select title="true type (1-6)"><option value="">true type…</option>
          ${TRUE_TYPES.map((t) => `<option ${v && v.true_type === t ? "selected" : ""}>${t}</option>`).join("")}</select>
      </span>
      <span class="note"><input placeholder="note" value="${v && v.note ? v.note.replace(/"/g, "&quot;") : ""}"></span>`;
    row.addEventListener("click", (ev) => {
      if (ev.target.closest("button,select,input")) return;
      S.sel = { kind: "auto", id: e.id }; drawAll();
    });
    row.querySelector("button.ok").onclick = () => { S.sel = { kind: "auto", id: e.id }; setVerdict("correct"); };
    row.querySelector("button.bad").onclick = () => { S.sel = { kind: "auto", id: e.id }; setVerdict("wrong", null, false); };
    row.querySelector("select").onchange = (ev) => { S.sel = { kind: "auto", id: e.id }; setTrueType(ev.target.value || null); };
    row.querySelector(".note input").onchange = (ev) => setNote(e, ev.target.value);
    list.appendChild(row);
  }
  const al = $("addedList");
  al.innerHTML = "";
  const added = addedIn(S.t0, S.t0 + L);
  if (!added.length) al.innerHTML = '<div class="muted">Shift+drag on the waveform to mark a sound the detector missed</div>';
  for (const a of added) {
    const row = document.createElement("div");
    row.className = "ev" + (S.sel && S.sel.kind === "added" && S.sel.index === a.index ? " sel" : "");
    row.innerHTML = `<span class="muted">+</span><span>${fmtT(a.start_s, 2)}</span>
      <span>${Math.round((a.end_s - a.start_s) * 1000)} ms</span>
      <span class="badge" style="background:#e91e63">missed</span>
      <span class="ctrl"><select><option value="">type…</option>
        ${TRUE_TYPES.slice(0, 5).map((t) => `<option ${a.true_type === t ? "selected" : ""}>${t}</option>`).join("")}</select>
        <button title="delete (Del)">🗑</button></span>
      <span class="note"><input placeholder="note" value="${(a.note || "").replace(/"/g, "&quot;")}"></span>`;
    row.addEventListener("click", (ev) => {
      if (ev.target.closest("button,select,input")) return;
      S.sel = { kind: "added", index: a.index }; drawAll();
    });
    row.querySelector("select").onchange = (ev) => { S.ann.added[a.index].true_type = ev.target.value || null; changed(); };
    row.querySelector("button").onclick = () => deleteAdded(a.index);
    row.querySelector(".note input").onchange = (ev) => { S.ann.added[a.index].note = ev.target.value; changed(false); };
    al.appendChild(row);
  }
}

function renderSelected() {
  const box = $("selected"), e = selectedEvent();
  if (!e) { box.innerHTML = '<span class="muted">No event selected (J / K to step through events)</span>'; return; }
  if (e.added) {
    box.innerHTML = `<b>Added sound</b> ${fmtT(e.start_s, 3)} – ${fmtT(e.end_s, 3)}
      (${Math.round((e.end_s - e.start_s) * 1000)} ms), type ${e.true_type || "?"}`;
    return;
  }
  const v = verdictOf(e);
  const f0 = e.f0_hz != null ? ` · f0 ${e.f0_hz} Hz` : "";
  const hs = e.harmonic_db != null && isFinite(e.harmonic_db) ? ` · harmonic ${e.harmonic_db.toFixed(1)} dB` : "";
  box.innerHTML = `<div><b>${e.rejected ? "rejected (" + e.rejected + ")" : e.type}</b>
      ${fmtT(e.start_s, 3)} – ${fmtT(e.end_s, 3)} · ${Math.round(e.duration_s * 1000)} ms ·
      ${e.n_pulses} pulse${e.n_pulses > 1 ? "s" : ""}${f0}${hs} · peak ${e.peak_db.toFixed(1)} dB ·
      ambient ${(e.ambient_frac * 100).toFixed(0)}%${e.model_peak != null && modelShown() ? " · model " + e.model_peak.toFixed(2) : ""}</div>
    <div>Verdict: <b style="color:${v ? (v.verdict === "correct" ? "#2e7d32" : "#c62828") : "#888"}">
      ${v ? v.verdict + (v.true_type ? " → " + v.true_type : "") : "not reviewed"}</b></div>`;
}

// ------------------------------------------------------------------ annotations
function changed(redraw = true) {
  updateProgress();
  if (redraw) drawAll();
  clearTimeout(S.saveTimer);
  S.saveTimer = setTimeout(save, 400);
}
async function save() {
  if (!S.ann || !S.name) return;
  try {
    const r = await api("/api/annotations", { method: "POST",
      body: JSON.stringify({ annotator: S.annotator, name: S.name, doc: S.ann }) });
    $("progress").title = `saved ${r.saved}`;
    $("progress").style.color = "";
  } catch (e) {
    status(`SAVE FAILED: ${e.message}`, true);
    $("progress").style.color = "#ff8a80";
  }
}
function updateProgress() {
  if (!S.rec) { $("progress").textContent = ""; return; }
  const kept = S.rec.events.filter((e) => !e.rejected);
  const done = kept.filter((e) => S.ann.events[e.id]).length;
  const correct = kept.filter((e) => (S.ann.events[e.id] || {}).verdict === "correct").length;
  const rejRev = S.rec.events.filter((e) => e.rejected && S.ann.events[e.id]).length;
  $("progress").textContent = `reviewed ${done}/${kept.length} BS (${correct} correct)`
    + (rejRev ? ` · ${rejRev} rejected reviewed` : "") + ` · ${S.ann.added.length} added`
    + ` · ${(spanTotal(S.ann.complete) / 60).toFixed(1)} min complete`;
}
function record(e) {
  return S.ann.events[e.id] || (S.ann.events[e.id] = {
    start_s: e.start_s, end_s: e.end_s, auto_type: e.type || null, rejected: e.rejected || null,
    model_peak: e.model_peak ?? null, verdict: null, true_type: null, note: "" });
}
function setVerdict(verdict, trueType = null, advance = true) {
  const e = selectedEvent();
  if (!e || e.added) return;
  const r = record(e);
  r.verdict = verdict;
  if (verdict === "correct") r.true_type = e.rejected ? null : e.type;
  else if (trueType !== null) r.true_type = trueType;
  else if (r.true_type === e.type) r.true_type = null;
  changed();
  if (advance && $("advance").checked) nextEvent(1);
}
function setTrueType(t) {
  const e = selectedEvent();
  if (!e) return;
  if (e.added) { S.ann.added[e.index].true_type = t; changed(); return; }
  const r = record(e);
  r.true_type = t;
  r.verdict = !t ? r.verdict
    : t === "not BS" ? (e.rejected ? "correct" : "wrong")             // rejected + not BS: the rejection was right
    : !e.rejected && t === e.type ? "correct" : "wrong";
  changed();
}
// ------------------------------------------------------------------ complete windows
function spanTotal(spans) { return (spans || []).reduce((t, [a, b]) => t + b - a, 0); }
function mergeSpans(spans) {
  const out = [];
  for (const [a, b] of spans.filter(([a, b]) => b > a).sort((x, y) => x[0] - y[0])) {
    if (out.length && a <= out[out.length - 1][1] + 1e-6) out[out.length - 1][1] = Math.max(out[out.length - 1][1], b);
    else out.push([a, b]);
  }
  return out;
}
function curWindow() { return [S.t0, Math.min(S.t0 + winLen(), duration())]; }
function windowComplete() {
  const [a, b] = curWindow();
  return (S.ann.complete || []).some(([x, y]) => x <= a + 1e-6 && y >= b - 1e-6);
}
function undecidedIn(a, b) {
  // events that must be decided before a window counts as complete: every kept event and every
  // "model" rejection (the model's opinion must not become a label); clipped / ambient / click / too long
  // rejections left alone count as "not BS"
  return S.rec.events.filter((e) => e.end_s > a && e.start_s < b && (!e.rejected || e.rejected === "model")
    && !(S.ann.events[e.id] && (S.ann.events[e.id].verdict || S.ann.events[e.id].true_type)));
}
function toggleComplete() {
  if (!S.rec) return;
  const [a, b] = curWindow();
  if (windowComplete()) {                                  // undo: cut this window out of the spans
    S.ann.complete = mergeSpans(S.ann.complete.flatMap(([x, y]) =>
      y <= a || x >= b ? [[x, y]] : [[x, a], [b, y]]));
    changed();
    status(`window ${fmtT(a)} – ${fmtT(b)} no longer complete`);
    return;
  }
  const open = undecidedIn(a, b);
  if (open.length) {
    S.sel = { kind: "auto", id: open[0].id };
    drawAll();
    status(`${open.length} event(s) in this window still need C / W / a type before it can be complete`, true);
    return;
  }
  S.ann.complete = mergeSpans([...S.ann.complete, [a, b]]);
  changed();
  status(`window ${fmtT(a)} – ${fmtT(b)} complete · ${(spanTotal(S.ann.complete) / 60).toFixed(1)} min in this recording`);
}

async function setSplit(split) {
  if (!S.name) return;
  try {
    await api("/api/split", { method: "POST", body: JSON.stringify({ name: S.name, split }) });
    await refreshRecordings(S.name);
    status(`${S.name}: ${split ? split + " set" : "no set"}`);
  } catch (e) { status(`could not set: ${e.message}`, true); }
}

async function exportTraining() {
  if (!S.annotator) { status("enter your annotator name first", true); return; }
  try {
    await save();
    const r = await api(`/api/export_training?annotator=${encodeURIComponent(S.annotator)}`);
    const m = (s) => (s / 60).toFixed(1);
    status(`training labels: ${r.recordings} recording(s), train ${m(r.labelled_s.train)} min, test ${m(r.labelled_s.test)} min`
      + (r.labelled_s[""] ? `, no set ${m(r.labelled_s[""])} min` : "") + `, ${r.n_bs} BS → ${r.folder}`
      + (r.warnings.length ? ` · WARNING ${r.warnings.join("; ")}` : ""), r.warnings.length > 0);
  } catch (e) { status(`export failed: ${e.message}`, true); }
}

function setNote(e, note) { record(e).note = note; changed(false); }
function clearVerdict() {
  const e = selectedEvent();
  if (!e || e.added) return;
  delete S.ann.events[e.id];
  changed();
}
function deleteAdded(i) {
  S.ann.added.splice(i, 1);
  S.sel = null;
  changed();
}
function nextEvent(dir) {
  const evs = visibleEvents();
  if (!evs.length) return;
  const cur = selectedEvent();
  let i;
  if (cur && !cur.added) i = evs.findIndex((e) => e.id === cur.id) + dir;
  else {
    const ref = cur ? cur.start_s : S.t0;
    i = dir > 0 ? evs.findIndex((e) => e.start_s >= ref) : (() => {
      let k = -1; evs.forEach((e, j) => { if (e.start_s < ref) k = j; }); return k;
    })();
  }
  if (i < 0 || i >= evs.length) return;
  S.sel = { kind: "auto", id: evs[i].id };
  ensureVisible(evs[i]);
}

// ------------------------------------------------------------------ audio
function stopAudio() {
  if (S.audio) { S.audio.pause(); S.audio = null; drawWave(); drawSpec(); }
}
function play(start, dur) {
  stopAudio();
  start = Math.max(0, start);
  const q = new URLSearchParams({ name: S.name, start, dur, ch: $("playCh").value });
  const a = new Audio(`/api/audio?${q}`);
  S.audio = a; S.playFrom = start;
  a.onended = () => { if (S.audio === a) { S.audio = null; drawWave(); drawSpec(); } };
  a.play().catch((e) => status(`audio: ${e.message}`, true));
  const tick = () => {
    if (S.audio !== a) return;
    drawWave(); drawSpec();
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}
function playWindow() {
  if (S.audio) return stopAudio();
  if (S.rec) play(S.t0, Math.min(winLen(), duration() - S.t0));
}
function playEvent() {
  const e = selectedEvent();
  if (e) play(e.start_s - 0.3, e.end_s - e.start_s + 0.6);
}

// ------------------------------------------------------------------ mouse
function canvasTime(ev, c) {
  const r = c.getBoundingClientRect();
  return tOf(ev.clientX - r.left, r.width);
}
function hitTest(t) {
  const L = winLen(), tol = (winLen() / $("wave").clientWidth) * 3;     // 3 px tolerance
  const added = addedIn(S.t0, S.t0 + L).filter((a) => t >= a.start_s - tol && t <= a.end_s + tol);
  if (added.length) return { kind: "added", index: added[0].index };
  const hits = eventsIn(S.t0, S.t0 + L).filter((e) => t >= e.start_s - tol && t <= e.end_s + tol)
    .sort((a, b) => a.duration_s - b.duration_s);
  return hits.length ? { kind: "auto", id: hits[0].id } : null;
}
for (const id of ["wave", "spec"]) {
  const c = $(id);
  c.addEventListener("mousedown", (ev) => {
    if (!S.data) return;
    const t = canvasTime(ev, c);
    if (ev.shiftKey) { S.drag = { t0: t, t1: t }; ev.preventDefault(); return; }
    S.sel = hitTest(t);
    drawAll();
  });
  c.addEventListener("dblclick", (ev) => { if (hitTest(canvasTime(ev, c))) playEvent(); });
  c.addEventListener("mousemove", (ev) => {
    if (S.drag) { S.drag.t1 = canvasTime(ev, c); drawWave(); drawSpec(); }
  });
}
window.addEventListener("mouseup", () => {
  if (!S.drag) return;
  const a = Math.min(S.drag.t0, S.drag.t1), b = Math.max(S.drag.t0, S.drag.t1);
  S.drag = null;
  if (b - a >= 0.005 && S.ann) {
    S.ann.added.push({ start_s: +a.toFixed(4), end_s: +b.toFixed(4), true_type: null, note: "" });
    S.ann.added.sort((x, y) => x.start_s - y.start_s);
    S.sel = { kind: "added", index: S.ann.added.findIndex((x) => x.start_s === +a.toFixed(4)) };
    changed();
  } else drawAll();
});
$("overview").addEventListener("click", (ev) => {
  if (!S.rec) return;
  const r = $("overview").getBoundingClientRect();
  goToTime(((ev.clientX - r.left) / r.width) * duration());
});

// ------------------------------------------------------------------ keys
window.addEventListener("keydown", (ev) => {
  const tag = (ev.target.tagName || "").toLowerCase();
  if (tag === "input" || tag === "select" || tag === "textarea") {
    if (ev.key === "Escape") ev.target.blur();
    return;
  }
  if (!S.rec) return;
  const k = ev.key;
  const handled = () => ev.preventDefault();
  if (k === "ArrowRight") { step(1); handled(); }
  else if (k === "ArrowLeft") { step(-1); handled(); }
  else if (k === "j" || k === "J") nextEvent(1);
  else if (k === "k" || k === "K") nextEvent(-1);
  else if (k === "c" || k === "C") setVerdict("correct");
  else if (k === "w" || k === "W") setVerdict("wrong", null, false);
  else if (k === "x" || k === "X") clearVerdict();
  else if (k >= "1" && k <= "6") setTrueType(TRUE_TYPES[Number(k) - 1]);
  else if (k === " ") { playWindow(); handled(); }
  else if (k === "p" || k === "P") playEvent();
  else if (k === "a" || k === "A") { $("showAmb").checked = !$("showAmb").checked; drawWave(); }
  else if (k === "l" || k === "L") toggleComplete();
  else if (k === "m" || k === "M") { $("showModel").checked = !$("showModel").checked; $("showModel").dispatchEvent(new Event("change")); }
  else if (k === "r" || k === "R") { $("showRaw").checked = !$("showRaw").checked; $("showRaw").dispatchEvent(new Event("change")); }
  else if (k === "d" || k === "D") {                    // spectrogram: denoised body <-> raw body
    $("specCh").value = $("specCh").value === "raw" ? "body" : "raw";
    $("specCh").dispatchEvent(new Event("change"));
  }
  else if (k === "+" || k === "=") nudgeGain(-0.1);
  else if (k === "-" || k === "_") nudgeGain(0.1);
  else if (k === "0") { $("auto").checked = true; setAutoScale(); drawWave(); }
  else if ((k === "Delete" || k === "Backspace") && S.sel && S.sel.kind === "added") { deleteAdded(S.sel.index); handled(); }
});
function nudgeGain(d) {                                 // "+" zooms in (smaller full-scale)
  $("auto").checked = false;
  $("gain").value = Math.min(0, Math.max(-4.5, Number($("gain").value) + d));
  updateScaleLabel(); drawWave();
}

// ------------------------------------------------------------------ controls
$("gain").addEventListener("input", () => { $("auto").checked = false; updateScaleLabel(); drawWave(); });
$("auto").addEventListener("change", () => { if ($("auto").checked) setAutoScale(); drawWave(); });
$("showAmb").addEventListener("change", drawWave);
$("showRej").addEventListener("change", drawAll);
$("winLen").addEventListener("change", () => { localStorage.setItem("bs_winlen", winLen()); S.t0 = Math.floor(S.t0 / winLen()) * winLen(); showWindow(); });
$("fmax").addEventListener("change", showWindow);
$("specCh").addEventListener("change", showWindow);
$("showRaw").addEventListener("change", () => { localStorage.setItem("bs_raw_lane", $("showRaw").checked ? "1" : "0"); drawWave(); });
$("ambScale").addEventListener("change", drawWave);
$("showModel").addEventListener("change", () => { localStorage.setItem("bs_model_lane", $("showModel").checked ? "1" : "0"); drawWave(); });
$("complete").onclick = toggleComplete;
$("split").addEventListener("change", () => setSplit($("split").value));
$("exportTrain").onclick = exportTraining;
$("labelMode").addEventListener("change", () => {
  localStorage.setItem("bs_label_mode", labelling() ? "1" : "0");
  document.body.classList.toggle("labelling", labelling());
  if (S.name) loadRecording(S.name);                     // reload: model gate on / off
});
$("prev").onclick = () => step(-1);
$("next").onclick = () => step(1);
$("playWin").onclick = playWindow;
$("playEvt").onclick = playEvent;
$("goto").addEventListener("change", () => { const t = parseT($("goto").value); if (t != null) goToTime(t, true); $("goto").blur(); });
$("load").onclick = () => loadRecording($("recording").value);
$("recording").addEventListener("change", () => loadRecording($("recording").value));
function stepRec(d) {
  const sel = $("recording"), i = sel.selectedIndex + d;
  if (i >= 0 && i < sel.options.length) { sel.selectedIndex = i; loadRecording(sel.value); }
}
$("prevRec").onclick = () => stepRec(-1);
$("nextRec").onclick = () => stepRec(1);
$("annotator").addEventListener("change", async () => {
  S.annotator = $("annotator").value.trim();
  localStorage.setItem("bs_annotator", S.annotator);
  updateExport();
  await refreshRecordings();
  if (S.name) loadRecording(S.name);
});
function updateExport() { $("export").href = `/api/export?annotator=${encodeURIComponent(S.annotator || "_")}`; }
window.addEventListener("resize", () => { if (S.data) showWindow(); });

// legend
$("legend").innerHTML = ["SB", "MB", "CRS", "HS", "CS", "UNC"].map((t) => `<span><i style="background:${COLORS[t]}"></i>${t}</span>`).join("")
  + '<span><i style="background:#9e9e9e"></i>rejected (clipped / ambient / click / too long / model)</span>'
  + '<span><i style="background:#e91e63"></i>added (missed)</span>'
  + '<span><i style="background:#2e7d32"></i>marked correct</span><span><i style="background:#c62828"></i>marked wrong</span>';

// ------------------------------------------------------------------ start
(async function init() {
  S.annotator = localStorage.getItem("bs_annotator") || "";
  $("annotator").value = S.annotator;
  $("showRaw").checked = localStorage.getItem("bs_raw_lane") !== "0";
  $("showModel").checked = localStorage.getItem("bs_model_lane") !== "0";
  $("labelMode").checked = localStorage.getItem("bs_label_mode") === "1";
  document.body.classList.toggle("labelling", labelling());
  const wl = localStorage.getItem("bs_winlen");
  if (wl) $("winLen").value = wl;
  updateExport(); updateScaleLabel();
  try {
    await refreshRecordings();
    status(S.annotator ? "choose a recording and press Load" : "enter your name, then choose a recording");
  } catch (e) { status(`server error: ${e.message}`, true); }
})();
