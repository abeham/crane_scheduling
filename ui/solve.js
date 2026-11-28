// The solve panel: parameters, run / stop, the state chip, live plans, the run history.
import { store } from "./store.js";
import { api, openEvents } from "./api.js";
import { num, esc } from "./scale.js";

let form, runBtn, stopBtn, freezeBtn, chip, info, msg, hist;
let ctx = null;        // {showRunPlan(run, plan, live), instanceOf(name)} from app.js
let stream = null;

export function initSolve(c) {
  ctx = c;
  form = document.getElementById("solve-form");
  runBtn = document.getElementById("run-btn");
  stopBtn = document.getElementById("stop-btn");
  freezeBtn = document.getElementById("freeze-btn");
  chip = document.getElementById("run-chip");
  info = document.getElementById("run-info");
  msg = document.getElementById("run-msg");
  hist = document.getElementById("run-history");
  form.threads.max = navigator.hardwareConcurrency || 64;
  form.model.addEventListener("change", syncForm);
  form.addEventListener("submit", (e) => { e.preventDefault(); run(); });
  document.getElementById("seed-rand").addEventListener("click", () => { form.seed.value = Math.floor(Math.random() * 100000); });
  runBtn.addEventListener("click", run);
  stopBtn.addEventListener("click", stop);
  freezeBtn.addEventListener("click", toggleFreeze);
  hist.addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (!tr) return;
    const r = store.s.runs.find((x) => x.id === tr.dataset.id);
    if (r) ctx.selectRun(r);
  });
  store.on(["run", "runs", "instName", "inst", "frozen", "pending", "source"], render);
  store.on(["inst"], defaults);
  setInterval(tick, 250);
}

function defaults() {
  const inst = store.s.inst;
  if (!inst) return;
  const meta = store.s.instances.find((i) => i.name === inst.name);
  form.model.value = meta && meta.has_options ? "ext" : "base";
  form.options_off.checked = false;
  syncForm();
}

function syncForm() {
  const ext = form.model.value === "ext";
  const meta = store.s.instances.find((i) => i.name === store.s.instName);
  const hasOpt = !!(meta && meta.has_options);
  form.options_off.disabled = !ext || !hasOpt;
  form.options_off.closest("label").classList.toggle("disabled", form.options_off.disabled);
  form.options_off.closest("label").title = hasOpt ? "Run the extended model with --options -" : "This instance has no options file";
  form.decoder.disabled = ext;
  form.decoder.closest("label").classList.toggle("disabled", ext);
  form.decoder.closest("label").title = ext ? "crane_run_ext has no --decoder" : "the base model's decoder (--decoder)";
}

function busy() {
  const r = store.s.run;
  return r && (r.state === "starting" || r.state === "running" || r.state === "stopping");
}

function params() {
  const f = form;
  const p = {
    name: store.s.instName, model: f.model.value, seconds: Math.max(1, +f.seconds.value || 30),
    threads: Math.max(1, Math.round(+f.threads.value || 1)), seed: Math.max(0, Math.round(+f.seed.value || 0)),
    decoder: f.decoder.value, options_off: f.model.value === "ext" && f.options_off.checked,
  };
  const w = Math.round(+f.work.value || 0);
  if (w > 0) p.work = w;
  const share = f.pickup_share.value === "" ? 1 : Math.min(1, Math.max(0, +f.pickup_share.value));
  if (share !== 1) p.pickup_share = share;
  if (p.model === "ext") delete p.decoder;
  return p;
}

export async function run() {
  if (busy() || !store.s.instName) return;
  const p = params();
  msg.textContent = ""; msg.classList.remove("err");
  runBtn.disabled = true;
  try {
    const res = await api.run(p);
    attach({ id: res.run_id, name: p.name, model: p.model, params: p, t0: Date.now() });
  } catch (e) {
    msg.textContent = "Run failed: " + e.message; msg.classList.add("err");
    runBtn.disabled = false;
  }
}

