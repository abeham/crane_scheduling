// The space-time diagram: time horizontal, rail position vertical (0 at the bottom).
// Two canvases: base (plan, marks) and overlay (crosshair, rail readout, hover halo, rubber band).
import { store } from "./store.js";
import { T, craneColor, alpha } from "./theme.js";
import { linear, ticks, timeTicks, fmtTick, fmtT, num, fit, hatch, lowerBound } from "./scale.js";
import { posAt } from "./model.js";
import { setView, zoomAt, panBy, resetView, fitJob, select, hoverJob } from "./view.js";

export const ML = 50, MR = 36, MT = 22, MB = 22;
const HIT = 6;
const RECT_H = { service: 3, change: 5, pause: 6 };

const STYLE = {
  idle: { w: 1, a: 0.25 },
  blocked: { w: 1, a: 0.35 },
  empty: { w: 1.5, a: 0.55 },
  pause_trip: { w: 1.5, a: 0.7, dash: [6, 3, 1, 3] },
  pushed: { w: 1.5, a: 0.7, dash: [6, 4] },
  loaded: { w: 3, a: 1 },
  hold: { w: 3, a: 1, dash: [2, 2] },
};
const LINE_ORDER = ["idle", "blocked", "empty", "pause_trip", "pushed", "loaded", "hold"];
const KIND_LABEL = {
  idle: "idle", blocked: "blocked (assigned, standing)", empty: "empty move", pause_trip: "trip to pause",
  pushed: "pushed", loaded: "loaded move", hold: "hold (loaded, standing)", service: "service",
  change: "tool change", pause: "pause",
};

let wrap, cBase, cOver, tip, emptyNote;
let W = 0, H = 0;
let xs = linear(0, 1, 0, 1), ys = linear(0, 1, 0, 1);
let mouse = null;          // {x, y} in CSS px, or null
let hit = null;            // the hovered thing
let drag = null;           // {x0, y0, t0v, t1v, moved, rubber}
let baseQueued = false, overQueued = false;

export function initDiagram() {
  wrap = document.getElementById("diagram-wrap");
  cBase = document.getElementById("diagram-base");
  cOver = document.getElementById("diagram-overlay");
  tip = document.getElementById("tooltip");
  emptyNote = document.getElementById("diagram-empty");
  new ResizeObserver(() => { queueBase(); queueOver(); }).observe(wrap);
  store.on(["view", "idx", "theme", "layers", "sel", "hover", "focus", "visible", "filter"], queueBase);
  wrap.addEventListener("wheel", onWheel, { passive: false });
  wrap.addEventListener("pointerdown", onDown);
  wrap.addEventListener("pointermove", onMove);
  wrap.addEventListener("pointerup", onUp);
  wrap.addEventListener("pointercancel", () => { drag = null; wrap.classList.remove("dragging"); queueOver(); });
  wrap.addEventListener("pointerleave", () => { if (!drag) { mouse = null; setHit(null); queueOver(); } });
  wrap.addEventListener("dblclick", onDbl);
}

function queueBase() {
  if (baseQueued) return;
  baseQueued = true;
  requestAnimationFrame(() => { baseQueued = false; drawBase(); drawOver(); });
}
function queueOver() {
  if (overQueued) return;
  overQueued = true;
  requestAnimationFrame(() => { overQueued = false; drawOver(); });
}

function scales() {
  const { view, idx } = store.s;
  W = wrap.clientWidth; H = wrap.clientHeight;
  xs = linear(view.t0, view.t1, ML, W - MR);
  const pmin = idx ? idx.pmin : 0, pmax = idx ? idx.pmax : 400;
  ys = linear(pmin, pmax, H - MB, MT);
}

// ------------------------------------------------------------------ dimming rules

function dimFn() {
  const { sel, focus, visible, filter, idx } = store.s;
  const selJob = sel && sel.kind === "job" ? sel.id : null;
  const vis = filter.dim ? visible : null;
  return (s) => {
    if (focus !== null && s.c !== focus) return true;
    const a = s.activity;
    if (selJob !== null) {
      if (s.kind === "pause" || s.kind === "pause_trip") return false;
      return a !== selJob;
    }
    if (vis && a !== null && a !== undefined && !vis.has(a)) return true;
    return false;
  };
}

// ------------------------------------------------------------------ base

