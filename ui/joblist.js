// The job list: a virtualised table, multi-key sorting, the filter, two-way linking with the diagram.
import { store } from "./store.js";
import { craneColor } from "./theme.js";
import { fmtT, num, esc } from "./scale.js";
import { applyFilter } from "./model.js";
import { select, hoverJob, fitJob } from "./view.js";

const ROW = 22;
const COLS = [
  { key: "a", label: "#", w: "34px", def: true, title: "activity (0-based)" },
  { key: "crane", label: "Cr", w: "34px", def: true, title: "crane" },
  { key: "P", label: "P→D", w: "minmax(64px, 1.2fr)", def: true, title: "pickup → dropoff", sort: (r) => r.P },
  { key: "ready", label: "Ready", w: "1fr", def: true, t: true },
  { key: "pick", label: "Pick", w: "1fr", def: true, t: true },
  { key: "end", label: "End", w: "1fr", def: true, t: true, title: "planned drop" },
  { key: "due", label: "Due", w: "1fr", def: true, t: true },
  { key: "slack", label: "Slack", w: "1fr", def: true, title: "due − end" },
  { key: "delay", label: "Delay", w: "1fr", title: "pick − ready" },
  { key: "start", label: "Start", w: "1fr", t: true, title: "the step start" },
  { key: "tool", label: "Tool", w: "40px" },
  { key: "preds", label: "Preds", w: "42px" },
  { key: "hold", label: "Hold", w: "1fr", title: "time standing loaded (ext)" },
  { key: "allowed", label: "Allowed", w: "52px", sort: (r) => r.allowed[0] * 10 + r.allowed[1] },
];

let shown = new Set(COLS.filter((c) => c.def).map((c) => c.key));
let sortKeys = [{ key: "pick", dir: 1 }];
let body, spacer, head, countEl, rowsEl;
let lastRange = "";

export function initJobList() {
  body = document.getElementById("job-body");
  spacer = document.getElementById("job-spacer");
  head = document.getElementById("job-head");
  countEl = document.getElementById("job-count");
  rowsEl = document.createElement("div");
  body.appendChild(rowsEl);
  try {
    const s = JSON.parse(localStorage.getItem("crane-cols") || "null");
    if (Array.isArray(s)) shown = new Set(s.filter((k) => COLS.some((c) => c.key === k)));
  } catch { /* defaults */ }
  buildColsMenu();
  const input = document.getElementById("job-filter");
  input.addEventListener("input", () => setFilter({ text: input.value }));
  document.getElementById("f-due").addEventListener("change", (e) => setFilter({ due: e.target.checked }));
  document.getElementById("f-preds").addEventListener("change", (e) => setFilter({ preds: e.target.checked }));
  document.getElementById("f-dim").addEventListener("change", (e) => setFilter({ dim: e.target.checked }));
  body.addEventListener("scroll", () => renderRows(true));
  new ResizeObserver(() => renderRows(true)).observe(body);
  body.addEventListener("click", (e) => {
    const row = e.target.closest(".job-row");
    if (row) select({ kind: "job", id: +row.dataset.a }, "list");
  });
  body.addEventListener("dblclick", (e) => {
    const row = e.target.closest(".job-row");
    if (row) fitJob(+row.dataset.a, true);
  });
  body.addEventListener("mousemove", (e) => {
    const row = e.target.closest(".job-row");
    hoverJob(row ? +row.dataset.a : null);
  });
  body.addEventListener("mouseleave", () => hoverJob(null));
  body.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); e.stopPropagation(); step(e.key === "ArrowDown" ? 1 : -1); }
    if (e.key === "Enter") { const s = store.s.sel; if (s && s.kind === "job") fitJob(s.id, true); }
  });
  head.addEventListener("click", (e) => {
    const sp = e.target.closest("span[data-key]");
    if (!sp) return;
    const key = sp.dataset.key;
    const i = sortKeys.findIndex((k) => k.key === key);
    if (e.shiftKey) {
      if (i >= 0) sortKeys[i].dir *= -1; else sortKeys.push({ key, dir: 1 });
    } else if (i === 0) sortKeys[0].dir *= -1;
    else sortKeys = [{ key, dir: 1 }];
    recompute();
  });
  store.on(["idx", "filter"], recompute);
  store.on(["sel", "hover", "theme", "layers"], () => renderRows(false));
  store.on(["sel"], (s) => { if (s.sel && s.sel.kind === "job" && s.selFrom !== "list") scrollTo(s.sel.id); });
}

