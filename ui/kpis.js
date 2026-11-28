// The KPI strip and the detail popover (docs/ui-design.md section 4).
import { store } from "./store.js";
import { craneColor } from "./theme.js";
import { num, pct, fmtT, esc } from "./scale.js";
import { KINDS } from "./model.js";
import { select } from "./view.js";

let strip, pop;

export function initKpis() {
  strip = document.getElementById("kpis");
  pop = document.getElementById("kpi-pop");
  store.on(["kpis", "theme", "layers"], render);
  strip.addEventListener("click", (e) => {
    const t = e.target.closest(".tile.click");
    if (!t) return;
    e.stopPropagation();
    if (t.dataset.act !== undefined && t.dataset.act !== "") { select({ kind: "job", id: +t.dataset.act }, "key"); return; }
    openPop(t);
  });
  document.addEventListener("click", (e) => { if (!pop.hidden && !pop.contains(e.target)) pop.hidden = true; });
}

export function closePop() { if (pop && !pop.hidden) { pop.hidden = true; return true; } return false; }

function delta(cur, prev, d = 1, lowerBetter = true) {
  if (prev === null || prev === undefined || cur === null || cur === undefined) return "";
  const x = cur - prev;
  if (Math.abs(x) < 10 ** -d / 2) return "";
  const good = lowerBetter ? x < 0 : x > 0;
  return ` <span class="${good ? "down" : "up"}">${x < 0 ? "▼" : "▲"} ${num(Math.abs(x), d)}</span>`;
}

function tile(k, v, c, opts = {}) {
  return `<div class="tile${opts.click ? " click" : ""}" data-pop="${opts.pop || ""}" data-act="${opts.act ?? ""}" title="${esc(opts.title || "")}">` +
    `<div class="k">${k}</div><div class="v">${v}</div><div class="c">${c}</div></div>`;
}

function render() {
  const K = store.s.kpis, P = store.s.prevKpis;
  if (!K) {
    const inst = store.s.inst;
    strip.innerHTML = inst ? tile("Instance", `${inst.n} <small>jobs</small>`, `${inst.cranes} cranes · rail ${num(inst.length, 0)}`) +
      tile("Lower bound", num(inst.lower_bound), inst.lb_kind === "trivial" ? "trivial bound" : "bound") : "";
    return;
  }
  const C = K.busy.length;
  const lbName = K.lb_kind === "trivial" ? "trivial bound" : "bound";
  let h = "";
  h += tile("Makespan", `${num(K.makespan)} <small>s</small>`, P ? `vs prev${delta(K.makespan, P.makespan)}` : (K.makespan_plain && Math.abs(K.makespan_plain - K.makespan) > 1e-6 ? `plain ${num(K.makespan_plain)}` : "&nbsp;"),
    { title: "the latest time any crane stops (ext: without pause trips and late pauses)" });
  h += tile(`Gap to ${lbName}`, K.gap_lb === null ? "—" : "+" + pct(K.gap_lb), K.lower_bound ? `LB ${num(K.lower_bound)} (${K.lb_kind})` : "no bound",
    { title: "M / LB − 1. Not an optimality gap: the bound ignores deadheads and interference" });
  const ok = K.feasible && K.check_ok;
  h += tile("Feasible", `<span class="${ok ? "status-ok" : "status-bad"}">${ok ? "✓ yes" : "✗ no"}</span>`,
    ok ? "check ok" : `${K.violations} check message${K.violations === 1 ? "" : "s"}`, { click: !ok || K.violations > 0, pop: "check" });
  const bars = K.busy.map((b, c) => `<span class="bar" title="c${c}: busy ${pct(b)}, productive ${pct(K.util[c])}"><i style="height:${Math.round(b * 100)}%;background:${craneColor(c)}"></i></span>`).join("");
  h += tile("Busy per crane", `<span class="bars">${bars}</span>`, K.busy.map((b) => pct(b, 0)).join(" / "), { click: true, pop: "time", title: "service + loaded + hold + empty + change, over M" });
  h += tile("Loaded share", K.loaded_share === null ? "—" : pct(K.loaded_share), `of travel · empty ${num(K.dist_empty, 0)}`, { click: true, pop: "time" });
  if (K.due_count) {
    h += tile("Min slack", `${num(K.slack_min)} <small>s</small>`, K.late ? `<span class="up">⚠ ${K.late} late</span>` : `job ${K.slack_min_act} · ${K.tight} tight`,
      { click: true, act: K.slack_min_act, title: "due − end over jobs with a due date; tight: below 5 % of M. Click: select the job" });
  } else h += tile("Min slack", "—", "no due dates");
  h += tile("Pushes", `${K.push_count}`, `${num(K.push_time, 0)} s · ${num(K.push_dist, 0)} moved`, { click: true, pop: "time", title: "maximal intervals in which a crane moved outside its own work" });
  h += tile("Delay", `${num(K.delay_total / Math.max(1, K.jobs.reduce((a, b) => a + b, 0)))} <small>s mean</small>`, `max ${num(K.delay_max)} (job ${K.delay_max_act ?? "—"})`,
    { click: K.delay_max_act !== null, act: K.delay_max_act, title: "pick − ready per job" });
  if (K.ext) {
    h += tile("Options", `${K.change_switches} <small>changes</small>`, `${(K.pauses || []).length} pauses · ${num(K.holds.time, 0)} s hold`, { click: true, pop: "ext" });
  }
  strip.innerHTML = h;
}