function drawBase() {
  const s = store.s;
  const { ctx } = fit(cBase, wrap.clientWidth, wrap.clientHeight);
  scales();
  ctx.fillStyle = T.surface;
  ctx.fillRect(0, 0, W, H);
  const idx = s.idx;
  emptyNote.hidden = !!(idx && idx.plan);
  if (!idx) { emptyNote.textContent = "Loading…"; emptyNote.hidden = false; return; }
  if (!idx.plan) emptyNote.textContent = "No plan for this instance yet: press Run.";
  const { t0, t1 } = s.view;
  drawGrid(ctx);
  ctx.save();
  ctx.beginPath();
  ctx.rect(ML, MT, W - ML - MR, H - MT - MB);
  ctx.clip();
  const o = idx.opts || (s.layers.ghost ? idx.optsAll : null);
  const ghost = !idx.opts;
  if (o) drawOptions(ctx, idx, o, ghost);
  if (idx.plan) {
    const dim = dimFn();
    if (s.focus !== null) drawRange(ctx, idx, s.focus);
    if (s.layers.S) drawCorridor(ctx, idx);
    drawSegments(ctx, idx, dim, t0, t1);
    if (s.layers.S) drawContacts(ctx, idx, t0, t1);
    drawRefLines(ctx, idx);
    if (s.layers.labels) drawJobLabels(ctx, idx, dim, t0, t1);
    drawJobMarks(ctx, idx);
    drawSelection(ctx, idx);
  }
  ctx.restore();
  drawAxes(ctx, idx);
  if (idx.plan && s.layers.L) drawCraneLabels(ctx, idx);
  drawLegend(idx);
}

function drawGrid(ctx) {
  const { t0, t1 } = store.s.view;
  ctx.strokeStyle = T.grid; ctx.lineWidth = 1;
  ctx.beginPath();
  for (const t of timeTicks(t0, t1, Math.max(2, (W - ML - MR) / 90))) {
    const x = Math.round(xs(t)) + 0.5; ctx.moveTo(x, MT); ctx.lineTo(x, H - MB);
  }
  for (const p of ticks(ys.inv(H - MB), ys.inv(MT), Math.max(2, (H - MT - MB) / 50))) {
    const y = Math.round(ys(p)) + 0.5; ctx.moveTo(ML, y); ctx.lineTo(W - MR, y);
  }
  ctx.stroke();
}

function drawAxes(ctx, idx) {
  const { t0, t1 } = store.s.view;
  ctx.strokeStyle = T.axis; ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(ML + 0.5, MT); ctx.lineTo(ML + 0.5, H - MB + 0.5); ctx.lineTo(W - MR, H - MB + 0.5);
  ctx.stroke();
  ctx.fillStyle = T.muted; ctx.font = "11px system-ui, sans-serif";
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  const tt = timeTicks(t0, t1, Math.max(2, (W - ML - MR) / 90));
  for (const t of tt) ctx.fillText(fmtTick(t, tt.step), xs(t), H - MB + 4);
  ctx.textAlign = "right"; ctx.fillText(store.s.layers.hms ? "t" : "t [s]", W - 4, H - MB + 4);
  ctx.textBaseline = "middle";
  for (const p of ticks(ys.inv(H - MB), ys.inv(MT), Math.max(2, (H - MT - MB) / 50))) ctx.fillText(String(Math.round(p)), ML - 12, ys(p));
  ctx.textAlign = "left"; ctx.textBaseline = "top";
  ctx.fillText("pos", 4, 4);
}

function drawLegend(idx) {
  const el = document.getElementById("legend");
  if (!idx.plan) { el.innerHTML = ""; return; }
  const cr = [];
  for (let c = idx.C - 1; c >= 0; c--) cr.push(`<span><span class="sw" style="background:${craneColor(c)}"></span>c${c}</span>`);
  const kinds = `<span><span class="ln" style="border-top-width:3px"></span>loaded</span>` +
    `<span><span class="ln" style="border-top-width:1px;opacity:.6"></span>empty</span>` +
    `<span><span class="ln" style="border-top-style:dashed;border-top-width:1.5px"></span>pushed</span>` +
    `<span><span class="ln" style="border-top-style:dotted;border-top-width:3px"></span>hold</span>`;
  const html = cr.join("") + kinds;
  if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; }
}