function setFilter(patch) {
  store.set({ filter: { ...store.s.filter, ...patch } });
}

export function toggleCraneChip(c) {
  const f = store.s.filter;
  const C = store.s.idx ? store.s.idx.C : 0;
  let set = f.cranes ? new Set(f.cranes) : new Set([...Array(C).keys()]);
  if (set.has(c)) set.delete(c); else set.add(c);
  if (set.size === C) set = null;
  setFilter({ cranes: set });
}

function buildChips() {
  const idx = store.s.idx;
  const el = document.getElementById("crane-chips");
  if (!idx) { el.innerHTML = ""; return; }
  const f = store.s.filter.cranes;
  el.innerHTML = [...Array(idx.C).keys()].map((c) =>
    `<span class="cchip${f && !f.has(c) ? " off" : ""}" data-c="${c}" title="show / hide crane ${c}"><i style="background:${craneColor(c)}"></i>c${c}</span>`).join("");
  el.onclick = (e) => { const ch = e.target.closest(".cchip"); if (ch) toggleCraneChip(+ch.dataset.c); };
}

function buildColsMenu() {
  const m = document.getElementById("cols-menu");
  m.innerHTML = COLS.map((c) => `<label><input type="checkbox" data-col="${c.key}"${shown.has(c.key) ? " checked" : ""}> ${esc(c.label)}${c.title ? ` <span class="muted">${esc(c.title)}</span>` : ""}</label>`).join("");
  m.onchange = (e) => {
    const k = e.target.dataset.col;
    if (!k) return;
    if (e.target.checked) shown.add(k); else shown.delete(k);
    if (!shown.size) shown.add("a");
    try { localStorage.setItem("crane-cols", JSON.stringify([...shown])); } catch { /* private */ }
    renderHead(); renderRows(false);
  };
  const btn = document.getElementById("cols-btn");
  btn.onclick = (e) => { e.stopPropagation(); m.hidden = !m.hidden; };
  document.addEventListener("click", (e) => { if (!m.hidden && !m.contains(e.target) && e.target !== btn) m.hidden = true; });
}

function cols() { return COLS.filter((c) => shown.has(c.key)); }

function sortVal(c, r) {
  if (c.sort) return c.sort(r);
  const v = r[c.key];
  return v === null || v === undefined ? Infinity : v;
}

function recompute() {
  const { idx, filter } = store.s;
  buildChips();
  if (!idx) { store.set({ order: [], visible: null }); renderHead(); return; }
  const visible = applyFilter(idx, filter);
  const rows = idx.rows.filter((r) => !visible || visible.has(r.a));
  const keys = sortKeys.map((k) => ({ c: COLS.find((c) => c.key === k.key), dir: k.dir }));
  rows.sort((x, y) => {
    for (const { c, dir } of keys) {
      const a = sortVal(c, x), b = sortVal(c, y);
      if (a < b) return -dir;
      if (a > b) return dir;
    }
    return x.a - y.a;
  });
  const order = rows.map((r) => r.a);
  store.s.order = order;
  store.set({ visible, order });
  countEl.textContent = `${order.length} / ${idx.n}`;
  renderHead();
  renderRows(false);
}

function renderHead() {
  const cs = cols();
  const tpl = cs.map((c) => c.w).join(" ");
  head.style.gridTemplateColumns = tpl;
  head.innerHTML = cs.map((c) => {
    const i = sortKeys.findIndex((k) => k.key === c.key);
    const arrow = i < 0 ? "" : (sortKeys[i].dir > 0 ? "▲" : "▼") + (sortKeys.length > 1 ? i + 1 : "");
    return `<span data-key="${c.key}" title="${esc(c.title || c.label)} (shift-click: add a sort key)">${esc(c.label)}${arrow ? " " + arrow : ""}</span>`;
  }).join("");
}

