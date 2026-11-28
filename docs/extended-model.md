# The extended crane model: specification

The base model (`src/model.cpp`, `crane_run`) stays as it is. The extended model adds six industrial
options, each switched on by an **options file** next to the base instance. With no options file,
or one that switches everything off, the extended model must give exactly the plans of the base
model's track decoder for the same seed.

This document is the contract between the instance, the plan and the checker. The decoder may be
more restrictive than these rules (it may leave feasible schedules out), but every plan it writes
must satisfy them.

## Notation and base rules (unchanged)

The base instance (`.dat`, README "Instance format") gives N activities, C cranes, `safety` s,
`speed` v, `service` time, per activity pickup P, dropoff D, ready time, due date (0: none),
allowed cranes and precedences, per crane its initial position and range [MinPos, MaxPos].

A schedule gives every crane a continuous, piecewise-linear trajectory x_c(t) for t >= 0, with
x_c(0) = InitPos_c. At every time:

- cranes keep their order and the safety distance: x_{c+1}(t) - x_c(t) >= s;
- every crane is inside its range;
- no crane moves faster than its speed limit at that time (below).

Every activity a is done once, by one allowed crane k, in this order: k stands at P from `pick`
to `pick + r * service` (picking up), carries the load from P to D, and stands at D for the last
`(1 - r) * service` before `drop` (setting down). r is the **pickup share** of the service
(`pickup_share`, below; default 1: the whole service at the pickup, the crane leaves D at once).
The crane is **loaded** from `pick + r * service` to `drop - (1 - r) * service`, and `drop - pick`
is the service plus the loaded leg's time, whatever r. Then: `pick >= ReadyTime`,
`pick >= drop` of every predecessor, `drop <= DueDate` (if > 0). A crane does one thing at a time:
its activities' [pick, drop] intervals, its tool changes and its pauses don't overlap.

The **makespan** is the latest time any crane stops moving, except that a crane's own trip to a
pause and the pause itself don't count (option E). Precisely: the latest of all `drop` times, all
tool-change ends, and, for every crane c, every breakpoint time of c's trajectory that is not in
(trip_start, end] of one of c's pauses (`pause` records below). Pushes of other cranes count, also
when a pause trip causes them. The checker reports both this makespan and the plain one (the last
breakpoint of any trajectory, and the last drop).

## The options file

JSON, every key optional; an absent key means the base behaviour.

```json
{
  "pickup_share": 0.5,
  "speed":        {"empty": 1.66, "loaded": 1.2, "loaded_by_activity": [1.2, 1.0, ...]},
  "push_loaded":  false,
  "max_excess_loaded": 60,
  "tools": {
    "types": ["magnetic", "plain"],
    "required": [0, -1, 1, ...],
    "initial": [0, 1],
    "change_time": 30,
    "mode": "per_crane",
    "per_crane": [[x00, x01], [x10, x11]],
    "stations": [{"type": 0, "pos": 12.0, "copies": 1}, {"type": 1, "pos": 12.0, "copies": 2}]
  },
  "pauses": [{"crane": 0, "pos": 5.0, "duration": 1800, "earliest": 7200, "latest_end": 14400}],
  "zones":  [{"lo": 100.0, "hi": 160.0, "from": 3600, "to": 5400}]
}
```

### Pickup share of the service

- `pickup_share` r (default 1, at least 0 and at most 1): the share of `service` the crane spends
  at the pickup; the rest it spends at the dropoff, at the end of the activity (above). With 0.5
  the crane picks up for half the service and sets down for the other half.
- Pauses (option E) have no service: a pause is its duration at its position, whatever r.

### C. Speeds

- `speed.empty` (default: the `.dat` speed v) is the speed limit of a crane that is not loaded.
- `speed.loaded` (default: `speed.empty`) is the limit while loaded; `loaded_by_activity[a]`, if
  given, overrides it for activity a (e.g. by weight).
- Every loaded speed must be at most the empty speed (validated; an instance that breaks this is
  rejected). The decoder relies on it: a pushed crane, which is never slower than a loaded one,
  can always stay ahead of the crane that pushes it.

### A. Pushing a loaded crane

- `push_loaded: false` (default): a loaded crane moves straight from P to D at its full loaded
  speed: `drop = pick + service + |D - P| / v_loaded(a)`, with no stop or detour between the
  pickup service and the dropoff service.
- `push_loaded: true`: the loaded leg (from `pick + r * service` to `drop - (1 - r) * service`)
  may be any path from P to D within the loaded speed limit:
  the crane may stop, give way or move back while loaded. It may then be displaced by a neighbour
  (pushed) while it carries the load.

### B. Maximum excess time under load

- `max_excess_loaded` (seconds; default: none) bounds, for every activity,
  `excess = (drop - (pick + service)) - |D - P| / v_loaded(a) <= max_excess_loaded`.
- Waiting while loaded counts. With `push_loaded: false` the excess is 0 by construction.