// zones, stations, per-crane change positions, pause windows
function drawOptions(ctx, idx, o, ghost) {
  ctx.save();
  if (ghost) ctx.globalAlpha = 0.35;
  ctx.font = "11px system-ui, sans-serif";
  (o.zones || []).forEach((z, i) => {
    const x0 = xs(z.from), x1 = xs(z.to), y0 = ys(z.hi), y1 = ys(z.lo);
    ctx.fillStyle = alpha(T.zone, 0.12); ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
    ctx.fillStyle = hatch(ctx, alpha(T.zone, 0.45), 135, 7); ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
    ctx.strokeStyle = alpha(T.zone, 0.6); ctx.lineWidth = 1; ctx.strokeRect(x0 + 0.5, y0 + 0.5, x1 - x0 - 1, y1 - y0 - 1);
    ctx.fillStyle = T.ink2; ctx.textAlign = "left"; ctx.textBaseline = "top";
    ctx.fillText(`Z${i + 1}${ghost ? " (not applied)" : ""}`, Math.max(x0, ML) + 3, y0 + 2);
  });
  const tools = o.tools;
  if (tools && tools.mode === "stations") {
    ctx.setLineDash([2, 3]); ctx.strokeStyle = T.muted; ctx.lineWidth = 1;
    const byPos = new Map();
    for (const st of tools.stations || []) {
      const key = st.pos;
      if (!byPos.has(key)) byPos.set(key, []);
      byPos.get(key).push(st);
    }
    for (const [pos, sts] of byPos) {
      const y = Math.round(ys(pos)) + 0.5;
      ctx.beginPath(); ctx.moveTo(ML, y); ctx.lineTo(W - MR, y); ctx.stroke();
      ctx.fillStyle = T.ink2; ctx.textAlign = "right"; ctx.textBaseline = "bottom";
      const name = (k) => (tools.types && tools.types[k]) || "T" + k;
      ctx.fillText(sts.map((st) => `${name(st.type)} · ${st.copies} cop${st.copies === 1 ? "y" : "ies"}`).join(", "), W - MR - 4, y - 2);
    }
    ctx.setLineDash([]);
  } else if (tools && tools.mode === "per_crane" && tools.per_crane) {
    tools.per_crane.forEach((ps, c) => ps.forEach((p) => {
      const y = ys(p);
      ctx.strokeStyle = craneColor(c); ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(ML, y); ctx.lineTo(ML + 8, y); ctx.stroke();
    }));
  }
  (o.pauses || []).forEach((p) => {
    const y = Math.round(ys(p.pos)) + 0.5, x0 = xs(p.earliest), x1 = xs(p.latest_end);
    ctx.strokeStyle = alpha(craneColor(p.crane), 0.4); ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x0, y - 5); ctx.lineTo(x0, y + 5); ctx.moveTo(x0, y); ctx.lineTo(x1, y);
    ctx.moveTo(x1, y - 5); ctx.lineTo(x1, y + 5);
    ctx.stroke();
  });
  ctx.restore();
}

function drawRange(ctx, idx, c) {
  const inst = idx.inst;
  ctx.fillStyle = alpha(T.muted, 0.12);
  const yLo = ys(inst.minpos[c]), yHi = ys(inst.maxpos[c]);
  ctx.fillRect(ML, yLo, W - ML - MR, H - MB - yLo);
  ctx.fillRect(ML, MT, W - ML - MR, yHi - MT);
}

function corridorCrane() {
  const { focus, sel, idx } = store.s;
  if (focus !== null) return focus;
  if (sel && sel.kind === "job" && idx.step[sel.id]) return idx.step[sel.id].crane;
  return null;
}

function drawCorridor(ctx, idx) {
  const c = corridorCrane();
  if (c === null) return;
  const tr = idx.traj[c], sf = idx.inst.safety;
  if (!tr.length) return;
  ctx.fillStyle = alpha(craneColor(c), 0.12);
  ctx.beginPath();
  tr.forEach(([t, x], i) => (i ? ctx.lineTo(xs(t), ys(x + sf)) : ctx.moveTo(xs(t), ys(x + sf))));
  ctx.lineTo(W, ys(tr[tr.length - 1][1] + sf));
  ctx.lineTo(W, ys(tr[tr.length - 1][1] - sf));
  for (let i = tr.length - 1; i >= 0; i--) ctx.lineTo(xs(tr[i][0]), ys(tr[i][1] - sf));
  ctx.closePath();
  ctx.fill();
}

function drawContacts(ctx, idx, t0, t1) {
  ctx.strokeStyle = T.warning; ctx.lineWidth = 2.5; ctx.lineCap = "round";
  ctx.beginPath();
  for (const k of idx.contacts) {
    if (k.t1 < t0 || k.t0 > t1) continue;
    const tr = idx.traj[k.c];
    ctx.moveTo(xs(k.t0), ys(posAt(tr, k.t0)));
    let i = lowerBound(tr, k.t0, (p) => p[0]);
    for (; i < tr.length && tr[i][0] < k.t1; i++) ctx.lineTo(xs(tr[i][0]), ys(tr[i][1]));
    ctx.lineTo(xs(k.t1), ys(posAt(tr, k.t1)));
  }
  ctx.stroke();
  ctx.lineCap = "butt";
}

function visibleRange(ss, t0, t1) {
  const i0 = lowerBound(ss, t0, (s) => s.t1);
  let i1 = i0;
  while (i1 < ss.length && ss[i1].t0 <= t1) i1++;
  return [i0, i1];
}

