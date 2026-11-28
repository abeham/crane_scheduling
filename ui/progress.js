// The quality progress curve: best makespan over wall time, the infeasible phase apart, the bound.
import { store } from "./store.js";
import { T, alpha } from "./theme.js";
import { linear, ticks, fit, num, hatch } from "./scale.js";

const ML = 46, MR = 10, MT = 10, MB = 28, STRIP = 6;
let wrap, canvas, tip, queued = false, mouse = null;
const opt = { logx: false, lb: false, overlay: true };

export function initProgress() {
  wrap = canvas = null;
  wrap = document.querySelector(".progress-wrap");
  canvas = document.getElementById("progress");
  tip = document.getElementById("ptip");
  new ResizeObserver(queue).observe(wrap);
  store.on(["progress", "run", "runs", "theme", "idx"], queue);
  for (const [id, k] of [["p-logx", "logx"], ["p-lb", "lb"], ["p-overlay", "overlay"]]) {
    const el = document.getElementById(id);
    opt[k] = el.checked;
    el.addEventListener("change", () => { opt[k] = el.checked; queue(); });
  }
  canvas.addEventListener("pointermove", (e) => { const r = canvas.getBoundingClientRect(); mouse = { x: e.clientX - r.left, y: e.clientY - r.top }; queue(); });
  canvas.addEventListener("pointerleave", () => { mouse = null; queue(); });
  setInterval(() => { const r = store.s.run; if (r && (r.state === "running" || r.state === "starting")) queue(); }, 500);
}

function queue() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => { queued = false; draw(); });
}

const feasible = (p) => p.viol <= 1e-9;

// the drawn curve: infeasible points as they come, then the running minimum of feasible points
export function curve(points) {
  const inf = [], fea = [];
  let cur = Infinity;
  for (const p of points) {
    if (feasible(p)) {
      if (p.best < cur - 1e-9 || !fea.length) { cur = Math.min(cur, p.best); fea.push({ t: p.t, best: cur, viol: 0, raw: p }); }
    } else if (!fea.length) inf.push(p);
  }
  return { inf, fea };
}

