// Bootstrap: loads instances and plans, wires the panels, URL hash, keyboard shortcuts.
import { store } from "./store.js";
import { api } from "./api.js";
import { initTheme } from "./theme.js";
import { index, kpis } from "./model.js";
import { num, fmtT, esc } from "./scale.js";
import { initDiagram } from "./diagram.js";
import { initLanes } from "./lanes.js";
import { initMinimap } from "./minimap.js";
import { initJobList, step } from "./joblist.js";
import { initKpis, closePop } from "./kpis.js";
import { initProgress } from "./progress.js";
import { initSolve, attach, run, stop, toggleFreeze, showPending } from "./solve.js";
import { resetView, zoomCenter, panBy, fitSelection, select, setView } from "./view.js";

const $ = (id) => document.getElementById(id);
let loadSeq = 0;
let badgeTimer = null;

// ------------------------------------------------------------------ loading

async function loadInstance(name, want = {}) {
  const seq = ++loadSeq;
  store.set({ instName: name, inst: null, plan: null, idx: null, kpis: null, prevKpis: null, plans: [],
    sel: null, hover: null, focus: null, filter: { ...store.s.filter, cranes: null } });
  $("inst-select").value = name;
  let inst, plans;
  try {
    [inst, plans] = await Promise.all([api.instance(name), api.plans(name)]);
  } catch (e) {
    $("diagram-empty").textContent = "Could not load the instance: " + e.message;
    $("diagram-empty").hidden = false;
    return;
  }
  if (seq !== loadSeq) return;
  const idx = index(inst, null);
  store.set({ inst, plans, idx });
  renderBadge();
  resetView();
  let src = want.source;
  const runRec = src && src.startsWith("run:") ? store.s.runs.find((r) => "run:" + r.id === src) : null;
  if (src && !src.startsWith("run:") && !plans.some((p) => p.source === src)) src = null;
  if (src && src.startsWith("run:") && !(runRec && runRec.plan)) src = null;
  if (!src && plans.length) src = (plans.find((p) => /track/.test(p.source)) || plans[0]).source;
  renderPlanSelect(src);
  if (src) await loadSource(src, { keep: false, seq, view: want.view, sel: want.sel });
  else store.set({ source: null });
}

async function loadSource(src, { keep = true, seq = loadSeq, view = null, sel = undefined } = {}) {
  const name = store.s.instName;
  let plan;
  if (src.startsWith("run:")) {
    const r = store.s.runs.find((x) => "run:" + x.id === src);
    if (!r || !r.plan) return;
    plan = r.plan;
  } else {
    try { plan = await api.plan(name, src); } catch (e) {
      $("diagram-empty").textContent = "Could not load the plan: " + e.message; $("diagram-empty").hidden = false;
      return;
    }
  }
  if (seq !== loadSeq || name !== store.s.instName) return;
  showPlan(plan, src, keep && !!store.s.plan);
  if (view) setView(view.t0, view.t1);
  if (sel !== undefined) store.set({ sel });
}

function showPlan(plan, source, keep) {
  const inst = store.s.inst;
  if (!inst) return;
  const idx = index(inst, plan);
  const K = kpis(inst, plan, idx);
  // the delta compares with the last plan of a different makespan (live plans often repeat one)
  let prev = store.s.plan && store.s.kpis ? store.s.kpis : null;
  if (prev && Math.abs(prev.makespan - K.makespan) < 1e-9) prev = store.s.prevKpis;
  let sel = store.s.sel;
  if (sel && sel.kind === "pause" && !plan.pauses.some((p) => p.index === sel.id)) sel = null;
  if (sel && sel.kind === "change" && !plan.changes[sel.id]) sel = null;
  store.set({ plan, idx, kpis: K, prevKpis: prev, source, sel });
  if (!keep) resetView();
  renderPlanSelect(source);
}

// a plan from a run: shown if the run's plan is the shown source, or on the run's first plan
function showRunPlan(rec, plan, live) {
  if (rec.name !== store.s.instName || !store.s.inst) return;
  const src = "run:" + rec.id;
  if (store.s.source !== src && rec.autoShown) { renderPlanSelect(store.s.source); return; }
  const before = store.s.plan ? store.s.plan.makespan : null;
  const extentBefore = store.s.idx ? store.s.idx.extent : 0;
  const v = store.s.view;
  const wasFull = v.t0 <= 0 && v.t1 >= extentBefore * 1.02;
  showPlan(plan, src, !!store.s.plan);
  if (wasFull) resetView();           // a full view stays full when the plan grows or shrinks
  rec.autoShown = true;
  const d = before !== null ? plan.makespan - before : null;
  flashBadge(`${live ? "live · " : ""}updated ${new Date().toLocaleTimeString()}${d !== null && Math.abs(d) > 1e-6 ? ` · ${d < 0 ? "−" : "+"}${num(Math.abs(d))}` : ""}`);
}

