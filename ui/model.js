// The plan's indexes, the job rows, the KPIs (docs/ui-design.md section 4) and the job filter.
import { lowerBound } from "./scale.js";

export const KINDS = ["pause", "pause_trip", "change", "service", "loaded", "hold", "empty", "blocked", "pushed", "idle"];
const EPS = 1e-6;

export function index(inst, plan) {
  const C = inst.cranes, n = inst.n;
  const idx = { C, n, inst, plan };
  idx.step = new Array(n).fill(null);
  if (plan) for (const s of plan.steps) idx.step[s.activity] = s;
  idx.succ = Array.from({ length: n }, () => []);
  inst.preds.forEach((ps, a) => ps.forEach((p) => idx.succ[p].push(a)));
  idx.segs = [];
  idx.traj = [];
  for (let c = 0; c < C; c++) {
    const ss = (plan && plan.segments && plan.segments[c]) || [];
    ss.forEach((s, i) => { s.c = c; s.i = i; });
    idx.segs.push(ss);
    idx.traj.push((plan && plan.traj && plan.traj[c]) || [[0, inst.init[c]]]);
  }
  idx.bySegAct = new Map();     // activity -> its segments
  for (const ss of idx.segs) for (const s of ss) {
    if (s.activity === null || s.activity === undefined) continue;
    if (!idx.bySegAct.has(s.activity)) idx.bySegAct.set(s.activity, []);
    idx.bySegAct.get(s.activity).push(s);
  }
  const lastT = Math.max(0, ...idx.traj.map((tr) => (tr.length ? tr[tr.length - 1][0] : 0)));
  idx.M = plan ? plan.makespan : 0;
  idx.extent = Math.max(idx.M || 0, (plan && plan.makespan_plain) || 0, lastT, 1);
  idx.lb = plan ? plan.lower_bound : inst.lower_bound;
  idx.lbKind = plan ? plan.lb_kind : inst.lb_kind;
  idx.optsAll = inst.options || null;
  idx.opts = plan && plan.options_applied ? inst.options : null;
  idx.ext = !!idx.opts;
  const o = idx.optsAll || {};
  idx.toolReq = (o.tools && o.tools.required) || null;
  idx.toolNames = (o.tools && o.tools.types) || [];
  idx.hold = new Map();
  if (plan) for (const h of plan.holds || []) idx.hold.set(h.activity, (idx.hold.get(h.activity) || 0) + (h.end - h.start));
  idx.pmin = Math.min(...inst.minpos, 0) - 0.02 * inst.length;
  idx.pmax = Math.max(...inst.maxpos, inst.length) + 0.02 * inst.length;
  idx.contacts = plan ? contacts(inst, idx.traj) : [];
  idx.rows = rows(inst, plan, idx);
  return idx;
}

// a crane's position at time t (piecewise-linear trajectory)
export function posAt(tr, t) {
  if (!tr.length) return NaN;
  if (t <= tr[0][0]) return tr[0][1];
  const last = tr[tr.length - 1];
  if (t >= last[0]) return last[1];
  let i = lowerBound(tr, t, (p) => p[0]);
  if (i === 0) return tr[0][1];
  const [t0, x0] = tr[i - 1], [t1, x1] = tr[i];
  return t1 - t0 < 1e-12 ? x1 : x0 + (x1 - x0) * (t - t0) / (t1 - t0);
}

// intervals where neighbours touch: gap within 0.5 % of the safety distance
function contacts(inst, traj) {
  const out = [];
  const tol = inst.safety * 1.005 + 1e-9;
  for (let c = 0; c + 1 < inst.cranes; c++) {
    const a = traj[c], b = traj[c + 1];
    if (!a.length || !b.length) continue;
    const ts = [...new Set([...a.map((p) => p[0]), ...b.map((p) => p[0])])].sort((x, y) => x - y);
    let open = null;
    for (let i = 0; i < ts.length; i++) {
      const t = ts[i];
      const g = posAt(b, t) - posAt(a, t);
      const touch = g <= tol;
      if (touch && open === null) open = t;
      if (!touch && open !== null) {
        if (ts[i - 1] - open > 1e-6) out.push({ c, t0: open, t1: ts[i - 1] });
        open = null;
      }
    }
    if (open !== null && ts[ts.length - 1] - open > 1e-6) out.push({ c, t0: open, t1: ts[ts.length - 1] });
  }
  return out;
}

