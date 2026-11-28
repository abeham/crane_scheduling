// The minimap: the whole plan at low resolution with the view window; drag, resize, click, brush.
import { store } from "./store.js";
import { T, craneColor, alpha } from "./theme.js";
import { linear, fit } from "./scale.js";
import { ML, MR } from "./diagram.js";
import { setView } from "./view.js";

let wrap, canvas, off = null, offKey = "", queued = false;
let drag = null;

export function initMinimap() {
  wrap = document.getElementById("minimap-wrap");
  canvas = document.getElementById("minimap");
  new ResizeObserver(() => { offKey = ""; queue(); }).observe(wrap);
  store.on(["view", "idx", "theme"], queue);
  canvas.addEventListener("pointerdown", onDown);
  canvas.addEventListener("pointermove", onMove);
  canvas.addEventListener("pointerup", onUp);
  canvas.addEventListener("pointercancel", () => { drag = null; });
}

function full() {
  const idx = store.s.idx;
  const E = idx ? Math.max(idx.extent, idx.lb || 0) * 1.03 : 1000;
  return linear(0, E, ML, wrap.clientWidth - MR);
}

function queue() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => { queued = false; draw(); });
}

function renderOff(w, h) {
  const { idx } = store.s;
  const key = `${w}x${h}|${store.s.theme}|${idx ? idx.plan && idx.plan.makespan : ""}|${idx ? idx.extent : ""}|${idx && idx.plan ? idx.plan.steps.length : 0}`;
  if (off && key === offKey && idx && idx.minimapPlan === idx.plan) return;
  offKey = key;
  if (idx) idx.minimapPlan = idx.plan;
  const dpr = window.devicePixelRatio || 1;
  off = document.createElement("canvas");
  off.width = Math.max(1, Math.round(w * dpr)); off.height = Math.max(1, Math.round(h * dpr));
  const ctx = off.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.fillStyle = T.surface; ctx.fillRect(0, 0, w, h);
  if (!idx || !idx.plan) return;
  const xs = full();
  const ys = linear(idx.pmin, idx.pmax, h - 3, 3);
  for (const z of (idx.opts && idx.opts.zones) || []) {
    ctx.fillStyle = alpha(T.zone, 0.25);
    ctx.fillRect(xs(z.from), ys(z.hi), xs(z.to) - xs(z.from), ys(z.lo) - ys(z.hi));
  }
  for (let c = 0; c < idx.C; c++) {
    ctx.strokeStyle = alpha(craneColor(c), 0.85); ctx.lineWidth = 1;
    ctx.beginPath();
    idx.traj[c].forEach(([t, x], i) => (i ? ctx.lineTo(xs(t), ys(x)) : ctx.moveTo(xs(t), ys(x))));
    ctx.stroke();
  }
  ctx.strokeStyle = T.ink; ctx.beginPath(); ctx.moveTo(xs(idx.M) + 0.5, 0); ctx.lineTo(xs(idx.M) + 0.5, h); ctx.stroke();
}

function draw() {
  const w = wrap.clientWidth, h = wrap.clientHeight;
  renderOff(w, h);
  const { ctx } = fit(canvas, w, h);
  if (off) ctx.drawImage(off, 0, 0, w, h);
  const xs = full();
  const { t0, t1 } = store.s.view;
  const a = Math.max(0, xs(t0)), b = Math.min(w, xs(t1));
  ctx.fillStyle = alpha(T.ink, 0.08);
  ctx.fillRect(0, 0, a, h); ctx.fillRect(b, 0, w - b, h);
  ctx.strokeStyle = T.ink2; ctx.lineWidth = 1.5;
  ctx.strokeRect(a + 0.75, 0.75, Math.max(3, b - a - 1.5), h - 1.5);
  ctx.fillStyle = T.ink2;
  ctx.fillRect(a, h / 2 - 6, 3, 12); ctx.fillRect(b - 3, h / 2 - 6, 3, 12);
}

function local(e) {
  const r = canvas.getBoundingClientRect();
  return e.clientX - r.left;
}

function onDown(e) {
  const x = local(e);
  const xs = full();
  const { t0, t1 } = store.s.view;
  const a = xs(t0), b = xs(t1);
  let mode = "brush";
  if (Math.abs(x - a) <= 5) mode = "left";
  else if (Math.abs(x - b) <= 5) mode = "right";
  else if (x > a && x < b) mode = "move";
  drag = { mode, x0: x, v0: { t0, t1 }, moved: false };
  canvas.setPointerCapture(e.pointerId);
}

function onMove(e) {
  const x = local(e);
  const xs = full();
  if (!drag) {
    const { t0, t1 } = store.s.view;
    const a = xs(t0), b = xs(t1);
    canvas.style.cursor = Math.abs(x - a) <= 5 || Math.abs(x - b) <= 5 ? "ew-resize" : x > a && x < b ? "grab" : "pointer";
    return;
  }
  if (Math.abs(x - drag.x0) > 3) drag.moved = true;
  if (!drag.moved) return;
  const dt = xs.inv(x) - xs.inv(drag.x0);
  const { t0, t1 } = drag.v0;
  if (drag.mode === "move") setView(t0 + dt, t1 + dt);
  else if (drag.mode === "left") setView(Math.min(t0 + dt, t1 - 5), t1);
  else if (drag.mode === "right") setView(t0, Math.max(t1 + dt, t0 + 5));
  else {
    const p = xs.inv(drag.x0), q = xs.inv(x);
    setView(Math.min(p, q), Math.max(p, q));
  }
}

function onUp(e) {
  if (!drag) return;
  const d = drag;
  drag = null;
  try { canvas.releasePointerCapture(e.pointerId); } catch { /* released */ }
  if (!d.moved && (d.mode === "brush" || d.mode === "move")) {
    if (d.mode === "move") return;
    const xs = full();
    const t = xs.inv(d.x0);
    const w = d.v0.t1 - d.v0.t0;
    setView(t - w / 2, t + w / 2);
  }
}