function selectRun(rec) {
  if (rec.name !== store.s.instName) return loadInstance(rec.name, { source: "run:" + rec.id });
  if (rec.plan) loadSource("run:" + rec.id);
}

// ------------------------------------------------------------------ header

function renderInstSelect() {
  const sel = $("inst-select");
  const fams = new Map();
  for (const i of store.s.instances) {
    if (!fams.has(i.family)) fams.set(i.family, []);
    fams.get(i.family).push(i);
  }
  sel.innerHTML = [...fams].map(([f, xs]) => `<optgroup label="${esc(f)}">` +
    xs.map((i) => `<option value="${esc(i.name)}">${esc(i.name)} (${i.n}·${i.cranes}${i.has_options ? " · opt" : ""})</option>`).join("") + "</optgroup>").join("");
  sel.value = store.s.instName || "";
  sel.onchange = () => loadInstance(sel.value);
}

function renderBadge() {
  const inst = store.s.inst;
  const meta = store.s.instances.find((i) => i.name === store.s.instName);
  if (!inst) { $("inst-badge").textContent = ""; return; }
  let s = `${inst.n} jobs · ${inst.cranes} cranes · rail ${num(inst.length, 0)}`;
  if (meta && meta.has_options) s += " · options: " + Object.keys(inst.options || {}).join(", ");
  $("inst-badge").textContent = s;
  $("inst-badge").title = s;
}

function renderPlanSelect(cur) {
  const sel = $("plan-select");
  const name = store.s.instName;
  const runs = store.s.runs.filter((r) => r.name === name && r.plan);
  let h = "";
  if (!store.s.plans.length && !runs.length) h = `<option value="">no plan yet</option>`;
  if (store.s.plans.length) h += `<optgroup label="stored">` + store.s.plans.map((p) => `<option value="${esc(p.source)}">${esc(p.label)} · ${p.model}</option>`).join("") + "</optgroup>";
  if (runs.length) h += `<optgroup label="this session">` + runs.map((r) => `<option value="run:${r.id}">run #${r.n} · ${r.model}${r.live ? " (live)" : ""}${r.best !== null ? " · " + num(r.best) : ""}</option>`).join("") + "</optgroup>";
  sel.innerHTML = h;
  sel.value = cur || "";
  sel.onchange = () => { if (sel.value) loadSource(sel.value); };
}

function flashBadge(text) {
  const b = $("live-badge");
  b.textContent = text;
  b.hidden = false;
  b.onclick = null;
  clearTimeout(badgeTimer);
  badgeTimer = setTimeout(() => { if (!store.s.frozen) b.hidden = true; }, 3000);
}

function renderFrozen() {
  const b = $("live-badge");
  if (store.s.frozen) {
    b.hidden = false;
    b.textContent = store.s.pending ? `frozen · ${store.s.pending} newer plan${store.s.pending === 1 ? "" : "s"} (click: show)` : "frozen";
    b.onclick = () => showPending();
  } else if (b.onclick) { b.onclick = null; b.hidden = true; }
}

// ------------------------------------------------------------------ inspector

