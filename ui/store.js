// The one store: state, subscriptions by key, redraws batched into one animation frame.

const state = {
  instances: [],          // /api/instances
  instName: null,
  inst: null,             // /api/instance
  plans: [],              // stored plans of the instance
  source: null,           // "results/...plan" | "run:<id>"
  plan: null,             // the shown plan
  idx: null,              // model.index(inst, plan)
  kpis: null,
  prevKpis: null,         // the plan shown before (deltas)
  view: { t0: 0, t1: 1000 },
  sel: null,              // {kind: "job"|"pause"|"change"|"zone", id}
  hover: null,            // {kind, id, crane?}
  focus: null,            // focused crane or null
  filter: { text: "", cranes: null, due: false, preds: false, dim: true },
  visible: null,          // Set of activities passing the filter (null: all)
  order: [],              // the job list's order of activities
  layers: { S: false, J: false, L: true, labels: true, ghost: false, hms: false },
  theme: 0,               // bumped when the theme changes
  run: null,              // the current run {id, n, name, model, params, state, message, t0, ...}
  runs: [],               // this session's runs (history)
  progress: [],           // progress points of the current run
  frozen: false,
  pending: 0,             // plans received while frozen
  pendingPlan: null,
  badge: "",
};

const subs = [];
let dirty = new Set();
let scheduled = false;

function flush() {
  scheduled = false;
  const keys = dirty;
  dirty = new Set();
  for (const s of subs) {
    if (s.keys === null || s.keys.some((k) => keys.has(k))) {
      try { s.fn(state, keys); } catch (e) { console.error(e); }
    }
  }
}

export const store = {
  get s() { return state; },
  set(patch) {
    for (const k of Object.keys(patch)) {
      state[k] = patch[k];
      dirty.add(k);
    }
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(flush);
    }
  },
  touch(...keys) {
    for (const k of keys) dirty.add(k);
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(flush);
    }
  },
  // fn(state, changedKeys) whenever any of keys changed (null: every change)
  on(keys, fn) { subs.push({ keys, fn }); },
};