function drawSegments(ctx, idx, dim, t0, t1) {
  const plotW = W - ML - MR;
  for (let c = 0; c < idx.C; c++) {
    const ss = idx.segs[c];
    const [i0, i1] = visibleRange(ss, t0, t1);
    const col = craneColor(c);
    if (i1 - i0 > plotW * 3) { drawLOD(ctx, ss, i0, i1, col, dim); continue; }
    for (const pass of [true, false]) {          // dimmed first, then the rest on top
      const am = pass ? 0.25 : 1;
      for (const kind of LINE_ORDER) {
        const st = STYLE[kind];
        ctx.beginPath();
        let any = false;
        for (let i = i0; i < i1; i++) {
          const s = ss[i];
          if (s.kind !== kind || dim(s) !== pass) continue;
          ctx.moveTo(xs(s.t0), ys(s.x0)); ctx.lineTo(xs(s.t1), ys(s.x1)); any = true;
        }
        if (!any) continue;
        ctx.strokeStyle = alpha(col, st.a * am); ctx.lineWidth = st.w;
        ctx.setLineDash(st.dash || []);
        ctx.stroke();
      }
      ctx.setLineDash([]);
      for (let i = i0; i < i1; i++) {
        const s = ss[i];
        if (!(s.kind in RECT_H) || dim(s) !== pass) continue;
        drawRect(ctx, s, col, am);
      }
    }
  }
}

function drawRect(ctx, s, col, am) {
  const h = RECT_H[s.kind];
  const x0 = xs(s.t0), x1 = Math.max(xs(s.t1), x0 + 1.5), y = ys(s.x0);
  if (s.kind === "service") {
    ctx.fillStyle = alpha(col, am);
    ctx.fillRect(x0, y - h, x1 - x0, 2 * h);
  } else if (s.kind === "change") {
    ctx.fillStyle = alpha(col, 0.3 * am); ctx.fillRect(x0, y - h, x1 - x0, 2 * h);
    ctx.strokeStyle = alpha(col, am); ctx.lineWidth = 1; ctx.strokeRect(x0 + 0.5, y - h + 0.5, x1 - x0 - 1, 2 * h - 1);
  } else if (s.kind === "pause") {
    ctx.fillStyle = alpha(col, 0.18 * am); ctx.fillRect(x0, y - h, x1 - x0, 2 * h);
    ctx.fillStyle = hatch(ctx, alpha(col, 0.8 * am), 45, 5); ctx.fillRect(x0, y - h, x1 - x0, 2 * h);
    ctx.strokeStyle = alpha(col, am); ctx.lineWidth = 1; ctx.strokeRect(x0 + 0.5, y - h + 0.5, x1 - x0 - 1, 2 * h - 1);
  }
}

// many segments per pixel: one min/max stroke per pixel column
function drawLOD(ctx, ss, i0, i1, col, dim) {
  const cols = new Map();
  for (let i = i0; i < i1; i++) {
    const s = ss[i];
    const a = Math.floor(xs(s.t0)), b = Math.floor(xs(s.t1));
    const lo = Math.min(s.x0, s.x1), hi = Math.max(s.x0, s.x1);
    for (let p = a; p <= b; p++) {
      const m = cols.get(p);
      if (m) { if (lo < m[0]) m[0] = lo; if (hi > m[1]) m[1] = hi; } else cols.set(p, [lo, hi]);
    }
  }
  ctx.strokeStyle = alpha(col, 0.75); ctx.lineWidth = 1.2;
  ctx.beginPath();
  for (const [p, [lo, hi]] of cols) {
    ctx.moveTo(p + 0.5, ys(lo) + 0.5); ctx.lineTo(p + 0.5, ys(hi) - 0.5);
  }
  ctx.stroke();
}

function drawRefLines(ctx, idx) {
  ctx.font = "11px system-ui, sans-serif"; ctx.textBaseline = "top";
  const vline = (t, color, dash, label, right) => {
    if (t === null || t === undefined) return;
    const x = Math.round(xs(t)) + 0.5;
    ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.setLineDash(dash);
    ctx.beginPath(); ctx.moveTo(x, MT); ctx.lineTo(x, H - MB); ctx.stroke();
    ctx.setLineDash([]);
    const tw = ctx.measureText(label).width;
    if (!right && x + 3 + tw > W - MR) right = true;          // keep the label inside the plot
    if (right && x - 3 - tw < ML) right = false;
    ctx.fillStyle = color; ctx.textAlign = right ? "right" : "left";
    ctx.fillText(label, x + (right ? -3 : 3), MT + 1 + (right && label.startsWith("M") ? 12 : 0));
  };
  if (idx.lb) vline(idx.lb, T.muted, [5, 4], `LB ${num(idx.lb)}${idx.lbKind === "trivial" ? " (trivial)" : ""}`, true);
  const p = idx.plan;
  if (p.makespan_plain && Math.abs(p.makespan_plain - p.makespan) > 1e-6) vline(p.makespan_plain, T.ink2, [1, 3], `plain ${num(p.makespan_plain)}`, false);
  vline(p.makespan, T.ink, [], `M ${num(p.makespan)}`, false);
}