function renderInspector() {
  const el = $("inspector");
  const { sel, idx, plan } = store.s;
  if (!idx || !sel) {
    el.innerHTML = idx && idx.plan ? `<span class="muted">Click a job in the diagram, a lane or the list. ${idx.ext ? "Options applied." : idx.optsAll ? "Options not applied to this plan." : ""}</span>` : "";
    return;
  }
  if (sel.kind === "job") {
    const r = idx.rows[sel.id];
    const p = idx.inst.preds[sel.id];
    let s = `<b>job ${r.a}</b> · ${r.crane !== null ? "c" + r.crane : "unassigned"} · ${num(r.P, 0)}→${num(r.D, 0)} · ready ${fmtT(r.ready)}`;
    if (r.pick !== null) s += ` · start ${fmtT(r.start)} · pick <b>${fmtT(r.pick)}</b> · drop <b>${fmtT(r.end)}</b>`;
    if (r.due !== null) s += ` · due ${fmtT(r.due)} (<span style="color:${r.late ? "var(--critical)" : "inherit"}">${r.slack >= 0 ? "+" : ""}${num(r.slack)}</span>)`;
    if (p.length) s += ` · preds ${p.join(", ")}`;
    if (idx.succ[sel.id].length) s += ` · succ ${idx.succ[sel.id].join(", ")}`;
    if (r.tool !== null && r.tool >= 0) s += ` · tool T${r.tool}`;
    if (r.hold) s += ` · hold ${num(r.hold)} s`;
    el.innerHTML = s;
  } else if (sel.kind === "pause" && plan) {
    const p = plan.pauses.find((x) => x.index === sel.id);
    const d = (idx.optsAll && idx.optsAll.pauses || [])[sel.id] || {};
    el.innerHTML = p ? `<b>pause ${p.index}</b> · c${p.crane} at ${num(d.pos)} · trip from ${fmtT(p.trip_start)} · ${fmtT(p.start)} – ${fmtT(p.end)} · window ${fmtT(d.earliest)} – ${fmtT(d.latest_end)}` : "";
  } else if (sel.kind === "change" && plan) {
    const c = plan.changes[sel.id];
    const name = (k) => (k < 0 ? "—" : (idx.toolNames[k] || "T" + k));
    const what = c.from >= 0 && c.to >= 0 ? `${name(c.from)} → ${name(c.to)}` : c.to < 0 ? `return ${name(c.from)}` : `take ${name(c.to)}`;
    el.innerHTML = `<b>tool change</b> · c${c.crane} at ${num(c.pos)} · ${what} · ${fmtT(c.start)} – ${fmtT(c.end)}${c.activity !== null ? ` · for job ${c.activity}` : ""}`;
  } else if (sel.kind === "zone" && idx.optsAll) {
    const z = idx.optsAll.zones[sel.id];
    el.innerHTML = `<b>zone Z${sel.id + 1}</b> · rail (${num(z.lo)}, ${num(z.hi)}) blocked ${fmtT(z.from)} – ${fmtT(z.to)}${idx.opts ? "" : " · not applied to this plan"}`;
  }
}

// ------------------------------------------------------------------ layers, hash, keys

function setLayer(k, v) {
  store.set({ layers: { ...store.s.layers, [k]: v } });
  try { localStorage.setItem("crane-layers", JSON.stringify(store.s.layers)); } catch { /* private */ }
}

function initLayers() {
  try {
    const saved = JSON.parse(localStorage.getItem("crane-layers") || "null");
    if (saved) store.s.layers = { ...store.s.layers, ...saved };
  } catch { /* defaults */ }
  const menu = $("layers-menu"), btn = $("layers-btn");
  const sync = () => menu.querySelectorAll("input[data-layer]").forEach((i) => { i.checked = !!store.s.layers[i.dataset.layer]; });
  sync();
  store.on(["layers"], sync);
  menu.addEventListener("change", (e) => { const k = e.target.dataset.layer; if (k) setLayer(k, e.target.checked); });
  btn.addEventListener("click", (e) => { e.stopPropagation(); menu.hidden = !menu.hidden; });
  document.addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target) && e.target !== btn) menu.hidden = true; });
}

function readHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  const out = {};
  if (h.get("inst")) out.inst = h.get("inst");
  if (h.get("src")) out.source = h.get("src");
  const t0 = parseFloat(h.get("t0")), t1 = parseFloat(h.get("t1"));
  if (Number.isFinite(t0) && Number.isFinite(t1) && t1 > t0) out.view = { t0, t1 };
  const s = h.get("sel");
  if (s && /^(job|pause|change|zone):\d+$/.test(s)) { const [k, i] = s.split(":"); out.sel = { kind: k, id: +i }; }
  return out;
}

let hashTimer = null;
function writeHash() {
  clearTimeout(hashTimer);
  hashTimer = setTimeout(() => {
    const { instName, source, view, sel } = store.s;
    if (!instName) return;
    const h = new URLSearchParams();
    h.set("inst", instName);
    if (source && !source.startsWith("run:")) h.set("src", source);
    h.set("t0", view.t0.toFixed(1)); h.set("t1", view.t1.toFixed(1));
    if (sel) h.set("sel", `${sel.kind}:${sel.id}`);
    history.replaceState(null, "", "#" + h.toString());
  }, 300);
}

function closeAll() {
  let any = false;
  if (!$("help").hidden) { $("help").hidden = true; any = true; }
  for (const id of ["layers-menu", "cols-menu"]) if (!$(id).hidden) { $(id).hidden = true; any = true; }
  if (closePop()) any = true;
  return any;
}