function openPop(t) {
  const K = store.s.kpis;
  if (!K) return;
  const what = t.dataset.pop;
  let h = "";
  if (what === "check") {
    h = `<h3>Check messages</h3>` + (K.messages.length ? K.messages.map((m) => `<div class="msg">${esc(m)}</div>`).join("") : "<div>none</div>");
  } else if (what === "ext") {
    h = `<h3>Options</h3><table><tr><th>crane</th><th>changes</th><th>stops</th><th>stop time</th></tr>` +
      K.changes.map((c, i) => `<tr><td>c${i}</td><td>${c.switches}</td><td>${c.stops}</td><td>${num(c.time)}</td></tr>`).join("") + "</table>";
    h += `<h3>Holds</h3><div>${K.holds.count} holds, ${num(K.holds.time)} s in total, max ${num(K.holds.max)} s${K.holds.limit !== null ? ` (limit ${num(K.holds.limit)} s)` : ""}</div>`;
    if (K.pauses.length) {
      h += `<h3>Pauses</h3><table><tr><th>pause</th><th>crane</th><th>start</th><th>window for the start</th></tr>` +
        K.pauses.map((p) => `<tr><td>${p.index}</td><td>c${p.crane}</td><td>${fmtT(p.start)}</td><td>${fmtT(p.earliest)} – ${fmtT(p.latest)}</td></tr>`).join("") + "</table>";
    }
  } else {
    const C = K.time.length;
    const cr = [...Array(C).keys()];
    h = `<h3>Time per crane [s], clipped at M = ${num(K.makespan)}</h3><table><tr><th></th>${cr.map((c) => `<th>c${c}</th>`).join("")}</tr>`;
    for (const k of KINDS) {
      if (!K.time.some((t) => t[k] > 1e-6)) continue;
      h += `<tr><td>${k}</td>${cr.map((c) => `<td>${num(K.time[c][k])}</td>`).join("")}</tr>`;
    }
    h += `<tr><td><b>busy</b></td>${cr.map((c) => `<td>${pct(K.busy[c])}</td>`).join("")}</tr>`;
    h += `<tr><td><b>productive</b> (service + loaded)</td>${cr.map((c) => `<td>${pct(K.util[c])}</td>`).join("")}</tr>`;
    h += `<tr><td>jobs</td>${cr.map((c) => `<td>${K.jobs[c]}</td>`).join("")}</tr>`;
    h += `<tr><td>travel empty</td>${cr.map((c) => `<td>${num(K.dist[c].empty, 0)}</td>`).join("")}</tr>`;
    h += `<tr><td>travel loaded</td>${cr.map((c) => `<td>${num(K.dist[c].loaded, 0)}</td>`).join("")}</tr>`;
    h += `<tr><td>travel pushed</td>${cr.map((c) => `<td>${num(K.dist[c].pushed, 0)}</td>`).join("")}</tr>`;
    h += `<tr><td>pushes</td>${cr.map((c) => `<td>${K.pushes[c].count}</td>`).join("")}</tr></table>`;
    h += `<h3>Plan</h3><table>` +
      [["balance (max / min busy)", K.balance === null ? "—" : num(K.balance, 2)],
        ["blocked (standing while assigned)", num(K.blocked_total) + " s"],
        ["delay total (pick − ready)", num(K.delay_total) + " s"],
        ["mean flow (end − ready)", num(K.flow_mean) + " s"],
        ["sum of ends (tie-breaker)", num(K.sum_end, 0)],
        ["jobs with due date", K.due_count],
        ["mean slack", K.slack_mean === null ? "—" : num(K.slack_mean) + " s"],
        ...(K.late ? [["late", K.late], ["tardiness total / max", `${num(K.tardiness_total)} / ${num(K.tardiness_max)} s`]] : []),
      ].map(([a, b]) => `<tr><td>${a}</td><td>${b}</td></tr>`).join("") + "</table>";
  }
  pop.innerHTML = h;
  pop.hidden = false;
  const r = t.getBoundingClientRect();
  pop.style.left = Math.min(r.left, window.innerWidth - pop.offsetWidth - 8) + "px";
  pop.style.top = r.bottom + 4 + "px";
}