function drawJobLabels(ctx, idx, dim, t0, t1) {
  ctx.font = "10px system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "bottom";
  const boxes = [];
  for (let c = 0; c < idx.C; c++) {
    const ss = idx.segs[c];
    const [i0, i1] = visibleRange(ss, t0, t1);
    for (let i = i0; i < i1; i++) {
      const s = ss[i];
      if (s.kind !== "loaded") continue;
      const xa = xs(s.t0), xb = xs(s.t1), ya = ys(s.x0), yb = ys(s.x1);
      if (Math.hypot(xb - xa, yb - ya) < 28) continue;
      const x = (xa + xb) / 2, y = (ya + yb) / 2 - 3;
      const label = String(s.activity);
      const w = ctx.measureText(label).width + 4;
      const box = [x - w / 2, y - 11, x + w / 2, y];
      if (boxes.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) continue;
      boxes.push(box);
      ctx.fillStyle = dim(s) ? alpha(T.ink2, 0.3) : T.ink2;
      ctx.fillText(label, x, y);
    }
  }
}

function tri(ctx, x, y, up, size = 8) {
  ctx.beginPath();
  if (up) { ctx.moveTo(x, y - size); ctx.lineTo(x - size * 0.6, y); ctx.lineTo(x + size * 0.6, y); } else { ctx.moveTo(x, y + size); ctx.lineTo(x - size * 0.6, y); ctx.lineTo(x + size * 0.6, y); }
  ctx.closePath(); ctx.fill();
}

function marksFor(ctx, idx, a, full) {
  const inst = idx.inst, r = idx.rows[a];
  const ink = full ? T.ink : alpha(T.ink2, 0.4);
  ctx.fillStyle = ink;
  tri(ctx, xs(r.ready), ys(r.P), true, full ? 8 : 6);
  if (r.due !== null) {
    const late = r.late;
    const x = xs(r.due), y = ys(r.D);
    ctx.strokeStyle = late ? T.critical : ink; ctx.lineWidth = full ? 2 : 1.2;
    ctx.beginPath(); ctx.moveTo(x, y - 5); ctx.lineTo(x, y + 5); ctx.moveTo(x - 6, y); ctx.lineTo(x, y); ctx.stroke();
    if (late && full) { ctx.fillStyle = T.critical; ctx.font = "11px system-ui"; ctx.textAlign = "left"; ctx.textBaseline = "middle"; ctx.fillText("⚠ late", x + 4, y); }
  }
  if (!full || r.pick === null) return;
  // slack line from (end, D) to (due, D)
  if (r.due !== null) {
    const y = ys(r.D) + 0.5;
    ctx.strokeStyle = r.late ? T.critical : T.ink2; ctx.lineWidth = 1; ctx.setLineDash([3, 2]);
    ctx.beginPath(); ctx.moveTo(xs(r.end), y); ctx.lineTo(xs(r.due), y); ctx.stroke(); ctx.setLineDash([]);
    const xm = (xs(r.end) + xs(r.due)) / 2;
    ctx.fillStyle = r.late ? T.critical : T.ink2; ctx.font = "11px system-ui"; ctx.textAlign = "center"; ctx.textBaseline = "bottom";
    if (Math.abs(xs(r.due) - xs(r.end)) > 50) ctx.fillText((r.slack >= 0 ? "+" : "") + num(r.slack) + " s", xm, y - 2);
  }
  // pick (hollow) and drop (filled)
  const col = craneColor(r.crane);
  ctx.lineWidth = 2; ctx.strokeStyle = col; ctx.fillStyle = T.surface;
  ctx.beginPath(); ctx.arc(xs(r.pick), ys(r.P), 4, 0, 7); ctx.fill(); ctx.stroke();
  ctx.fillStyle = col;
  ctx.beginPath(); ctx.arc(xs(r.end), ys(r.D), 4, 0, 7); ctx.fill();
  // precedences: predecessors solid, successors dotted
  const arrow = (fromA, toA, dotted) => {
    const f = idx.rows[fromA], t = idx.rows[toA];
    if (f.end === null || t.pick === null) return;
    const x0 = xs(f.end), y0 = ys(f.D), x1 = xs(t.pick), y1 = ys(t.P);
    const dx = Math.max(30, Math.abs(x1 - x0) * 0.4);
    ctx.strokeStyle = T.ink2; ctx.lineWidth = 1.2; ctx.setLineDash(dotted ? [2, 3] : []);
    ctx.beginPath(); ctx.moveTo(x0, y0); ctx.bezierCurveTo(x0 + dx, y0, x1 - dx, y1, x1, y1); ctx.stroke();
    ctx.setLineDash([]);
    const ang = Math.atan2(y1 - y1, dx);       // the curve arrives horizontally
    ctx.fillStyle = T.ink2;
    ctx.beginPath(); ctx.moveTo(x1, y1);
    ctx.lineTo(x1 - 7 * Math.cos(ang - 0.4), y1 - 7 * Math.sin(ang - 0.4));
    ctx.lineTo(x1 - 7 * Math.cos(ang + 0.4), y1 - 7 * Math.sin(ang + 0.4));
    ctx.closePath(); ctx.fill();
  };
  for (const p of inst.preds[a]) arrow(p, a, false);
  for (const sx of idx.succ[a]) arrow(a, sx, true);
}