### D. Tools

- `types`: the tool types. `required[a]`: the type activity a needs, or -1 (any tool, or none).
- Every crane carries exactly one tool at a time; `initial[c]` is the type it starts with (-1:
  none).
- During an activity's service and loaded leg, the crane must carry `required[a]` (if >= 0).
- A **tool change** takes `change_time` (default 0): the crane stands still at the change position
  for that long. It is not loaded during a change.
- `mode: "per_crane"`: crane c changes to type j at `per_crane[c][j]`. Copies are unlimited; the
  old tool is left there. Several cranes never share a change position (they can't pass anyway).
- `mode: "stations"`: tool type j lives at its station `stations[j]` (one entry per type, at
  position `pos`, with `copies` copies at the start). A change from type i to type j: the crane
  returns tool i at station i (a stop of `change_time` there), then takes a copy of j at
  station j (a stop of `change_time`). If both stations are at the same position, it is one stop
  of `change_time`. A crane with no tool only takes. A take needs a copy at the station at the
  start of the stop; a return adds the copy at the end of its stop. At most one crane is at a
  station's position stopping for a change at any time.

### E. Pauses

- Each pause belongs to one crane: the crane stands still at `pos` for `duration` without
  interruption, starting no earlier than `earliest` and ending no later than `latest_end`.
- While paused, the crane can't move. A neighbour can't push it: it must wait or stay clear.
- The crane does nothing else during its pause (no activity, no change, not loaded).
- A paused crane may be inside a blocked zone (option F).
- Pauses that end after a crane's last activity don't lengthen the makespan (above).

### F. Blocked zones

- A zone is an open interval (lo, hi) of the rail that is blocked for times in [from, to).
- During that time, no crane that is not paused may be strictly inside (lo, hi). A crane may
  stand at lo or hi. Since cranes are continuous, a crane can't cross a zone while it is blocked.
- Safety and ranges hold as everywhere.

## The plan file (`crane_run_ext --out`)

Text, one record per line, `#` starts a comment:

```
makespan <value>
traj <crane> <t0> <x0> <t1> <x1> ...        one line per crane, breakpoints in time order, t0 = 0
act <activity> <crane> <pick> <drop>
change <crane> <start> <end> <pos> <from_type> <to_type>     one line per stop (stations: a
                                                             return and a take are two lines
                                                             unless they share a stop)
pause <index> <crane> <trip_start> <start> <end>
```

Changes and pauses last exactly `change_time` and `duration`; standing longer is waiting outside
the record. Tools default to `required` all -1 and `initial` all -1; unknown keys in the options
file are an error (a typo must not switch an option off silently).

Between consecutive breakpoints a crane moves in a straight line (constant speed, possibly 0).
`change` lines in stations mode: a return has `to_type = -1` at station `from_type`'s position, a
take has `from_type = -1`; a shared stop has both. In per_crane mode one line per change.

## The checker (`bench/check_ext.py`)

`python bench/check_ext.py <instance.dat> <options.json | -> <plan>` checks a plan against this
specification only, without the decoder's rules. With a tolerance of 1e-6 relative (1e-6 in time,
1e-6 in position, scaled by magnitude), it checks:

1. every trajectory starts at InitPos at 0, its times are non-decreasing, every segment's speed
   is within the limit for the crane's state during that segment (loaded with activity a:
   `v_loaded(a)`, else `speed.empty`), every crane stays in its range;
2. safety between neighbours at every breakpoint of either trajectory (exact for piecewise-linear
   motion);
3. every activity once, on an allowed crane; the crane stands at P through the pickup service
   and at D through the dropoff service (`pickup_share`); the loaded leg runs from P to D between them; without `push_loaded` the loaded leg is straight at full speed;
   with `max_excess_loaded` the excess is within it; ready times, precedences, due dates;
4. a crane's activities, changes and pauses don't overlap in time; during a change or a pause the
   crane stands still at its position;
5. tools: replaying each crane's changes in time order from `initial`, the tool it carries during
   each activity is the required one; per_crane changes are at `per_crane[c][to]`; stations: each
   stop at the right station position, copies never below 0 at a take, at most one crane stopping
   at a station position at a time;
6. pauses: every pause exactly once, on its crane, inside its window, for its duration, at its
   position, standing still; `trip_start <= start`, the crane does nothing else (no activity,
   change or other pause) in [trip_start, end], and on [trip_start, start] its distance to the
   pause position never grows (it goes there, possibly stopping, but doesn't turn back);
7. zones: for every zone and every crane not paused at that time, the crane is not strictly inside
   (lo, hi) at any time in [from, to). (Checked exactly: at the breakpoints in the window, at the
   window's ends, and for segments crossing the zone within the window.)
8. the makespan: the reported value equals the makespan as defined above.

It prints each violation and a last line `CHECK ok|FAILED makespan <m> plain <m_plain>`; exit code
0 when it passes, 2 when it fails, 1 on bad input.