function onKey(e) {
  const tag = (e.target.tagName || "").toLowerCase();
  const typing = tag === "input" || tag === "select" || tag === "textarea";
  if (e.ctrlKey && e.key === "Enter") { e.preventDefault(); run(); return; }
  if (e.ctrlKey && e.key === ".") { e.preventDefault(); stop(); return; }
  if (e.key === "Escape") {
    if (typing) e.target.blur();
    if (closeAll()) return;
    if (store.s.sel) select(null, "key"); else if (store.s.focus !== null) store.set({ focus: null });
    return;
  }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  const k = e.key;
  const v = store.s.view, w = v.t1 - v.t0;
  switch (k) {
    case "+": case "=": zoomCenter(1 / 1.3); break;
    case "-": case "_": zoomCenter(1.3); break;
    case "ArrowLeft": panBy(-(e.shiftKey ? 1 : 0.2) * w); break;
    case "ArrowRight": panBy((e.shiftKey ? 1 : 0.2) * w); break;
    case "r": case "R": resetView(); break;
    case "f": case "F": fitSelection(); break;
    case "n": case "N": step(1); break;
    case "p": case "P": step(-1); break;
    case "s": case "S": setLayer("S", !store.s.layers.S); break;
    case "j": case "J": setLayer("J", !store.s.layers.J); break;
    case "l": case "L": setLayer("L", !store.s.layers.L); break;
    case "t": case "T": setLayer("hms", !store.s.layers.hms); break;
    case "/": e.preventDefault(); $("job-filter").focus(); break;
    case " ": e.preventDefault(); toggleFreeze(); break;
    case "]": $("main").classList.toggle("collapsed"); break;
    case "?": $("help").hidden = !$("help").hidden; break;
    default:
      if (/^[0-4]$/.test(k)) {
        const c = +k;
        if (store.s.idx && c < store.s.idx.C) store.set({ focus: store.s.focus === c ? null : c });
        break;
      }
      return;
  }
  e.preventDefault();
}

// ------------------------------------------------------------------ start

async function main() {
  initTheme();
  initLayers();
  initDiagram();
  initLanes();
  initMinimap();
  initJobList();
  initKpis();
  initProgress();
  initSolve({ showRunPlan, selectRun });
  store.on(["sel", "idx", "plan", "layers"], renderInspector);
  store.on(["instName", "source", "view", "sel"], writeHash);
  store.on(["frozen", "pending"], renderFrozen);
  store.on(["runs", "run"], () => renderPlanSelect(store.s.source));
  document.addEventListener("keydown", onKey);
  $("help-btn").addEventListener("click", () => { $("help").hidden = !$("help").hidden; });
  $("panel-btn").addEventListener("click", () => $("main").classList.toggle("collapsed"));
  $("help").addEventListener("click", (e) => { if (e.target === $("help")) $("help").hidden = true; });
  // a click on a crane label in the legend area: nothing; crane focus is by keys 0-4
  let instances;
  try { instances = await api.instances(); } catch (e) {
    $("diagram-empty").textContent = "The server did not answer: " + e.message; $("diagram-empty").hidden = false; return;
  }
  store.set({ instances });
  const want = readHash();
  let name = want.inst && instances.some((i) => i.name === want.inst) ? want.inst : null;
  // a run still going on the server (after a reload): follow it
  let live = null;
  try {
    const runs = await api.runs();
    live = runs.find((r) => r.state === "starting" || r.state === "running" || r.state === "stopping") || null;
  } catch { /* no runs */ }
  if (live) name = live.name;
  if (!name) name = instances.some((i) => i.name === "crane_scheduling_best4") ? "crane_scheduling_best4" : instances[0].name;
  store.set({ instName: name });
  renderInstSelect();
  await loadInstance(name, live ? {} : want);
  if (live) attach({ id: live.run_id, name: live.name, model: live.model, params: {}, t0: Date.now(), reattached: true });
  // a hash typed or pasted by hand (writeHash uses replaceState, which fires no hashchange)
  window.addEventListener("hashchange", () => {
    const w = readHash();
    if (!w.inst || !store.s.instances.some((i) => i.name === w.inst)) return;
    if (w.inst !== store.s.instName || (w.source && w.source !== store.s.source)) {
      store.set({ instName: w.inst });
      renderInstSelect();
      loadInstance(w.inst, w);
    }
  });
}

main();
