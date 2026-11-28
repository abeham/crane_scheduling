// Scales, ticks, number and time formatting, canvas sizing.
import { store } from "./store.js";

export function linear(d0, d1, r0, r1) {
  const k = (r1 - r0) / ((d1 - d0) || 1);
  const f = (v) => r0 + (v - d0) * k;
  f.inv = (p) => d0 + (p - r0) / k;
  f.k = k;
  return f;
}

// "nice" ticks: steps of 1, 2, 5 x 10^k
export function ticks(a, b, approx) {
  const span = b - a;
  if (!(span > 0)) return [];
  const raw = span / Math.max(1, approx);
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const m = raw / p;
  const step = (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * p;
  const out = [];
  for (let v = Math.ceil(a / step) * step; v <= b + step * 1e-9; v += step) out.push(+v.toFixed(10));
  out.step = step;
  return out;
}

// time ticks on an h:mm:ss axis prefer 1, 2, 5, 10, 15, 30 s/min/h steps
export function timeTicks(a, b, approx) {
  if (!store.s.layers.hms) return ticks(a, b, approx);
  const raw = (b - a) / Math.max(1, approx);
  const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600];
  const step = steps.find((s) => s >= raw) || ticks(a, b, approx).step;
  const out = [];
  for (let v = Math.ceil(a / step) * step; v <= b + 1e-9; v += step) out.push(v);
  out.step = step;
  return out;
}

export function num(v, d = 1) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return Number(v).toFixed(d);
}

export function fmtT(t, d = 1) {
  if (t === null || t === undefined || Number.isNaN(t)) return "—";
  if (!store.s.layers.hms) return num(t, d);
  const neg = t < 0;
  let s = Math.abs(t);
  const h = Math.floor(s / 3600); s -= h * 3600;
  const m = Math.floor(s / 60); s -= m * 60;
  const ss = s.toFixed(Math.abs(t) < 60 ? d : 0).padStart(2, "0");
  return (neg ? "-" : "") + (h ? `${h}:${String(m).padStart(2, "0")}:` : `${m}:`) + ss;
}

export function fmtTick(t, step) {
  if (!store.s.layers.hms) return step < 1 ? t.toFixed(1) : String(Math.round(t));
  return fmtT(t, 0);
}

export function pct(v, d = 1) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return (v * 100).toFixed(d) + " %";
}

// size a canvas to its wrapper at devicePixelRatio; returns {ctx, w, h} in CSS px
export function fit(canvas, w, h) {
  const dpr = window.devicePixelRatio || 1;
  const W = Math.max(1, Math.round(w * dpr)), H = Math.max(1, Math.round(h * dpr));
  if (canvas.width !== W || canvas.height !== H) {
    canvas.width = W; canvas.height = H;
    canvas.style.width = w + "px"; canvas.style.height = h + "px";
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h };
}

// a hatch pattern (45 or 135 degrees) in a colour
const patterns = new Map();
export function hatch(ctx, color, angle = 45, gap = 6, width = 1) {
  const key = `${color}|${angle}|${gap}|${width}`;
  if (patterns.has(key)) return patterns.get(key);
  const c = document.createElement("canvas");
  const dpr = window.devicePixelRatio || 1;
  c.width = c.height = Math.round(gap * dpr);
  const g = c.getContext("2d");
  g.scale(dpr, dpr);
  g.strokeStyle = color; g.lineWidth = width;
  g.beginPath();
  if (angle === 45) { g.moveTo(0, gap); g.lineTo(gap, 0); g.moveTo(-1, 1); g.lineTo(1, -1); g.moveTo(gap - 1, gap + 1); g.lineTo(gap + 1, gap - 1); } else { g.moveTo(0, 0); g.lineTo(gap, gap); g.moveTo(gap - 1, -1); g.lineTo(gap + 1, 1); g.moveTo(-1, gap - 1); g.lineTo(1, gap + 1); }
  g.stroke();
  const p = ctx.createPattern(c, "repeat");
  p.setTransform?.(new DOMMatrix().scale(1 / dpr));
  patterns.set(key, p);
  return p;
}
export function clearPatterns() { patterns.clear(); }

export function lowerBound(arr, v, key) {
  let lo = 0, hi = arr.length;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (key(arr[m]) < v) lo = m + 1; else hi = m;
  }
  return lo;
}

export function esc(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}
