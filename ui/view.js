// The shared time window and the selection: every view zooms, pans and selects through these.
import { store } from "./store.js";

export const MIN_WINDOW = 5;

function extent() {
  const idx = store.s.idx;
  return idx ? idx.extent : 1000;
}

export function clampView(t0, t1) {
  const E = extent();
  const lo = -0.02 * E, hi = 1.1 * E;
  let w = Math.max(MIN_WINDOW, Math.min(t1 - t0, hi - lo));
  if (t0 < lo) t0 = lo;
  if (t0 + w > hi) t0 = hi - w;
  return { t0, t1: t0 + w };
}

export function setView(t0, t1) {
  const v = clampView(t0, t1);
  const cur = store.s.view;
  if (Math.abs(cur.t0 - v.t0) < 1e-9 && Math.abs(cur.t1 - v.t1) < 1e-9) return;
  store.set({ view: v });
}

export function zoomAt(t, factor) {
  const { t0, t1 } = store.s.view;
  setView(t - (t - t0) * factor, t + (t1 - t) * factor);
}

export function zoomCenter(factor) {
  const { t0, t1 } = store.s.view;
  zoomAt((t0 + t1) / 2, factor);
}

export function panBy(dt) {
  const { t0, t1 } = store.s.view;
  setView(t0 + dt, t1 + dt);
}

export function resetView() {
  const idx = store.s.idx;
  if (!idx) return setView(0, 1000);
  const end = Math.max(idx.extent, idx.lb || 0) * 1.03;
  setView(0, end);
}

export function fitRange(a, b, margin = 0.2) {
  if (!(b > a)) { a -= MIN_WINDOW; b += MIN_WINDOW; }
  const w = b - a;
  setView(a - w * margin / 2, b + w * margin / 2);
}

export function jobRange(a) {
  const idx = store.s.idx;
  const s = idx && idx.step[a];
  if (!s) return null;
  return [Math.min(s.start, s.pick), s.end];
}

// move the window only if the job isn't inside it (docs/ui-design.md 3.2)
export function ensureJob(a) {
  const r = jobRange(a);
  if (!r) return;
  const { t0, t1 } = store.s.view;
  const w = t1 - t0, len = r[1] - r[0];
  if (r[0] >= t0 && r[1] <= t1) return;
  if (len > 0.6 * w) return fitRange(r[0], r[1], 0.2);
  const mid = (r[0] + r[1]) / 2;
  setView(mid - w / 2, mid + w / 2);
}

// fit the job with its predecessors and successors
export function fitJob(a, related = true) {
  const idx = store.s.idx;
  const r = jobRange(a);
  if (!r) return;
  let [lo, hi] = r;
  if (related) {
    for (const p of [...idx.inst.preds[a], ...idx.succ[a]]) {
      const q = jobRange(p);
      if (q) { lo = Math.min(lo, q[0]); hi = Math.max(hi, q[1]); }
    }
    // the ready time if it is near; a far due date would zoom out to nothing
    const ready = idx.inst.ready[a];
    if (ready >= lo - 2 * (hi - lo)) lo = Math.min(lo, ready);
  }
  fitRange(lo, hi, 0.2);
}

export function fitSelection() {
  const { sel, idx, plan } = store.s;
  if (!sel || !idx) return;
  if (sel.kind === "job") return fitJob(sel.id, false);
  if (sel.kind === "pause" && plan) {
    const p = plan.pauses.find((x) => x.index === sel.id);
    if (p) return fitRange(p.trip_start, p.end, 0.4);
  }
  if (sel.kind === "change" && plan) {
    const c = plan.changes[sel.id];
    if (c) return fitRange(c.start - 60, c.end + 60, 0.4);
  }
  if (sel.kind === "zone" && idx.optsAll) {
    const z = (idx.optsAll.zones || [])[sel.id];
    if (z) return fitRange(z.from, z.to, 0.6);
  }
}

// select something; from: "diagram" | "list" | "lanes" | "key"
export function select(sel, from = "diagram") {
  store.set({ sel, selFrom: from });
  if (sel && sel.kind === "job" && from !== "diagram" && from !== "lanes") ensureJob(sel.id);
}

export function hoverJob(a) {
  const h = store.s.hover;
  if (a === null || a === undefined) {
    if (h) store.set({ hover: null });
    return;
  }
  if (h && h.kind === "job" && h.id === a) return;
  store.set({ hover: { kind: "job", id: a } });
}
