// The per-crane lanes (Gantt): one lane per crane on the diagram's time axis, filled by segment kind.
import { store } from "./store.js";
import { T, craneColor, alpha } from "./theme.js";
import { linear, fit, hatch, lowerBound, fmtT, num } from "./scale.js";
import { ML, MR, KIND_LABEL } from "./diagram.js";
import { select, hoverJob } from "./view.js";

const LANE = 16, GAP = 4;
let wrap, canvas, queued = false, mouse = null;

export function initLanes() {
  wrap = document.getElementById("lanes-wrap");
  canvas = document.getElementById("lanes");
  new ResizeObserver(queue).observe(wrap);
  store.on(["view", "idx", "theme", "sel", "hover", "focus", "visible", "filter"], queue);
  canvas.addEventListener("pointermove", (e) => { mouse = local(e); const s = segAt(mouse); hoverJob(s ? s.activity ?? null : null); canvas.title = s ? title(s) : ""; });
  canvas.addEventListener("pointerleave", () => { mouse = null; hoverJob(null); });
  canvas.addEventListener("click", (e) => {
    const s = segAt(local(e));
    select(s && s.activity !== null && s.activity !== undefined ? { kind: "job", id: s.activity } : null, "lanes");
  });
}

function title(s) {
  return `c${s.c} · ${KIND_LABEL[s.kind] || s.kind}${s.activity !== null && s.activity !== undefined ? " · job " + s.activity : ""}\n${fmtT(s.t0)} – ${fmtT(s.t1)} (${num(s.t1 - s.t0)} s)`;
}

function local(e) {
  const r = canvas.getBoundingClientRect();
  return { x: e.clientX - r.left, y: e.clientY - r.top };
}

function queue() {
  if (queued) return;
  queued = true;
  requestAnimationFrame(() => { queued = false; draw(); });
}

function laneY(C, c) { return GAP + (C - 1 - c) * (LANE + GAP); }

function scale() {
  const { view } = store.s;
  return linear(view.t0, view.t1, ML, wrap.clientWidth - MR);
}

function segAt(p) {
  const idx = store.s.idx;
  if (!idx || !idx.plan) return null;
  const xs = scale();
  for (let c = 0; c < idx.C; c++) {
    const y = laneY(idx.C, c);
    if (p.y < y || p.y > y + LANE) continue;
    const t = xs.inv(p.x);
    const ss = idx.segs[c];
    const i = lowerBound(ss, t, (s) => s.t1);
    if (i < ss.length && ss[i].t0 <= t) return ss[i];
  }
  return null;
}

const FILL = {
  service: 1, loaded: 0.85, hold: 0.85, empty: 0.45, pushed: 0.45, blocked: 0.2, pause_trip: 0.3,
};

function draw() {
  const idx = store.s.idx;
  const C = idx ? idx.C : 2;
  const h = GAP + C * (LANE + GAP);
  if (wrap.style.height !== h + "px") wrap.style.height = h + "px";
  const { ctx, w } = fit(canvas, wrap.clientWidth, h);
  ctx.fillStyle = T.surface; ctx.fillRect(0, 0, w, h);
  if (!idx || !idx.plan) return;
  const { view, sel, hover, focus, visible, filter } = store.s;
  const xs = scale();
  const selJob = sel && sel.kind === "job" ? sel.id : null;
  const hovJob = hover && hover.kind === "job" ? hover.id : null;
  ctx.font = "11px system-ui, sans-serif"; ctx.textBaseline = "middle";
  for (let c = 0; c < C; c++) {
    const y = laneY(C, c);
    const col = craneColor(c);
    ctx.fillStyle = alpha(T.grid, 0.5); ctx.fillRect(ML, y, w - ML - MR, LANE);
    ctx.fillStyle = T.ink2; ctx.textAlign = "right"; ctx.fillText("c" + c, ML - 6, y + LANE / 2);
    ctx.fillStyle = col; ctx.fillRect(ML - 4, y + 3, 3, LANE - 6);
    ctx.save();
    ctx.beginPath(); ctx.rect(ML, y, w - ML - MR, LANE); ctx.clip();
    const ss = idx.segs[c];
    let i = lowerBound(ss, view.t0, (s) => s.t1);
    const boxes = [];
    for (; i < ss.length && ss[i].t0 <= view.t1; i++) {
      const s = ss[i];
      if (s.kind === "idle") continue;
      const x0 = xs(s.t0), x1 = Math.max(xs(s.t1), x0 + 0.8);
      let dim = focus !== null && c !== focus;
      if (selJob !== null && s.activity !== selJob && s.kind !== "pause" && s.kind !== "pause_trip") dim = true;
      if (selJob === null && filter.dim && visible && s.activity !== null && s.activity !== undefined && !visible.has(s.activity)) dim = true;
      const am = dim ? 0.3 : 1;
      if (s.kind === "change" || s.kind === "pause") {
        ctx.fillStyle = alpha(T.muted, 0.45 * am); ctx.fillRect(x0, y, x1 - x0, LANE);
        if (s.kind === "pause") { ctx.fillStyle = hatch(ctx, alpha(T.ink2, 0.7 * am), 45, 5); ctx.fillRect(x0, y, x1 - x0, LANE); }
        if (s.kind === "change" && x1 - x0 > 9) { ctx.fillStyle = T.ink; ctx.textAlign = "center"; ctx.fillText("T", (x0 + x1) / 2, y + LANE / 2); }
        continue;
      }
      ctx.fillStyle = alpha(col, (FILL[s.kind] ?? 0.4) * am);
      ctx.fillRect(x0, y + 1, x1 - x0, LANE - 2);
      if (s.kind === "pushed") { ctx.fillStyle = hatch(ctx, alpha(T.surface, 0.8), 45, 5); ctx.fillRect(x0, y + 1, x1 - x0, LANE - 2); }
      if (s.kind === "hold") { ctx.fillStyle = hatch(ctx, alpha(T.surface, 0.9), 135, 3); ctx.fillRect(x0, y + 1, x1 - x0, LANE - 2); }
      if (s.kind === "loaded" && x1 - x0 >= 24) {
        const label = String(s.activity);
        const xm = (x0 + x1) / 2;
        if (!boxes.some((b) => Math.abs(b - xm) < 20)) {
          boxes.push(xm);
          ctx.fillStyle = col === T.c3 && !T.dark ? T.ink : "#ffffff"; ctx.textAlign = "center"; ctx.fillText(label, xm, y + LANE / 2 + 0.5);
        }
      }
      if (s.activity !== null && (s.activity === selJob || s.activity === hovJob)) {
        ctx.strokeStyle = T.ink; ctx.lineWidth = s.activity === selJob ? 2 : 1;
        ctx.strokeRect(x0 + 0.5, y + 1.5, x1 - x0 - 1, LANE - 3);
      }
    }
    ctx.restore();
  }
  // makespan marker
  const M = idx.M;
  if (M >= view.t0 && M <= view.t1) {
    ctx.strokeStyle = T.ink; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(Math.round(xs(M)) + 0.5, 0); ctx.lineTo(Math.round(xs(M)) + 0.5, h); ctx.stroke();
  }
}
