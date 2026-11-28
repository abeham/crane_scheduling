# Demo dashboard: design

A local, offline page to load an instance, run and stop the solver, and look at the plan as a
space-time diagram with a job list, per-crane lanes, KPIs and the search's progress. This document
is the design; the server is a Python standard-library HTTP server that serves `ui/` and the
`/api/*` endpoints ([Data contract](#8-data-contract-changes) lists what the design needs beyond
the given contract).

## 0. What the research says

- **Space-time diagrams of rail-bound cranes** draw each crane as a polyline of position over
  time. Non-crossing shows as lines that never cross, and interference shows as lines that run
  closer than the safety distance. The twin ASC literature reasons in this picture: conflicts
  turned into obstacle diagrams in the time-position plane, solved as shortest paths [3];
  handshake bays or areas as a shared band of rail [1][2], with a safe time interval between
  adjacent cranes [2]. I found no standard orientation, so the data's shape decides it (below).
- **Marey charts / stringlines** [4][5][6]. In Marey's original Paris–Lyon chart, time runs
  horizontally and the stations vertically, spaced to scale, so slope is speed. The MBTA
  visualisation [5] places the stations as vertical lines from left to right, so its time axis is
  vertical. Its most useful interaction is a *linked view*: hovering a time shows every train's
  position on a map, and hovering a line highlights its train. The string-chart survey [6] notes that most
  Marey charts stay static and that exploration (zoom, filter, linked selection) is what is
  missing.
- **Solver dashboards** (Timefold platform [7][8]): a score-over-time graph with hover values, a
  range zoom and "Reset zoom"; a sidebar of output metrics, each with its gain from the first
  solution to the last; input metrics (problem size) apart; the best solution updated live; hard
  constraints (feasibility) kept apart from soft ones.
- **Taken over here:** linked hover and selection across every view; a time-range zoom with a
  reset; KPI tiles with a delta; feasibility apart from the objective; a best-over-time step
  curve; a live plan that can be frozen.

## 1. Layout

The target is a laptop at 1440×900 CSS px, with a minimum of 1280×720. One screen with no page
scroll; only the job list scrolls.

```
+--------------------------------------------------------------------------------------------+
| Crane demo | Instance [crane_scheduling_best4 ▾] (50 jobs · 2 cranes)     | Plan [run #3 ▾] |
|            |                                          [Layers ▾] [◐ theme] [? keys]         |
+--------------------------------------------------------------------------------------------+
| Makespan 4660.9 | Gap to LB +49.8 % | Feasible ✓ | Busy 78 % / 71 % | Loaded 41 % | Min slack |
|   ▼ 18.2 vs prev| LB 3111.7 trivial | check ok   | per crane        | of travel   | 212 s (3) |
+---------------------------------------------------------------+----------------------------+
| pos                                                           | SOLVE                      |
| 400 ┤        ╱‾‾‾╲___          ░░zone░░                       | model (base|ext) seconds 60|
|     │   ____╱     ╲   ▓▓       ░░░░░░░░    crane 1 ──         | threads 4 seed 1 decoder ▾ |
| 200 ┤  ╱  ■ service  ╲___╱‾‾╲                                 | [▶ Run]  [■ Stop]  running |
|     │ ╱ ── loaded  ┄┄ empty  ╌╌ push                          |  12.4 s · 37 improvements  |
|   0 ┤╱______╱‾‾‾‾‾‾‾╲______ crane 0 ──                        | best  ┐                    |
|     └──────┬──────┬──────┬──────┬──────┬──────┬────── t [s]   | 5400 ┤╲_                   |
|     SPACE-TIME DIAGRAM (canvas)              makespan ┆  LB ┆  | 4800 ┤  ╲___ ____ ____     |
+---------------------------------------------------------------+ LB ┄┤┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄  |
| c1 |▇▇░░▇▇▇▒▒▇▇▇   ▇▇░▇▇▇▇  |  per-crane lanes (Gantt)         | ▒infeasible▒|feasible→  t  |
| c0 |░▇▇▇▇ ▇▇▇░░▇▇▇▇▇ ▇▇▇░▇▇ |  same time axis                  +----------------------------+
+---------------------------------------------------------------+ JOBS  [filter…] c0 c1  ☐late|
| minimap: whole plan  [=====window=====]                       | #  cr  P→D    rdy pick end |
+---------------------------------------------------------------+ 12 ●0 30→210  0  101  290 |
| job 17 · c1 · pick 812.0 · drop 990.4 · due 1400 (+409.6)     | ...  (virtualised list)    |
+---------------------------------------------------------------+----------------------------+
```

- **Header (40 px):** the instance picker (grouped by family, showing `n`, `cranes` and an
  "options" badge); the plan-source picker (stored plans and this session's runs); layer toggles,
  theme toggle (auto / light / dark), shortcut help.
- **KPI strip (56 px):** 6–8 tiles (section 4), each a value, a unit, one line of context and a
  delta against the previously shown plan. A click on "Busy" or "Loaded" opens the per-crane KPI
  table in a popover.
- **Left column (flex, about 70 %), top to bottom:** the space-time diagram (all remaining
  height, at least 360 px); the crane lanes (C × 16 px plus 4 px gaps); the minimap (36 px); the
  inspector line (24 px, the selection in one line).
- **Right column (400 px, collapsible with `]`):** the solve panel (about 300 px: parameters,
  buttons, state, progress chart), then the job list in the rest of the height. Below 1280 px
  wide it becomes a drawer over the diagram.

## 2. The space-time diagram

### 2.1 Orientation: time horizontal, position vertical

- **Time is the long axis of the data.** Plans run 2 000–12 000 s with hundreds of events; the
  rail has 400–1 200 positions shared by C ≤ 5 lines. The landscape screen's long axis goes to
  time.
- **One shared time axis** for the diagram, the lanes, the minimap and the job list's time
  columns. Zoom and pan act on one axis only, as asked; wheel and horizontal swipe map onto it.
- **It matches Marey's original** and the Gantt convention, so a planner reads it without help.
- **Position 0 at the bottom:** crane 0 is the lowest line, C−1 the highest, so the vertical
  order is the order on the rail; the legend lists C−1 … 0 top-down.
- **The position axis is fixed** at [min MinPos − 2 %, max MaxPos + 2 %] (Alt+wheel zoom is
  nice-to-have).

### 2.2 Encodings

Every crane mark is in its crane colour (2.3). The kinds of segment come from the classified
segments (contract change 1). Fallback when they are missing: derive them from `traj`, `steps`,
`changes`, `pauses` and `holds` client-side, as in `model.js`.

**What is drawn is gated on the plan, not the instance.** Zones, pause windows, stations, tools
and loaded speeds come from `instance.options`, but they apply only when the plan says so
(`plan.model == "ext"` and `plan.options_applied`, contract change 4). A base plan, or an ext
plan run with options off, of an instance with options shows the option overlays only as a faint
"not applied" layer (off by default), and the ext KPIs are hidden.

| Event | Mark | Notes |
|---|---|---|
| Empty move to the own pickup | 1.5 px solid line at 55 % opacity | `[start, pick]`, while moving |
| Blocked before the pick (standing) | 1 px line at 35 % opacity | the crane is assigned but stands |
| Service at P | 6 px tall bar, `[pick, pick+service]` at P, 100 % | a hollow dot at the pick time |
| Loaded move | 3 px solid line, 100 % | a filled dot at the drop (end, D) |
| Hold (loaded, standing, option A) | 3 px line with a 2 px dot pattern | the tooltip shows the excess against `max_excess_loaded` |
| Push (moving outside its own work) | 1.5 px dashed line (6/4) at 70 % | the pushing crane in the tooltip: the neighbour in contact, best-effort for ext |
| Idle (standing, nothing assigned) | 1 px line at 25 % opacity | |
| Tool change (one record per stop) | rectangle `[start, end]` × (pos ± 5 px), crane colour at 30 %, outlined. Label `T0→T1` (per_crane, or a shared stop), `↓T0` (station return, `to = -1`), `↑T1` (take, `from = -1`) | per_crane: a short tick at each change position on the axis |
| Tool station | horizontal hairline across the plot at `pos`, labelled at the right edge: `T1 · 2 copies` | copies over time is nice-to-have |
| Pause | rectangle `[start, end]` × (pos ± 6 px), with a 45° hatch in the crane colour | the trip `[trip_start, start]` is a 1.5 px dash-dot line |
| Pause window | a bracket `[earliest, latest_end]` at pos, 1 px with end ticks, at 40 % | always visible, so a reader sees how far the pause could slide |
| Blocked zone | rectangle `[from, to)` × `(lo, hi)`, neutral grey at 12 % with a 135° hatch, labelled `Z1` | drawn under the trajectories |
| Ready time | ▲ (8 px) at (ready, P), in ink colour | selected or hovered job; layer "All job marks" draws every job's at 40 % |
| Due date | ⊣ bar (10 px) at (due, D), in ink colour; in *critical* with ⚠ if end > due | same rule |
| Slack | a thin line from (end, D) to (due, D), labelled `+409.6 s` | selected job only |
| Precedence | curved arrow from a predecessor's drop (end, D) to this job's pick (pick, P) | selected or hovered job only: predecessors solid, successors dotted; never all at once |
| Activity label | the job number at the loaded segment's midpoint | only where the segment is at least 28 px long |
| Makespan | vertical 1 px ink line, labelled `M 4660.9` at the top | in ext, also `M plain` (dotted) when it differs |
| Lower bound | vertical dashed muted line, labelled `LB` | |
| Check violation | ⚠ in *critical* at (t, x) | needs structured messages (contract change 8); otherwise listed in the inspector |
| Range limits | grey shading outside [MinPos, MaxPos] | selected crane only |

**Safety corridor (layer `S`, off by default):** for the focused crane, a band x(t) ± safety in
its colour at 10 %. Plus contact marks: where a gap x_{c+1} − x_c is within 0.5 % of the safety
distance (the cranes touch: a push or a block), a 2 px tick in *warning* on the lower line. This
shows interference at a glance without a corridor for every crane.

**Layering, bottom to top:** grid; zones and station lines; pause windows; idle, blocked and empty
lines; pushes; loaded lines and holds; service bars, changes and pauses; job marks; selection
halo and arrows; crosshair and tooltip.

### 2.3 Colours

There is one categorical slot per crane, in the fixed order below, validated with the dataviz
validator (adjacent pairs: on the rail only neighbours meet, so the adjacent pair list is the
right test).

| Crane | Light (surface `#fcfcfb`) | Dark (surface `#1a1a19`) |
|---|---|---|
| 0 | `#2a78d6` blue | `#3987e5` |
| 1 | `#eb6834` orange | `#d95926` |
| 2 | `#1baf7a` aqua | `#199e70` |
| 3 | `#eda100` yellow | `#c98500` |
| 4 | `#e87ba4` magenta | `#d55181` |

**Validator results.** Light passes (worst adjacent CVD ΔE 9.1, normal-vision 19.6), but aqua,
yellow and magenta are below 3:1 on the surface, so relief is required. Dark passes with every
slot at 3:1 or more. **Colour is never alone:** every line has a `c0`… label at its right end
(`L` hides these, but the legend and the lane labels always stay), and the kinds of segment differ
by width and dash, not by hue.

**Ink and surfaces.** Grid `#e1e0d9` / `#2c2c2a`; ink `#0b0b0b` / `#f0efec`; muted `#898781`.
The status colours (*critical* `#d03b3b`, *warning* `#fab219`, *good* `#0ca30c`) are reserved for
lateness, violations and contacts, always with an icon. All colours are CSS custom properties on
`:root`, redefined for dark under `@media (prefers-color-scheme: dark)` and under
`:root[data-theme=dark]`. The canvas code reads them with `getComputedStyle` on every theme
change.

### 2.4 Hover, select, highlight

**Hover.** A 1 px crosshair follows the cursor's time, and a **rail readout** at the left edge
shows every crane's position at that time as a small coloured block on the axis (the MBTA linked
map, folded into the axis). The nearest segment within 6 px (section 6) gets a 2 px halo and a
tooltip: crane, kind, activity, `t0–t1`, `x0→x1`, speed; for a loaded segment also ready, pick,
end, due and slack; for a push the pushing crane. Hovering a job-list row or a lane segment gives
the same highlight without the tooltip.

**Select** (click a segment, a row or a lane; Esc clears). The job's segments get +1 px and a
halo; other jobs drop to 25 % (zones, pauses and changes keep theirs); its ready, due and slack
marks and precedence arrows appear; its row is selected and scrolled into view; the inspector
fills. A click on an empty move or a blocked segment selects the job it leads to, a click on a push the
pushing crane's job, and a click on a pause, change or zone that object.

**Crane focus.** A crane label or the keys `0`–`4` dim the other cranes and show that crane's
range shading (and corridor, with `S` on).

**Stable identity.** The selection is stored as `{kind: "job", id}` (or pause / change / zone
plus index), never as a pointer into the plan, so it survives a live plan swap.

## 3. Interactions

### 3.1 Time zoom and pan

- **Wheel or pinch:** zooms time about the cursor, by a factor of 1.15 per notch.
- **Shift+wheel and horizontal trackpad swipe:** pan.
- **Drag in the plot:** pans. The cursor is `grab`; a move under 3 px counts as a click.
- **Shift+drag:** rubber-band zoom to the dragged time range, with a shaded band while dragging.
- **Double-click on empty space, or `R`:** reset to [0, max(makespan, LB) × 1.03].
- **Minimap:** the whole plan at low resolution (crane lines and zones) with the view window as a
  rectangle: drag it to pan, drag its edges to zoom, click outside it to centre there, drag in
  empty space to brush a new window.
- **Limits:** a window of at least 5 s, at most [−2 %, 110 %] of the extent. **Ticks:** nice
  steps (1, 2, 5 × 10^k s), in s, or `h:mm:ss` (toggle `T`).
- **View state** `{t0, t1}` goes into `location.hash` with the instance, the plan source and the
  selection, so a link reproduces the view.

### 3.2 Job list

- **One row per activity**, 22 px high, virtualised: only the visible rows plus 10 are in the DOM.
- **Default columns:** `#` (the activity, 0-based as in the files), `Cr` (a crane chip: colour
  and number), `P→D`, `Ready`, `Pick`, `End` (the planned drop), `Due` (or `—`), and `Slack`
  (due − end: ⚠ in *critical* when negative, a muted bar when tight, below 5 % of M).
  **Optional, from a column menu:** `Delay` (pick − ready), `Start` (the step start), `Tool`,
  `Preds` (the count, listed in the tooltip), `Hold` (ext) and `Allowed` (lo–hi).

- **Sorting:** click a header; shift+click adds a secondary key. Default `Pick` ascending (plan
  order).
- **Filtering:** a text box takes `17`, `12-20`, `c1` (crane), `late`, `tight` (slack below 5 %
  of M, as the KPI) and `pred:9` (successors of 9), combined with AND; crane chips; checkboxes
  "only with due", "only with preds"; a counter `37 / 200`. "Dim others in diagram" (default on)
  draws filtered-out jobs at 25 %.
- **A click on a row selects the job** (2.4) and moves the view only if needed: nothing if
  `[start, end]` is inside the window; else centre on the job at the same width; zoom out to fit
  with 20 % margin if the job is wider than 60 % of the window. **Double-click or Enter** fits the
  job with its predecessors and successors.
- **Both ways:** a selection in the diagram or a lane selects and scrolls to the row; ↑/↓ in the
  list move the selection and the diagram follows.

### 3.3 Per-crane lanes (Gantt): recommended

- **One lane per crane** on the diagram's time axis, ordered like the diagram (crane C−1 on top).
- **Fill per kind of segment**, in the crane colour: service full; loaded at 85 %; hold full
  with dots; empty at 45 %; push a 45° hatch at 45 %; blocked at 20 %; change grey with "T";
  pause hatched grey; idle blank.
- **Why:** the diagram shows *where* the cranes are; the lanes show utilisation and idle gaps
  directly, the classic Gantt reading, and their segments sum to the per-crane KPIs (section 4).
  Hover and click link to the diagram; job numbers appear in segments of 24 px or more.

### 3.4 Keyboard

| Key | Action | Key | Action |
|---|---|---|---|
| `+` / `-` | zoom about the window centre | `←` / `→` | pan 20 % of the window (Shift: 100 %) |
| `R` | reset the view | `F` | fit the selection |
| `Esc` | clear the selection, close a popover | `N` / `P` | next / previous job in list order |
| `0`–`4` | focus a crane (again: unfocus) | `S` | safety-corridor layer |
| `J` | all job marks (ready, due) | `L` | crane line labels |
| `T` | time format s ↔ h:mm:ss | `/` | focus the job filter |
| `Ctrl+Enter` | Run | `Ctrl+.` | Stop |
| `Space` | freeze / unfreeze live plans | `]` / `?` | collapse right column / shortcut help |

Shortcuts are ignored while an input has focus, except `Esc`, `Ctrl+Enter` and `Ctrl+.`.

## 4. KPIs

The server computes these from the plan and the instance (`plan.kpis`). The UI shows the
headline tiles and puts the rest in a popover table. The horizon is M, the makespan in the
model's definition (ext: without the pause trips and pauses that end late).

**Per-crane time categories.** For each crane c, every instant of [0, M] belongs to exactly one
category, so the categories sum to M. (The segments of contract change 1 run to the last
breakpoint; the KPIs clip them at M.) `start` is the decoder's step start (contract change 2).
The first rule that matches wins:

1. `pause`: inside `[start, end]` of one of c's pauses.
2. `pause_trip`: inside `[trip_start, start)` of one of c's pauses.
3. `change`: inside `[start, end]` of one of c's changes.
4. `service`: inside `[pick, pick+service]` of one of c's activities.
5. Inside `(pick+service, end]` of one of c's activities: `loaded`, or `hold` while it stands.
6. Inside `[start, pick)` of one of c's activities: `empty` while it moves (including legs to and
   from a tool change), or `blocked` while it stands (for a neighbour, the ready time or a
   predecessor).