function cell(c, r, idx) {
  switch (c.key) {
    case "a": return `<span>${r.a}</span>`;
    case "crane": return r.crane === null ? "<span>—</span>" : `<span class="crn"><i style="background:${craneColor(r.crane)}"></i>${r.crane}</span>`;
    case "P": return `<span>${num(r.P, 0)}→${num(r.D, 0)}</span>`;
    case "slack": {
      if (r.slack === null) return "<span class=\"muted\">—</span>";
      const cls = r.late ? "late" : r.tight ? "tight" : "";
      return `<span class="${cls}" title="${num(r.slack, 3)}${r.late ? " · late" : r.tight ? " · tight: below 5 % of the makespan" : ""}">${r.late ? "⚠ " : ""}${short(r.slack)}</span>`;
    }
    case "tool": {
      if (r.tool === null || r.tool === undefined || r.tool < 0) return "<span class=\"muted\">—</span>";
      return `<span title="${esc(idx.toolNames[r.tool] || "")}">T${r.tool}</span>`;
    }
    case "allowed": return `<span>${r.allowed[0]}–${r.allowed[1]}</span>`;
    case "preds": return `<span title="${idx.inst.preds[r.a].join(", ")}">${r.preds || ""}</span>`;
    case "hold": return `<span>${r.hold ? num(r.hold) : ""}</span>`;
    case "delay": return `<span>${r.delay === null ? "—" : short(r.delay)}</span>`;
    default: {
      const v = r[c.key];
      return `<span title="${v === null || v === undefined ? "" : num(v, 3)}">${v === null || v === undefined ? "—" : c.t ? fmtT(v, Math.abs(v) >= 1000 ? 0 : 1) : short(v)}</span>`;
    }
  }
}

// one decimal below 1000, none above: the columns are narrow
function short(v) { return num(v, Math.abs(v) >= 1000 ? 0 : 1); }

function renderRows(onlyIfMoved) {
  const { idx, order, sel, hover } = store.s;
  if (!idx) { rowsEl.innerHTML = ""; spacer.style.height = "0px"; return; }
  spacer.style.height = order.length * ROW + "px";
  const top = body.scrollTop, hgt = body.clientHeight;
  const i0 = Math.max(0, Math.floor(top / ROW) - 10), i1 = Math.min(order.length, Math.ceil((top + hgt) / ROW) + 10);
  const key = `${i0}:${i1}`;
  if (onlyIfMoved && key === lastRange) return;
  lastRange = key;
  const cs = cols();
  const tpl = cs.map((c) => c.w).join(" ");
  const selA = sel && sel.kind === "job" ? sel.id : -1, hovA = hover && hover.kind === "job" ? hover.id : -1;
  let html = "";
  for (let i = i0; i < i1; i++) {
    const r = idx.rows[order[i]];
    html += `<div class="job-row${r.a === selA ? " sel" : ""}${r.a === hovA ? " hov" : ""}" data-a="${r.a}" style="top:${i * ROW}px;grid-template-columns:${tpl}">` +
      cs.map((c) => cell(c, r, idx)).join("") + "</div>";
  }
  rowsEl.innerHTML = html;
}

function scrollTo(a) {
  const i = store.s.order.indexOf(a);
  if (i < 0) return;
  const y = i * ROW;
  if (y < body.scrollTop || y + ROW > body.scrollTop + body.clientHeight) {
    body.scrollTop = Math.max(0, y - body.clientHeight / 2);
  }
  renderRows(false);
}

// next / previous job in the list order (keys N / P and the arrows)
export function step(d) {
  const { order, sel } = store.s;
  if (!order.length) return;
  let i = sel && sel.kind === "job" ? order.indexOf(sel.id) : -1;
  i = i < 0 ? (d > 0 ? 0 : order.length - 1) : Math.max(0, Math.min(order.length - 1, i + d));
  select({ kind: "job", id: order[i] }, "key");
  scrollTo(order[i]);
}