function drawJobMarks(ctx, idx) {
  const { sel, hover, layers, visible, filter } = store.s;
  if (layers.J) {
    for (let a = 0; a < idx.n; a++) {
      if (filter.dim && visible && !visible.has(a)) continue;
      marksFor(ctx, idx, a, false);
    }
  }
  if (hover && hover.kind === "job" && !(sel && sel.kind === "job" && sel.id === hover.id)) marksFor(ctx, idx, hover.id, true);
  if (sel && sel.kind === "job") marksFor(ctx, idx, sel.id, true);
}

function haloSeg(ctx, s, width) {
  ctx.strokeStyle = alpha(T.ink, 0.28); ctx.lineWidth = width;
  ctx.beginPath();
  if (s.kind in RECT_H) {
    const h = RECT_H[s.kind] + 2;
    const x0 = xs(s.t0), x1 = Math.max(xs(s.t1), x0 + 1.5);
    ctx.rect(x0 - 1, ys(s.x0) - h, x1 - x0 + 2, 2 * h);
  } else { ctx.moveTo(xs(s.t0), ys(s.x0)); ctx.lineTo(xs(s.t1), ys(s.x1)); }
  ctx.stroke();
}

function drawSelection(ctx, idx) {
  const { sel, plan } = store.s;
  if (!sel) return;
  if (sel.kind === "job") {
    const ss = idx.bySegAct.get(sel.id) || [];
    for (const s of ss) haloSeg(ctx, s, (STYLE[s.kind] ? STYLE[s.kind].w : 2) + 5);
    for (const s of ss) {
      const col = craneColor(s.c);
      if (s.kind in RECT_H) { drawRect(ctx, s, col, 1); continue; }
      const st = STYLE[s.kind] || STYLE.empty;
      ctx.strokeStyle = col; ctx.lineWidth = st.w + 1; ctx.setLineDash(st.dash || []);
      ctx.beginPath(); ctx.moveTo(xs(s.t0), ys(s.x0)); ctx.lineTo(xs(s.t1), ys(s.x1)); ctx.stroke();
      ctx.setLineDash([]);
    }
    return;
  }
  ctx.strokeStyle = T.ink; ctx.lineWidth = 2;
  if (sel.kind === "pause" && plan) {
    const p = plan.pauses.find((x) => x.index === sel.id);
    if (p) { const y = ys(posAt(idx.traj[p.crane], p.start)); ctx.strokeRect(xs(p.start) - 1, y - 8, xs(p.end) - xs(p.start) + 2, 16); }
  } else if (sel.kind === "change" && plan) {
    const c = plan.changes[sel.id];
    if (c) { const y = ys(c.pos); ctx.strokeRect(xs(c.start) - 1, y - 7, Math.max(3, xs(c.end) - xs(c.start)) + 2, 14); }
  } else if (sel.kind === "zone" && idx.optsAll) {
    const z = (idx.optsAll.zones || [])[sel.id];
    if (z) ctx.strokeRect(xs(z.from), ys(z.hi), xs(z.to) - xs(z.from), ys(z.lo) - ys(z.hi));
  }
}

function drawCraneLabels(ctx, idx) {
  ctx.font = "11px system-ui, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
  const t1 = store.s.view.t1;
  const placed = [];
  const order = [...Array(idx.C).keys()].map((c) => ({ c, y: ys(posAt(idx.traj[c], t1)) })).sort((a, b) => a.y - b.y);
  for (const o of order) {
    let y = Math.max(MT + 6, Math.min(H - MB - 6, o.y));
    for (const p of placed) if (Math.abs(p - y) < 13) y = p + 13;
    placed.push(y);
    ctx.fillStyle = craneColor(o.c); ctx.fillRect(W - MR + 3, y - 4, 8, 8);
    ctx.fillStyle = T.ink; ctx.fillText("c" + o.c, W - MR + 13, y);
  }
}

// ------------------------------------------------------------------ overlay