7. Moving otherwise: `pushed`.
8. Standing otherwise: `idle`.

This is the segment classification of contract change 1, so the lanes and the KPIs agree.

| KPI | Definition |
|---|---|
| `makespan` | M as defined in the spec (ext: pause trips and late pauses excluded) |
| `makespan_plain` | the last trajectory breakpoint or drop (ext only; equal in base) |
| `lower_bound`, `lb_kind` | the `best` column of `instances/bounds.csv` (`lb_kind: "best"`: the maximum of the chain, crane-subset and rail bounds) where it exists, else the manifest's trivial bound (`"trivial"`: the work spread over the cranes and the longest ready-plus-work chain, without deadheads or interference). The industrial family is only in the manifest. With options it stays valid as long as `speed.empty` is at most the `.dat` speed (true for the industrial family: both 1.66), since the options only add time; but it is weaker |
| `gap_lb` | M / LB − 1, shown as "+49.8 % above trivial bound" (or "above bound"). Never called an optimality gap |
| `feasible`, `check_ok`, `violations` | from the plan and the independent check: the count of check messages |
| `busy[c]` | (service + loaded + hold + empty + change) / M: the crane works for its own jobs |
| `util[c]` | (service + loaded) / M: productive time |
| `time[c][cat]` | seconds per category above |
| `jobs[c]` | the number of activities per crane |
| `balance` | max_c busy_time / min_c busy_time (1 = even) |
| `dist_empty`, `dist_loaded`, `dist_pushed` | travel in position units, per crane and in total |
| `loaded_share` | dist_loaded / (dist_empty + dist_loaded + dist_pushed) |
| `pushes` | the number of maximal pushed intervals, per crane; plus their total time and distance |
| `delay_total`, `delay_max` | over activities: pick − ready (the delay of the pick against the earliest possible) |
| `blocked_total` | the sum of the `blocked` category: standing while assigned, before the pick |
| `flow_mean` | the mean of end − ready |
| `sum_end` | the sum of the activities' ends (the model's tie-breaker objective) |
| `due_count` | activities with a due date |
| `slack_min`, `slack_mean` | over activities with a due date: due − end, with the activity of the minimum |
| `tight` | the count with slack < 5 % of M |
| `late`, `tardiness_total`, `tardiness_max` | the count, sum and maximum of max(0, end − due). Always 0 in a feasible plan (due dates are hard); shown only when nonzero, for intermediate or infeasible plans |
| `holds` | the count, the total time and the maximum excess against `max_excess_loaded` (ext) |
| `changes` | per crane: tool changes (a type switch, one or two stops) and stops, with the total stop time (ext) |
| `pauses` | for each pause: its start against [earliest, latest_end − duration] (ext) |
| `zone_waits` | the time cranes stand at a zone's boundary while it is blocked (ext, nice-to-have) |