function draw() {
  const w = wrap.clientWidth, h = wrap.clientHeight;
  const { ctx } = fit(canvas, w, h);
  ctx.fillStyle = T.surface; ctx.fillRect(0, 0, w, h);
  const { run, runs, idx } = store.s;
  ctx.font = "11px system-ui, sans-serif";
  if (!run) {
    ctx.fillStyle = T.muted; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText("Run the solver to see the best makespan over time.", w / 2, h / 2);
    tip.hidden = true;
    return;
  }
  const pts = run.progress;
  const { inf, fea } = curve(pts);
  const elapsed = run.endT ?? (run.state === "running" || run.state === "starting" || run.state === "stopping" ? (Date.now() - run.t0) / 1000 : 0);
  const lastT = pts.length ? pts[pts.length - 1].t : 0;
  const tmax = Math.max(run.params.seconds || 1, lastT, elapsed, 1);
  const lb = idx && idx.inst.name === run.name ? idx.lb : null;
  // y range: the feasible curve (first feasible x 1.05 down to the best x 0.98)
  let ylo, yhi;
  // (capped at 1.4 x the best, so a steep first drop doesn't squash the rest; above is clipped)
  if (fea.length) { const b = fea[fea.length - 1].best; ylo = b * 0.98; yhi = Math.min(fea[0].best * 1.05, b * 1.4); } else if (inf.length) {
    const v = inf.map((p) => p.best); ylo = Math.min(...v) * 0.98; yhi = Math.max(...v) * 1.02;
  } else { ylo = lb ? lb * 0.95 : 0; yhi = lb ? lb * 1.6 : 1; }
  if (opt.lb && lb) ylo = Math.min(ylo, lb * 0.98);
  if (!(yhi > ylo)) yhi = ylo + 1;
  const tx = opt.logx ? (t) => Math.log10(1 + Math.max(0, t)) : (t) => t;
  const xsl = linear(tx(0), tx(tmax), ML, w - MR);
  const xs = (t) => xsl(tx(t));
  const ys = linear(ylo, yhi, h - MB, MT);
  const plotB = h - MB;
  // grid and axes
  ctx.strokeStyle = T.grid; ctx.lineWidth = 1; ctx.beginPath();
  const yt = ticks(ylo, yhi, 4);
  for (const v of yt) { const y = Math.round(ys(v)) + 0.5; ctx.moveTo(ML, y); ctx.lineTo(w - MR, y); }
  ctx.stroke();
  ctx.fillStyle = T.muted; ctx.textAlign = "right"; ctx.textBaseline = "middle";
  for (const v of yt) ctx.fillText(String(Math.round(v)), ML - 4, ys(v));
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  const xt = opt.logx ? [0, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 3600].filter((t) => t <= tmax) : ticks(0, tmax, 5);
  for (const t of xt) ctx.fillText(String(t), xs(t), plotB + STRIP + 4);
  ctx.textAlign = "right"; ctx.fillText("s", w - 2, plotB + STRIP + 4);
  ctx.strokeStyle = T.axis; ctx.beginPath(); ctx.moveTo(ML + 0.5, MT); ctx.lineTo(ML + 0.5, plotB + 0.5); ctx.lineTo(w - MR, plotB + 0.5); ctx.stroke();
  // feasibility strip: hatched while infeasible
  const firstF = fea.length ? fea[0].t : null;
  const infEnd = firstF ?? (pts.length ? Math.max(lastT, elapsed) : 0);
  if (pts.length && infEnd > (pts[0] ? 0 : 0)) {
    ctx.fillStyle = hatch(ctx, alpha(T.critical, 0.7), 45, 4);
    ctx.fillRect(xs(0), plotB + 1, Math.max(0, xs(infEnd) - xs(0)), STRIP);
  }
  if (firstF !== null) { ctx.fillStyle = alpha(T.good, 0.35); ctx.fillRect(xs(firstF), plotB + 1, Math.max(0, xs(Math.max(lastT, elapsed)) - xs(firstF)), STRIP); }
  ctx.save();
  ctx.beginPath(); ctx.rect(ML, MT - 4, w - ML - MR, plotB - MT + 4); ctx.clip();
  // earlier runs on this instance
  if (opt.overlay) {
    for (const r of runs) {
      if (r === run || r.name !== run.name || !r.progress.length) continue;
      const c = curve(r.progress).fea;
      if (!c.length) continue;
      ctx.strokeStyle = alpha(T.muted, 0.7); ctx.lineWidth = 1;
      stepLine(ctx, c, xs, ys, r.endT ?? c[c.length - 1].t);
      ctx.stroke();
    }
  }
  // the lower bound: pinned to the bottom edge when below the range
  if (lb) {
    const inRange = lb >= ylo;
    const y = inRange ? Math.round(ys(lb)) + 0.5 : plotB - 2.5;
    ctx.strokeStyle = T.muted; ctx.setLineDash([5, 4]); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(ML, y); ctx.lineTo(w - MR, y); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = T.muted; ctx.textAlign = "right"; ctx.textBaseline = "bottom";
    const best = fea.length ? fea[fea.length - 1].best : null;
    const kind = idx && idx.lbKind === "trivial" ? "trivial LB" : "LB";
    ctx.fillText(`${inRange ? "" : "≈ "}${kind} ${num(lb)}${!inRange && best ? ` (${num((lb / best - 1) * 100, 0)} %)` : ""}`, w - MR - 2, y - 2);
  }
  // infeasible phase: dashed, critical
  if (inf.length) {
    ctx.strokeStyle = T.critical; ctx.lineWidth = 1.5; ctx.setLineDash([4, 3]);
    stepLine(ctx, inf.map((p) => ({ t: p.t, best: Math.min(p.best, yhi) })), xs, ys, firstF ?? Math.max(lastT, elapsed));
    ctx.stroke(); ctx.setLineDash([]);
    if (inf.some((p) => p.best > yhi)) {
      ctx.fillStyle = T.critical; ctx.textAlign = "left"; ctx.textBaseline = "top";
      ctx.fillText("↑ infeasible", xs(inf[0].t) + 3, MT);
    }
  }
  // the feasible curve
  if (fea.length) {
    ctx.strokeStyle = T.ink; ctx.lineWidth = 2;
    stepLine(ctx, fea, xs, ys, Math.max(lastT, elapsed));
    ctx.stroke();
  }
  ctx.restore();
  if (fea.length) {
    const f = fea[0];
    ctx.fillStyle = T.good;
    const x = xs(f.t), clipped = ys(f.best) < MT, y = Math.max(MT, ys(f.best));
    ctx.beginPath(); ctx.moveTo(x, y - 5); ctx.lineTo(x + 5, y); ctx.lineTo(x, y + 5); ctx.lineTo(x - 5, y); ctx.closePath(); ctx.fill();
    ctx.fillStyle = T.ink2; ctx.textAlign = "left"; ctx.textBaseline = "top";
    if (x + 120 < w) ctx.fillText(`feasible ${num(f.t)} s${clipped ? ` at ${num(f.best, 0)} ↑` : ""}`, x + 7, y + 2);
    const L = fea[fea.length - 1];
    const xe = xs(Math.max(lastT, elapsed)), ye = ys(L.best);
    ctx.fillStyle = T.ink; ctx.beginPath(); ctx.arc(xe, ye, 3.5, 0, 7); ctx.fill();
    ctx.textAlign = "right"; ctx.textBaseline = "bottom";
    ctx.fillText(num(L.best), Math.min(w - MR, xe - 4), ye - 4);
  }
  hover(ctx, pts, fea, xs, ys, xsl, tx, w, h, lb);
}