function rows(inst, plan, idx) {
  const M = idx.M || 0;
  const out = [];
  for (let a = 0; a < inst.n; a++) {
    const s = idx.step[a];
    const due = inst.due[a] > 0 ? inst.due[a] : null;
    const r = {
      a, crane: s ? s.crane : null, P: inst.pickup[a], D: inst.dropoff[a], ready: inst.ready[a],
      start: s ? s.start : null, pick: s ? s.pick : null, end: s ? s.end : null, due,
      slack: s && due !== null ? due - s.end : null,
      delay: s ? s.pick - inst.ready[a] : null,
      tool: idx.toolReq ? idx.toolReq[a] : null,
      preds: inst.preds[a].length,
      hold: idx.hold.get(a) || 0,
      allowed: inst.allowed[a],
    };
    r.late = r.slack !== null && r.slack < -EPS;
    r.tight = r.slack !== null && !r.late && M > 0 && r.slack < 0.05 * M;
    out.push(r);
  }
  return out;
}

// ------------------------------------------------------------------ KPIs

export function kpis(inst, plan, idx) {
  if (!plan) return null;
  const C = inst.cranes, M = plan.makespan;
  const K = { makespan: M, makespan_plain: plan.makespan_plain, lower_bound: plan.lower_bound, lb_kind: plan.lb_kind };
  K.gap_lb = plan.lower_bound > 0 ? M / plan.lower_bound - 1 : null;
  K.feasible = plan.feasible;
  K.check_ok = plan.check ? plan.check.ok : plan.feasible;
  K.violations = plan.check ? plan.check.messages.length : 0;
  K.messages = plan.check ? plan.check.messages : [];
  K.time = [];
  K.dist = [];
  K.pushes = [];
  K.jobs = new Array(C).fill(0);
  for (const s of plan.steps) K.jobs[s.crane]++;
  for (let c = 0; c < C; c++) {
    const tm = Object.fromEntries(KINDS.map((k) => [k, 0]));
    const ds = { empty: 0, loaded: 0, pushed: 0, other: 0 };
    let pc = 0, pt = 0, pd = 0, inPush = false;
    let covered = 0;
    for (const s of idx.segs[c]) {
      const t0 = Math.max(0, s.t0), t1 = Math.min(M, s.t1);
      if (t1 > t0) {
        const f = (t1 - t0) / ((s.t1 - s.t0) || 1);
        const d = Math.abs(s.x1 - s.x0) * f;
        tm[s.kind] += t1 - t0;
        covered += t1 - t0;
        if (s.kind in ds) ds[s.kind] += d; else ds.other += d;
        if (s.kind === "pushed") {
          if (!inPush) pc++;
          pt += t1 - t0; pd += d;
        }
      }
      inPush = s.kind === "pushed";
    }
    tm.idle += Math.max(0, M - covered);     // a crane that stops before M stands idle
    K.time.push(tm);
    K.dist.push(ds);
    K.pushes.push({ count: pc, time: pt, dist: pd });
  }
  const sum = (f) => K.time.reduce((a, tm, c) => a + f(tm, c), 0);
  K.busyTime = K.time.map((t) => t.service + t.loaded + t.hold + t.empty + t.change);
  K.busy = K.busyTime.map((b) => (M > 0 ? b / M : 0));
  K.util = K.time.map((t) => (M > 0 ? (t.service + t.loaded) / M : 0));
  const bmin = Math.min(...K.busyTime), bmax = Math.max(...K.busyTime);
  K.balance = bmin > 0 ? bmax / bmin : null;
  K.dist_empty = K.dist.reduce((a, d) => a + d.empty, 0);
  K.dist_loaded = K.dist.reduce((a, d) => a + d.loaded, 0);
  K.dist_pushed = K.dist.reduce((a, d) => a + d.pushed, 0);
  const dt = K.dist_empty + K.dist_loaded + K.dist_pushed;
  K.loaded_share = dt > 0 ? K.dist_loaded / dt : null;
  K.push_count = K.pushes.reduce((a, p) => a + p.count, 0);
  K.push_time = K.pushes.reduce((a, p) => a + p.time, 0);
  K.push_dist = K.pushes.reduce((a, p) => a + p.dist, 0);
  K.blocked_total = sum((t) => t.blocked);
  const rs = idx.rows.filter((r) => r.pick !== null);
  K.delay_total = rs.reduce((a, r) => a + r.delay, 0);
  const dmax = rs.reduce((m, r) => (r.delay > (m ? m.delay : -Infinity) ? r : m), null);
  K.delay_max = dmax ? dmax.delay : null; K.delay_max_act = dmax ? dmax.a : null;
  K.flow_mean = rs.length ? rs.reduce((a, r) => a + (r.end - r.ready), 0) / rs.length : null;
  K.sum_end = rs.reduce((a, r) => a + r.end, 0);
  const dd = rs.filter((r) => r.due !== null);
  K.due_count = dd.length;
  if (dd.length) {
    const m = dd.reduce((x, r) => (r.slack < x.slack ? r : x));
    K.slack_min = m.slack; K.slack_min_act = m.a;
    K.slack_mean = dd.reduce((a, r) => a + r.slack, 0) / dd.length;
  } else { K.slack_min = K.slack_mean = K.slack_min_act = null; }
  K.tight = dd.filter((r) => r.tight).length;
  const late = dd.filter((r) => r.late);
  K.late = late.length;
  K.tardiness_total = late.reduce((a, r) => a - r.slack, 0);
  K.tardiness_max = late.reduce((a, r) => Math.max(a, -r.slack), 0);
  // ext options
  const o = idx.opts;
  K.ext = !!o;
  if (o) {
    const hs = plan.holds || [];
    K.holds = { count: hs.length, time: hs.reduce((a, h) => a + h.end - h.start, 0),
      max: hs.reduce((a, h) => Math.max(a, h.end - h.start), 0), limit: o.max_excess_loaded ?? null };
    K.changes = [];
    for (let c = 0; c < C; c++) {
      const ch = (plan.changes || []).filter((x) => x.crane === c);
      K.changes.push({ stops: ch.length, switches: ch.filter((x) => x.to >= 0).length,
        time: ch.reduce((a, x) => a + x.end - x.start, 0) });
    }
    K.change_stops = K.changes.reduce((a, x) => a + x.stops, 0);
    K.change_switches = K.changes.reduce((a, x) => a + x.switches, 0);
    K.pauses = (plan.pauses || []).map((p) => {
      const d = (o.pauses || [])[p.index] || {};
      return { index: p.index, crane: p.crane, start: p.start, earliest: d.earliest,
        latest: d.latest_end !== undefined ? d.latest_end - d.duration : null };
    });
  }
  return K;
}