**Solve KPIs** (client-side, from the `progress` events): time to the first feasible plan, time to
the best, the number of improvements, and the improvement from the first feasible plan to the best.

**The tiles in the KPI strip:** makespan (with its delta against the previous plan); gap to the
trivial bound; feasible / check; busy per crane (C mini-bars); loaded share; minimum slack with the
tight count; pushes (count and time); ext only, one tile "3 changes · 2 pauses · 0 s hold".

## 5. The solve panel

### 5.1 Parameters and control

| Field | Default | Notes |
|---|---|---|
| `model` | `ext` if `has_options`, else `base` | |
| `options off` | off | ext only: runs `--options -`, to compare an option's cost |
| `seconds` | 30 | 1–3 600 |
| `threads` | 4 | 1–`navigator.hardwareConcurrency` |
| `seed` | 1 | with a "random" button |
| `decoder` | `auto` | base only (`crane_run --decoder`). Disabled for ext: `crane_run_ext` has no such flag |
| `work` | empty | optional fixed budget per thread (`--work`), for reproducible runs |

- **Run:** POST `/api/run`. The fields lock and the state chip shows **starting** (the process is
  up, no progress yet) with the elapsed time. This state matters: with zones on the pinned engine
  the start-up can take long or never end (README finding 6); after 10 s a hint says "still
  building the model".