function stepLine(ctx, pts, xs, ys, tEnd) {
  ctx.beginPath();
  pts.forEach((p, i) => {
    const x = xs(p.t), y = ys(p.best);
    if (i === 0) ctx.moveTo(x, y); else { ctx.lineTo(x, ys(pts[i - 1].best)); ctx.lineTo(x, y); }
  });
  if (pts.length) ctx.lineTo(xs(Math.max(tEnd, pts[pts.length - 1].t)), ys(pts[pts.length - 1].best));
}

function hover(ctx, pts, fea, xs, ys, xsl, tx, w, h, lb) {
  if (!mouse || !pts.length || mouse.x < ML || mouse.x > w - MR) { tip.hidden = true; return; }
  const tv = xsl.inv(mouse.x);
  const t = opt.logx ? Math.pow(10, tv) - 1 : tv;
  // the state at time t: the last point at or before t
  let i = -1;
  for (let k = 0; k < pts.length; k++) if (pts[k].t <= t) i = k;
  if (i < 0) { tip.hidden = true; return; }
  const p = pts[i];
  let fbest = null, nimp = 0;
  for (const f of fea) if (f.t <= t) { fbest = f.best; nimp++; }
  ctx.strokeStyle = alpha(T.ink, 0.35); ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(Math.round(mouse.x) + 0.5, MT); ctx.lineTo(Math.round(mouse.x) + 0.5, h - MB); ctx.stroke();
  tip.innerHTML = `<div>t ${num(t)} s</div>` +
    (fbest !== null ? `<div>best ${num(fbest)}</div>` : `<div>infeasible · best ${num(p.best)}</div>`) +
    `<div>viol ${num(p.viol, 3)}</div>` +
    (lb && fbest ? `<div>gap to LB +${num((fbest / lb - 1) * 100)} %</div>` : "") +
    `<div class="muted">improvement ${nimp} · point ${i + 1}</div>`;
  tip.hidden = false;
  const tw = tip.offsetWidth;
  tip.style.left = (mouse.x + 12 + tw > w ? mouse.x - tw - 12 : mouse.x + 12) + "px";
  tip.style.top = "4px";
}