// ------------------------------------------------------------------ the job filter

// "17", "12-20", "c1", "late", "tight", "pred:9" combined with AND; commas mean OR within a term list
export function parseFilter(text) {
  const terms = text.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return terms.map((term) => {
    const alts = term.split(",").filter(Boolean).map((t) => {
      let m;
      if ((m = t.match(/^(\d+)-(\d+)$/))) { const a = +m[1], b = +m[2]; return (r) => r.a >= a && r.a <= b; }
      if ((m = t.match(/^\d+$/))) { const a = +t; return (r) => r.a === a; }
      if ((m = t.match(/^c(\d)$/))) { const c = +m[1]; return (r) => r.crane === c; }
      if (t === "late") return (r) => r.late;
      if (t === "tight") return (r) => r.tight || r.late;
      if ((m = t.match(/^pred:(\d+)$/))) { const p = +m[1]; return (r, inst) => inst.preds[r.a].includes(p); }
      if ((m = t.match(/^succ:(\d+)$/))) { const s = +m[1]; return (r, inst) => inst.preds[s].includes(r.a); }
      if ((m = t.match(/^tool:(\d+)$/))) { const k = +m[1]; return (r) => r.tool === k; }
      return () => true;              // an unknown term filters nothing
    });
    return (r, inst) => alts.some((f) => f(r, inst));
  });
}

export function applyFilter(idx, f) {
  if (!idx) return null;
  const preds = parseFilter(f.text || "");
  const active = preds.length || f.cranes || f.due || f.preds;
  if (!active) return null;
  const vis = new Set();
  for (const r of idx.rows) {
    if (f.cranes && r.crane !== null && !f.cranes.has(r.crane)) continue;
    if (f.due && r.due === null) continue;
    if (f.preds && r.preds === 0) continue;
    if (!preds.every((p) => p(r, idx.inst))) continue;
    vis.add(r.a);
  }
  return vis;
}