- **Stop:** POST `/api/stop`; the chip shows **stopping** until `status done`. It must work in
  start-up too (contract change 10) and never discards the best plan received.
- **States:** idle · starting · running · stopping · done · error (the message in the panel).
  One run at a time per page.
- **Run history:** a 4-row table under the chart (seed, threads, seconds, best, state); a click
  shows that run's final plan.

### 5.2 The quality progress curve (canvas, 360×160)

- **Axes:** x is wall time since the run started, [0, seconds] (extended if exceeded); y is the
  makespan. **Curve:** `best` as a step-after line, 2 px in ink.
- **The infeasible phase** (`viol > 0`) is drawn dashed in *critical*. A **feasibility strip**
  (6 px) under the x axis is hatched while infeasible and empty once feasible, so violation and
  makespan never share a y axis.
- **Marks:** ◆ at the first feasible point (`feasible 2.1 s`); a dot with a direct label at the
  current best; a dashed muted horizontal line `trivial LB 3111.7` (per `lb_kind`).
- **y range:** fitted to the feasible curve, best_min × 0.98 to the first feasible best × 1.05.
  Infeasible values above are clipped to the top with an arrow. The bound is usually far below
  (3111.7 against about 4660 on best4), so when it is out of range its line is pinned to the
  bottom edge with a break mark (`≈`) and the label `LB 3111.7 (−33 %)`; a toggle "include LB"
  extends the range to it.