function drawOver() {
  const { ctx } = fit(cOver, wrap.clientWidth, wrap.clientHeight);
  scales();
  const idx = store.s.idx;
  if (drag && drag.rubber && drag.moved) {
    const a = Math.min(drag.x0, drag.x), b = Math.max(drag.x0, drag.x);
    ctx.fillStyle = alpha(T.c0, 0.12); ctx.fillRect(a, MT, b - a, H - MT - MB);
    ctx.strokeStyle = T.c0; ctx.strokeRect(a + 0.5, MT + 0.5, b - a - 1, H - MT - MB - 1);
  }
  if (!mouse || !idx || !idx.plan || mouse.x < ML || mouse.x > W - MR) { tip.hidden = true; return; }
  const t = xs.inv(mouse.x);
  const x = Math.round(mouse.x) + 0.5;
  ctx.strokeStyle = alpha(T.ink, 0.35); ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(x, MT); ctx.lineTo(x, H - MB); ctx.stroke();
  // rail readout: each crane's position at the cursor time, on the axis
  for (let c = 0; c < idx.C; c++) {
    const y = ys(posAt(idx.traj[c], t));
    ctx.fillStyle = craneColor(c); ctx.fillRect(ML - 9, y - 3, 8, 6);
    ctx.fillStyle = alpha(craneColor(c), 0.9); ctx.beginPath(); ctx.arc(x, y, 2.5, 0, 7); ctx.fill();
  }
  // time label
  const label = fmtT(t);
  ctx.font = "11px system-ui, sans-serif";
  const w = ctx.measureText(label).width + 8;
  ctx.fillStyle = T.ink; ctx.fillRect(x - w / 2, H - MB + 1, w, 15);
  ctx.fillStyle = T.surface; ctx.textAlign = "center"; ctx.textBaseline = "top"; ctx.fillText(label, x, H - MB + 3);
  if (hit && hit.seg) haloSeg(ctx, hit.seg, (STYLE[hit.seg.kind] ? STYLE[hit.seg.kind].w : 2) + 4);
  showTip();
}

function showTip() {
  if (!hit || drag) { tip.hidden = true; return; }
  const { idx } = store.s;
  let html = "";
  if (hit.seg) {
    const s = hit.seg;
    const sp = (s.t1 - s.t0) > 1e-9 ? Math.abs(s.x1 - s.x0) / (s.t1 - s.t0) : 0;
    html = `<div class="t-h"><span class="sw" style="background:${craneColor(s.c)}"></span>c${s.c} · ${KIND_LABEL[s.kind] || s.kind}` +
      (s.activity !== null && s.activity !== undefined ? ` · job ${s.activity}` : "") + `</div>` +
      `<div>t ${fmtT(s.t0)} – ${fmtT(s.t1)} (${num(s.t1 - s.t0)} s)</div>` +
      `<div>x ${num(s.x0)} → ${num(s.x1)}${sp > 0 ? ` · ${num(sp, 2)}/s` : ""}</div>`;
    if (s.activity !== null && s.activity !== undefined && (s.kind === "loaded" || s.kind === "service" || s.kind === "hold" || s.kind === "empty" || s.kind === "blocked")) {
      const r = idx.rows[s.activity];
      html += `<div>ready ${fmtT(r.ready)} · pick ${fmtT(r.pick)} · end ${fmtT(r.end)}</div>`;
      if (r.due !== null) html += `<div>due ${fmtT(r.due)} · slack <b${r.late ? ' style="color:var(--critical)"' : ""}>${num(r.slack)}</b></div>`;
      if (s.kind === "hold" && idx.opts && idx.opts.max_excess_loaded !== undefined) html += `<div>hold ${num(r.hold)} s of max ${num(idx.opts.max_excess_loaded)} s</div>`;
    }
    if (s.kind === "pushed") html += `<div class="muted">moved out of a neighbour's way</div>`;
  } else if (hit.zone !== undefined) {
    const z = (idx.optsAll.zones || [])[hit.zone];
    html = `<div class="t-h">Zone Z${hit.zone + 1}${idx.opts ? "" : " (not applied)"}</div><div>rail (${num(z.lo)}, ${num(z.hi)})</div><div>blocked ${fmtT(z.from)} – ${fmtT(z.to)}</div>`;
  }
  if (!html) { tip.hidden = true; return; }
  tip.innerHTML = html;
  tip.hidden = false;
  const tw = tip.offsetWidth, th = tip.offsetHeight;
  let x = mouse.x + 14, y = mouse.y + 14;
  if (x + tw > W - 4) x = mouse.x - tw - 14;
  if (y + th > H - 4) y = mouse.y - th - 14;
  tip.style.left = Math.max(2, x) + "px"; tip.style.top = Math.max(2, y) + "px";
}

// ------------------------------------------------------------------ hit test

function distSeg(px, py, s) {
  if (s.kind in RECT_H) {
    const h = RECT_H[s.kind];
    const x0 = xs(s.t0), x1 = Math.max(xs(s.t1), x0 + 1.5), y = ys(s.x0);
    const dx = px < x0 ? x0 - px : px > x1 ? px - x1 : 0;
    const dy = Math.max(0, Math.abs(py - y) - h);
    return Math.hypot(dx, dy);
  }
  const ax = xs(s.t0), ay = ys(s.x0), bx = xs(s.t1), by = ys(s.x1);
  const vx = bx - ax, vy = by - ay;
  const L = vx * vx + vy * vy;
  let u = L > 0 ? ((px - ax) * vx + (py - ay) * vy) / L : 0;
  u = Math.max(0, Math.min(1, u));
  return Math.hypot(px - (ax + u * vx), py - (ay + u * vy));
}