// follow a run's events (a new run, or one found by /api/runs after a reload)
export function attach(r) {
  if (stream) stream.close();
  const runs = store.s.runs;
  const rec = {
    id: r.id, n: runs.length + 1, name: r.name, model: r.model, params: r.params || {},
    t0: r.t0 || Date.now(), state: "starting", message: "", progress: [], plan: null, best: null,
    plans: 0, endT: null, live: true, startedAt: null, reattached: !!r.reattached,
  };
  store.set({ run: rec, runs: [...runs, rec], frozen: false, pending: 0, pendingPlan: null });
  stream = openEvents(rec.id, {
    status(d) {
      rec.state = d.state;
      if (d.message) rec.message = d.message;
      if (d.seconds && !rec.params.seconds) rec.params.seconds = d.seconds;
      if (d.state === "running" && rec.startedAt === null) rec.startedAt = (Date.now() - rec.t0) / 1000;
      if (d.state === "done" || d.state === "error") {
        rec.endT = d.elapsed ?? (Date.now() - rec.t0) / 1000;
        rec.live = false;
        if (store.s.frozen && rec.plan) ctx.showRunPlan(rec, rec.plan, false);
        store.set({ frozen: false, pending: 0 });
      }
      store.touch("run", "runs");
    },
    progress(d) {
      rec.progress.push(d);
      if (rec.reattached) rec.t0 = Math.min(rec.t0, Date.now() - d.t * 1000);   // the replay tells how long it has run
      if (d.viol <= 1e-9 && (rec.best === null || d.best < rec.best)) rec.best = d.best;
      store.touch("progress", "run");
    },
    plan(d) {
      rec.plan = d;
      rec.plans++;
      if (d.feasible && (rec.best === null || d.makespan < rec.best)) rec.best = d.makespan;
      if (store.s.frozen) store.set({ pending: store.s.pending + 1, pendingPlan: { rec, plan: d } });
      else ctx.showRunPlan(rec, d, rec.live);
      store.touch("run", "runs");
    },
    neterror() { rec.message = "connection lost, reconnecting…"; store.touch("run"); },
  });
}

export async function stop() {
  const r = store.s.run;
  if (!r || !busy()) return;
  const kill = r.state === "stopping";       // a second click kills
  try { await api.stop(r.id, kill); } catch (e) { msg.textContent = "Stop failed: " + e.message; msg.classList.add("err"); }
}

export function toggleFreeze() {
  const fz = !store.s.frozen;
  if (!fz && store.s.pendingPlan) {
    const { rec, plan } = store.s.pendingPlan;
    ctx.showRunPlan(rec, plan, rec.live);
  }
  store.set({ frozen: fz, pending: 0, pendingPlan: null });
}

export function showPending() {
  if (store.s.pendingPlan) {
    const { rec, plan } = store.s.pendingPlan;
    ctx.showRunPlan(rec, plan, rec.live);
    store.set({ pending: 0, pendingPlan: null });
  }
}

function tick() {
  const r = store.s.run;
  if (!r || !busy()) return;
  renderInfo(r);
}

function renderInfo(r) {
  const el = ((r.endT ?? (Date.now() - r.t0) / 1000)).toFixed(1);
  const imp = r.progress.length;
  let s;
  if (r.state === "starting") s = `starting ${el} s · no progress yet`;
  else s = `${r.state} ${el} s · ${imp} point${imp === 1 ? "" : "s"}${r.best !== null ? ` · best ${num(r.best)}` : ""}`;
  info.textContent = s;
  if (r.state === "starting" && (Date.now() - r.t0) / 1000 > 10) {
    msg.textContent = "still building the model (zones with push_loaded can hang on the pinned engine: Stop kills it)";
    msg.classList.remove("err");
  } else if (r.state === "error") {
    msg.textContent = r.message; msg.classList.add("err");
  } else {
    msg.textContent = r.message || ""; msg.classList.remove("err");
  }
}

function render() {
  const r = store.s.run;
  const b = busy();
  let st = r ? r.state : "idle";
  if (st === "error" && /^stopped/.test(r.message || "")) st = "stopped";   // killed on request
  chip.dataset.state = st;
  chip.textContent = st;
  runBtn.disabled = b || !store.s.instName;
  stopBtn.disabled = !b;
  stopBtn.textContent = r && r.state === "stopping" ? "✕ Kill" : "■ Stop";
  stopBtn.title = r && r.state === "stopping" ? "Kill the solver now (the plan of the running slice is lost)" : "Stop at the end of the slice (Ctrl+.)";
  for (const el of form.elements) el.disabled = b;       // locked while a run is on
  if (!b) syncForm();
  freezeBtn.setAttribute("aria-pressed", String(store.s.frozen));
  freezeBtn.textContent = store.s.frozen ? "▶ Live" : "❚❚ Freeze";
  if (r) renderInfo(r); else { info.textContent = ""; msg.textContent = ""; }
  const rows = store.s.runs.filter((x) => x.name === store.s.instName);
  if (!rows.length) { hist.innerHTML = ""; return; }
  const cur = store.s.source;
  hist.innerHTML = `<tr><th>run</th><th>model</th><th>seed</th><th>thr</th><th>s</th><th>best</th><th>state</th></tr>` +
    rows.slice(-4).reverse().map((x) => `<tr data-id="${x.id}" class="${cur === "run:" + x.id ? "cur" : ""}" title="${esc(x.message || "")}">` +
      `<td>#${x.n}</td><td>${x.model}${x.params.options_off ? " (off)" : ""}</td><td>${x.params.seed ?? ""}</td><td>${x.params.threads ?? ""}</td>` +
      `<td>${x.params.work ? "work" : x.params.seconds ?? ""}</td><td>${x.best !== null ? num(x.best) : "—"}</td><td>${x.state}</td></tr>`).join("");
}