- **Toggles:** log-x (most gain comes early) and "overlay earlier runs" (grey 1 px curves of
  this session's runs on the same instance, to compare seeds).
- **Hover:** a crosshair with a tooltip: t, best, viol, gap to LB, improvement number.
- **Click** on a point: if a stored `plan` snapshot exists at or before that time, show it
  (nice-to-have).

### 5.3 Live updates

- **On each `plan` event** the diagram, lanes, KPIs and job list swap to the new plan. The view
  window and the selection (by id) stay; the minimap extent grows if needed; KPI deltas compare
  with the plan shown before; a badge `updated 12:03:04 · −18.2` fades after 3 s.
- **Freeze** (`Space`, a pin button) keeps the shown plan while the run continues; the badge reads
  `3 newer plans`, and a click jumps to the newest.
- **Plan source** shows `run #n (live)` while running and `run #n` at `done`, with the final plan.
- **Throttling:** progress is drawn at most every 100 ms; plan swaps redraw at once.
- **Reconnect:** `EventSource` reconnects by itself. The server numbers events (`id:`) and on a
  connection replays from `Last-Event-ID` (or everything on a fresh one), so a reload reattaches
  to a running run without duplicate points (contract change 5). The client also drops progress
  points with an id it has seen, and calls `close()` on `done` or `error`, since `EventSource`
  would otherwise reconnect after the server closes the stream.

## 6. Rendering and file structure

**Canvas 2D for every plot; DOM for controls, tables and tiles.** The diagram holds 5 cranes ×
a few thousand breakpoints (10–20 k segments) plus 200 jobs × several marks, and zoom and pan
redraw all of it at 60 fps. In SVG that many nodes makes zooming janky (layout and style per
node); a canvas redraw of 20 k segments takes about 2–4 ms. The job list (virtualised), KPIs and
forms stay DOM, where text and accessibility matter.

**Canvases** (sized by `ResizeObserver` × `devicePixelRatio`):
- **`base`:** grid, zones, trajectories, bars, job marks; redrawn on a view, plan, theme, layer or
  selection change.
- **`overlay`:** crosshair, hover halo, rubber band; redrawn on every mouse move (cheap).
- **Lanes, minimap, progress chart:** one canvas each; the minimap's trajectories are drawn once
  per plan into an offscreen canvas and blitted under the window rectangle.

**Speed.**
- **Culling:** per crane the segments are sorted by t0; a binary search finds the first visible
  one, and drawing stops past t1.
- **Batching:** one `beginPath` per crane and kind, about 40 strokes per frame, not one per
  segment.
- **Level of detail:** above about 4 segments per pixel, a crane is reduced to one min/max
  position per pixel column, drawn as a vertical stroke.
- **Hit test in data space:** per crane, binary-search the segments around the cursor time ± 6 px
  and take the nearest by pixel distance; marks (▲ ⊣ ◆, rectangles) use an array of screen boxes
  rebuilt on each base draw.
- **Labels** are placed after the lines; an occupied-boxes list skips a label that would overlap.

**State:** one `store` (instance, plan, kpis, view `{t0, t1}`, selection, hover, filter, layers,
run state, progress[]). Modules subscribe to the keys they draw; `set()` batches redraws into one
`requestAnimationFrame`. No framework.

**Files.** ES modules, `<script type="module">`, no build step and no libraries:

```
ui/
  index.html      layout skeleton, the templates of the panels, the CSS link and the module entry
  style.css       tokens (light/dark), layout grid, panels, tables, tiles
  app.js          bootstrap, the store, URL-hash sync, keyboard shortcuts, panel wiring
  api.js          fetch helpers, EventSource wrapper (progress/plan/status → store)
  model.js        derives segments (fallback), indexes (by job, by crane, sorted arrays), job rows
  scale.js        time and position scales, nice ticks, the time formatting
  diagram.js      the space-time diagram (base and overlay canvases, hit test, zoom and pan)
  lanes.js        the per-crane lanes
  minimap.js      the overview and brush
  joblist.js      the virtualised table, sorting, filter parsing
  kpis.js         the KPI strip and popover table
  solve.js        the form, run/stop, state chip, run history
  progress.js     the progress chart
  theme.js        reads the CSS tokens for the canvases, the theme toggle
```

**Server notes.** The server serves `ui/` as static files, with `index.html` at `/`. It must send
`.js` as `text/javascript`: on Windows, `http.server` takes MIME types from the registry, and
browsers refuse module scripts sent as `text/plain`. Set the type explicitly in the handler. It
must also be a `ThreadingHTTPServer`, since an SSE stream holds its connection open.

## 7. Scope

**Must have (first version)**

1. The instance picker, the loading of a stored plan, the shown plan's source.
2. The space-time diagram: empty, loaded, push, blocked and idle lines, service bars, makespan and
   LB lines; zones, pauses with their windows, changes, holds; crane colours in light and dark;
   labels at the line ends.
3. Hover tooltip and crosshair; click to select, dimming, the selected job's ready, due and slack
   marks and precedence arrows.
4. Wheel zoom, drag pan, shift-drag zoom, reset, the minimap brush.
5. The job list: default columns, sorting, text filter and crane chips, two-way linking, the
   move-if-needed jump.
6. The per-crane lanes.
7. The KPI strip (makespan, gap, feasible, busy per crane, loaded share, minimum slack, pushes)
   and the popover table.
8. The solve panel: parameters, run and stop, the states including *starting*, the progress curve
   with feasibility strip, first-feasible marker and LB line.
9. Live plan updates that keep the view and the selection; freeze.
10. The shortcuts `+ - ← → R F Esc N P / Space ?`.

**Should have:** safety corridor and contact ticks; the rail readout at the cursor; run history
and overlay of earlier runs; URL-hash state; structured violations as ⚠ marks; station copies
over time and `zone_waits`; the h:mm:ss toggle and log-x.

**Nice to have:** position zoom (Alt+wheel); click on the progress curve to show that time's plan;
comparing two plans (the second as thin grey lines, per-job deltas in the list); export of the
view as PNG and the job table as CSV; a time slider that animates the cranes along the rail; a
print / forced-colours mode with textures for the kinds.

## 8. Data contract: changes

1. **Classified segments per crane in the plan:**
   `segs: [[[t0, t1, x0, x1, kind, activity|-1, other|-1], ...] per crane]`, with `kind` one of
   `empty blocked service loaded hold pushed change pause pause_trip idle`, and `other` the pushing
   crane for `pushed` or the pause / change index. They partition [0, last breakpoint]. Pushes
   are not in the contract today; the lanes and the per-crane KPIs should come from the same
   data. For base plans the step lines name the cranes moved in each step, so `other` is exact;
   the ext plan file doesn't record who pushed whom, so there `other` is best-effort (the
   neighbour in contact at the push's start) or -1. The client fallback derives the segments
   without `other`.
2. **`steps[].start` for ext plans.** The ext `act` line has only `pick` and `drop`. Please write
   the decoder's step start S into the plan file (an extra field on `act`). A start derived from
   the trajectory would miss legs to a tool change, which then count as pushes. Also add the
   `activity` a change serves to each `changes[]` record.
3. **`holds` for ext:** the plan file has no hold records. The server derives them as standing
   intervals in `(pick+service, drop)`, including the excess.
4. **What the plan was solved with:** add `model` (`base` / `ext`), `options_applied` (false for
   base and for `--options -`) and `makespan_plain`. The overlays and the ext KPIs are gated on
   `options_applied` (2.2). The diagram's extent uses max(makespan_plain, makespan), so late
   pauses stay visible.
5. **`progress` and SSE:** `t` is wall seconds since the run started. Please state whether
   `best` is the makespan of the lexicographically best (viol, makespan), and whether it is
   monotone across threads. Add a first `status {state:"starting"}`, then `"running"` once the
   search has started (after the model is built). Give every event an `id:` and replay from
   `Last-Event-ID` (all events on a fresh connection), with the latest plan. Optionally add
   `evals` (moves).
6. **`GET /api/plans?name=X`** → `[{source, label, makespan, feasible, model, mtime}]`. There is
   no listing today; it covers the stored plans in `results/*/plans` and this server's runs.
7. **`GET /api/instances`:** `lower_bound` is `null` where it is unknown (`extra` instances).
   Add `options_groups` (e.g. `["speed","tools","zones"]`) for the badge.
8. **`check.messages` structured:** `[{rule, text, activity?, crane?, t?, x?}]`, so a violation
   can be marked and jumped to. `text` keeps the checker's line.
9. **`POST /api/run`:** add `work` and `options_off`; `decoder` is base only; echo the
   parameters used. Add `GET /api/runs` (current and past runs with their state), so a reloaded
   page finds a running run.
10. **`POST /api/stop` must work in every state:** it signals the process, and kills it after a
    grace period if no final plan comes (the start-up with zones ignores the time limit).
11. **`plan.kpis`** as in section 4, with `lb_kind`. The client computes nothing that needs
    trajectory geometry, except the fallback in change 1.

## Sources

1. Zey, Briskorn, Boysen, twin-crane scheduling with a dedicated handshake area, *Journal of
   Scheduling* (2022), https://link.springer.com/article/10.1007/s10951-021-00710-w (search summary).
2. Twin cranes working through a handshake bay, with a safe time interval between adjacent
   moves (2022), https://www.doi.org/10.1155/2022/5738254 (search summary).
3. Twin ASC scheduling in one block: conflicts as obstacle diagrams, completion times as shortest
   paths, *Advances in Multimedia* (2022),
   https://doaj.org/article/a0e8cf93ced44911a5312527db4f55cd (search summary; possibly the same
   paper as [2]).