function hitTest(px, py) {
  const s = store.s, idx = s.idx;
  if (!idx || !idx.plan || px < ML || px > W - MR || py < MT || py > H - MB) return null;
  const t = xs.inv(px), tol = HIT / xs.k;
  let best = null, bd = HIT + 0.01;
  const prio = (k) => (k === "idle" ? 2 : k === "blocked" || k === "pushed" ? 1 : 0);
  for (let c = 0; c < idx.C; c++) {
    if (s.focus !== null && c !== s.focus) continue;
    const ss = idx.segs[c];
    const [i0, i1] = visibleRange(ss, t - tol, t + tol);
    for (let i = i0; i < i1; i++) {
      const d = distSeg(px, py, ss[i]) + prio(ss[i].kind) * 0.75;
      if (d < bd) { bd = d; best = ss[i]; }
    }
  }
  if (best) return { seg: best };
  const o = idx.opts || (s.layers.ghost ? idx.optsAll : null);
  if (o && o.zones) {
    const x = ys.inv(py);
    const zi = o.zones.findIndex((z) => t >= z.from && t < z.to && x > z.lo && x < z.hi);
    if (zi >= 0) return { zone: zi };
  }
  return null;
}

function setHit(h) {
  hit = h;
  const a = h && h.seg && h.seg.activity !== null && h.seg.activity !== undefined ? h.seg.activity : null;
  hoverJob(a);
}

// what a click on a hit selects
function selectionOf(h) {
  const { plan } = store.s;
  if (!h) return null;
  if (h.zone !== undefined) return { kind: "zone", id: h.zone };
  const s = h.seg;
  if (s.kind === "pause" || s.kind === "pause_trip") {
    const p = plan.pauses.find((x) => x.crane === s.c && s.t0 >= x.trip_start - 1e-6 && s.t1 <= x.end + 1e-6);
    return p ? { kind: "pause", id: p.index } : null;
  }
  if (s.kind === "change") {
    const i = plan.changes.findIndex((x) => x.crane === s.c && Math.abs(x.start - s.t0) < 1e-6);
    if (i >= 0) return { kind: "change", id: i };
  }
  if (s.activity !== null && s.activity !== undefined) return { kind: "job", id: s.activity };
  return null;
}

// ------------------------------------------------------------------ input

function local(e) {
  const r = wrap.getBoundingClientRect();
  return { x: e.clientX - r.left, y: e.clientY - r.top };
}

function onWheel(e) {
  e.preventDefault();
  scales();
  const p = local(e);
  const unit = e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? 400 : 1;
  const dx = e.deltaX * unit, dy = e.deltaY * unit;
  if (e.altKey) return;   // position zoom is not implemented
  if (e.shiftKey || Math.abs(dx) > Math.abs(dy)) {
    const d = e.shiftKey && !dx ? dy : dx;
    panBy(d / xs.k);
  } else {
    const t = xs.inv(Math.max(ML, Math.min(W - MR, p.x)));
    const f = Math.pow(1.15, Math.max(-4, Math.min(4, dy / 100)));
    zoomAt(t, f);
  }
}

function onDown(e) {
  if (e.button !== 0) return;
  const p = local(e);
  const v = store.s.view;
  drag = { x0: p.x, y0: p.y, x: p.x, v0: { ...v }, moved: false, rubber: e.shiftKey };
  wrap.setPointerCapture(e.pointerId);
}

function onMove(e) {
  const p = local(e);
  mouse = p;
  if (drag) {
    drag.x = p.x;
    if (!drag.moved && Math.hypot(p.x - drag.x0, p.y - drag.y0) > 3) {
      drag.moved = true;
      if (!drag.rubber) wrap.classList.add("dragging");
      setHit(null);
    }
    if (drag.moved && !drag.rubber) {
      const k = (W - ML - MR) / (drag.v0.t1 - drag.v0.t0);
      const dt = (p.x - drag.x0) / k;
      setView(drag.v0.t0 - dt, drag.v0.t1 - dt);
    }
    queueOver();
    return;
  }
  scales();
  const h = hitTest(p.x, p.y);
  const same = (h && hit && h.seg === hit.seg && h.zone === hit.zone) || (!h && !hit);
  if (!same) setHit(h);
  queueOver();
}

function onUp(e) {
  if (!drag) return;
  const d = drag;
  drag = null;
  wrap.classList.remove("dragging");
  try { wrap.releasePointerCapture(e.pointerId); } catch { /* released */ }
  if (d.moved && d.rubber) {
    scales();
    const a = xs.inv(Math.min(d.x0, d.x)), b = xs.inv(Math.max(d.x0, d.x));
    if (b - a > 0) setView(a, b);
  } else if (!d.moved) {
    scales();
    const p = local(e);
    const h = hitTest(p.x, p.y);
    select(selectionOf(h), "diagram");
  }
  queueOver();
}

function onDbl(e) {
  scales();
  const p = local(e);
  const h = hitTest(p.x, p.y);
  const sel = selectionOf(h);
  if (sel && sel.kind === "job") fitJob(sel.id, true);
  else resetView();
}

export { KIND_LABEL };