4. E.-J. Marey, *La méthode graphique* (1885): the Paris–Lyon train chart.
5. MBTA Viz, "The Trains Visualization",
   https://github.com/mbtaviz/mbtaviz.github.io/wiki/The-Trains-Visualization (read).
6. TU Graz IVIS survey, "String charts" (2025),
   https://courses.isds.tugraz.at/ivis/surveys/ss2025/ivis-ss2025-g3-survey-string-charts.pdf
   (summary).
7. Timefold, "Interpreting model run results",
   https://docs.timefold.ai/timefold-platform/latest/how-tos/interpreting-model-run-results (read:
   the score graph, range zoom and reset, metrics with gain, hard against soft).
8. Timefold, "Visualize the score and the constraints",
   https://timefold.ai/blog/visualize-the-score-and-the-constraints (search summary). That the
   UI updates the best solution live comes from the search summaries, not from the page in [7].
9. The dataviz skill's reference palette, checked with its `validate_palette.js` (5 slots,
   adjacent pairs, light and dark).

Most crane-scheduling papers could not be read in full: Kress, Dornseifer and Jaehn (*EJOR*
2019), Briskorn's twin-crane work and Zey's dissertation are protected PDFs or blocked to
automated fetching. So the crane literature is cited from search summaries only, and the
orientation is argued from the data and the screen, not from precedent.
