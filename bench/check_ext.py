"""Check a plan of the extended crane model against docs/extended-model.md, independently of
the decoder that made it.

    python bench/check_ext.py <instance.dat> <options.json | -> <plan>

prints every violation, then `CHECK ok|FAILED makespan <m> plain <m_plain>`; exit code 0 when the
plan passes, 2 when it fails, 1 on bad input (unreadable instance, options or plan, or options that
break the spec's validation rules).

A plan gives every crane a piecewise-linear trajectory (straight between breakpoints, constant
after the last one), its activities, tool changes and pauses (spec "The plan file"). Checked,
with a tolerance of 1e-6 scaled by magnitude (`tt` in time, `tx` in position):

  1. trajectories start at InitPos at 0, times never decrease, no jumps, every crane stays in its
     range (exact at the breakpoints), and every segment's speed is within the strictest limit of
     the states it overlaps (loaded with a from pick + r service to drop - (1 - r) service, r
     the pickup share: v_loaded(a), else speed.empty). A segment may straddle those times; it is
     not split, as its slope
     is constant and the strictest limit applies to all of it;
  2. safety between neighbours at the union of both trajectories' breakpoints (exact: the gap is
     linear between them);
  3. every activity once on an allowed crane; it stands at P through its pickup service and at
     D through its dropoff service (pickup_share r: r service at P, the rest at D up to drop);
     without push_loaded the loaded leg is the straight line at full loaded speed; the
     excess under load within max_excess_loaded; ready times, precedences, due dates;
  4. a crane's activities ([pick, drop]), changes and pauses don't overlap; it stands still at
     the change or pause position throughout;
  5. tools: replay of each crane's changes from `initial`; the required tool during each
     activity; per_crane positions; stations positions, copies never below 0 at a take, one crane
     at a time stopping at a station position;
  6. pauses: each once, on its crane, inside its window, for its duration; trip_start <= start
     and the crane does nothing else (activity, change, other pause) in [trip_start, end];
  7. zones: no crane that is not paused is strictly inside (lo, hi) at a time in [from, to); each
     linear piece is clipped to the window minus the crane's pauses, so a segment crossing the
     zone inside the window is caught even with no breakpoint in it;
  8. the reported makespan equals the makespan of the spec: the latest drop, change end and
     breakpoint of each crane's trajectory outside (trip_start, end] of its own pauses. The plain
     makespan counts every breakpoint.

A position required at a time t (service, drop, standing still) is allowed tx(x) + v tt(t) off:
the 1e-6 in position plus what 1e-6 in time moves a crane at the empty speed v.
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

from cranedat import Inst, read_dat

REL = 1e-6


def tt(t: float) -> float:
    """Time tolerance at time t."""
    return REL * max(1.0, abs(t))


def tx(x: float) -> float:
    """Position tolerance at position (or distance) x."""
    return REL * max(1.0, abs(x))


# ---------------------------------------------------------------------------------------------
# Input


def read_instance(path: Path | str) -> Inst:
    """read_dat plus the raw Allowed block as `inst.allowed` (a set of cranes per activity):
    Inst.lo/hi is only the hull of the allowed cranes, so a hole (cranes 0 and 2, not 1) would
    be lost."""
    inst = read_dat(path)
    v = Path(path).read_text().split()
    n, c = inst.n, inst.cranes
    if len(v) == 6 + 4 * n + 3 * c + n * n + n * c:
        i = 6 + 4 * n + 3 * c
        inst.allowed = [{k for k in range(c) if float(v[i + a * c + k]) != 0} for a in range(n)]
    else:
        inst.allowed = [set(range(c)) for _ in range(n)]
    return inst


@dataclass
class Plan:
    makespan: float | None = None
    traj: list[tuple[int, list[tuple[float, float]]]] = field(default_factory=list)
    acts: list[tuple[int, int, float, float]] = field(default_factory=list)          # a, crane, pick, drop
    changes: list[tuple[int, float, float, float, int, int]] = field(default_factory=list)  # crane, start, end, pos, from, to
    pauses: list[tuple[int, int, float, float, float]] = field(default_factory=list) # index, crane, trip_start, start, end


def read_plan(path: Path | str) -> Plan:
    """Parse a plan file (spec "The plan file"). Raises ValueError on a malformed line."""
    plan = Plan()
    for no, raw in enumerate(Path(path).read_text().splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        t = line.split()
        try:
            if t[0] == "makespan" and len(t) == 2:
                if plan.makespan is not None:
                    raise ValueError("second makespan line")
                plan.makespan = float(t[1])
            elif t[0] == "traj" and len(t) >= 4 and len(t) % 2 == 0:
                xs = [float(x) for x in t[2:]]
                plan.traj.append((int(t[1]), list(zip(xs[0::2], xs[1::2]))))
            elif t[0] == "act" and len(t) == 5:
                plan.acts.append((int(t[1]), int(t[2]), float(t[3]), float(t[4])))
            elif t[0] == "change" and len(t) == 7:
                plan.changes.append((int(t[1]), float(t[2]), float(t[3]), float(t[4]), int(t[5]), int(t[6])))
            elif t[0] == "pause" and len(t) == 6:
                plan.pauses.append((int(t[1]), int(t[2]), float(t[3]), float(t[4]), float(t[5])))
            else:
                raise ValueError("unknown record or wrong number of fields")
        except ValueError as e:
            raise ValueError(f"{path}:{no}: {e}: {raw.strip()}") from None
        if any(not math.isfinite(x) for x in (float(y) for y in t[1:])):
            raise ValueError(f"{path}:{no}: not a finite number: {raw.strip()}")
    return plan


# ---------------------------------------------------------------------------------------------
# Options: defaults and validation (spec "The options file"). Bad options raise ValueError.


@dataclass
class Opts:
    v_empty: float
    v_loaded: list[float]                 # per activity
    push_loaded: bool = False
    max_excess: float | None = None
    tools: bool = False
    ntypes: int = 0
    required: list[int] = field(default_factory=list)
    initial: list[int] = field(default_factory=list)
    change_time: float = 0.0
    mode: str | None = None               # "per_crane", "stations" or None (no change possible)
    per_crane: list[list[float]] = field(default_factory=list)
    st_pos: list[float] = field(default_factory=list)     # by type
    st_copies: list[int] = field(default_factory=list)
    pauses: list[dict] = field(default_factory=list)      # crane, pos, duration, earliest, latest_end
    zones: list[dict] = field(default_factory=list)       # lo, hi, from, to
    pickup_share: float = 1.0                             # share of the service at the pickup


def _num(x, what: str, lo: float | None = None, strict: bool = False) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ValueError(f"{what}: not a finite number: {x!r}")
    if lo is not None and (x <= lo if strict else x < lo):
        raise ValueError(f"{what}: must be {'>' if strict else '>='} {lo}: {x}")
    return float(x)


def _int(x, what: str, lo: int, hi: int) -> int:
    if isinstance(x, bool) or not isinstance(x, int) or not lo <= x <= hi:
        raise ValueError(f"{what}: not an integer in [{lo}, {hi}]: {x!r}")
    return x


def _list(x, what: str, n: int | None = None) -> list:
    if not isinstance(x, list) or (n is not None and len(x) != n):
        raise ValueError(f"{what}: expected a list" + (f" of {n} entries" if n is not None else ""))
    return x


def _dict(x, what: str, keys: set[str]) -> dict:
    if not isinstance(x, dict):
        raise ValueError(f"{what}: expected an object")
    bad = set(x) - keys
    if bad:
        raise ValueError(f"{what}: unknown keys {sorted(bad)}")
    return x


def parse_options(inst: Inst, raw: dict) -> Opts:
    n, C = inst.n, inst.cranes
    raw = _dict(raw, "options", {"pickup_share", "speed", "push_loaded", "max_excess_loaded", "tools", "pauses", "zones"})

    # C. Speeds
    sp = _dict(raw.get("speed", {}), "speed", {"empty", "loaded", "loaded_by_activity"})
    ve = _num(sp.get("empty", inst.speed), "speed.empty", 0, strict=True)
    vl = _num(sp.get("loaded", ve), "speed.loaded", 0, strict=True)
    vls = [vl] * n
    if "loaded_by_activity" in sp:
        vls = [_num(x, f"speed.loaded_by_activity[{a}]", 0, strict=True)
               for a, x in enumerate(_list(sp["loaded_by_activity"], "speed.loaded_by_activity", n))]
    if vl > ve or any(x > ve for x in vls):
        raise ValueError("a loaded speed is above the empty speed")
    o = Opts(ve, vls)
    o.pickup_share = _num(raw.get("pickup_share", 1.0), "pickup_share", 0)
    if o.pickup_share > 1:
        raise ValueError("pickup_share: at most 1")

    # A, B
    pl = raw.get("push_loaded", False)
    if not isinstance(pl, bool):
        raise ValueError("push_loaded: expected true or false")
    o.push_loaded = pl
    if raw.get("max_excess_loaded") is not None:
        o.max_excess = _num(raw["max_excess_loaded"], "max_excess_loaded", 0)

    # D. Tools
    if "tools" in raw:
        tl = _dict(raw["tools"], "tools", {"types", "required", "initial", "change_time", "mode", "per_crane", "stations"})
        T = len(_list(tl.get("types"), "tools.types"))
        if T == 0:
            raise ValueError("tools.types: no tool types")
        o.tools, o.ntypes = True, T
        o.required = [_int(x, f"tools.required[{a}]", -1, T - 1)
                      for a, x in enumerate(_list(tl.get("required", [-1] * n), "tools.required", n))]
        o.initial = [_int(x, f"tools.initial[{c}]", -1, T - 1)
                     for c, x in enumerate(_list(tl.get("initial", [-1] * C), "tools.initial", C))]
        o.change_time = _num(tl.get("change_time", 0), "tools.change_time", 0)
        mode = tl.get("mode")
        if mode is None:   # absent: inferred from which table is given; none: no change possible
            given = [m for m in ("per_crane", "stations") if m in tl]
            if len(given) > 1:
                raise ValueError("tools: both per_crane and stations given but no mode")
            mode = given[0] if given else None
        if mode not in (None, "per_crane", "stations"):
            raise ValueError(f"tools.mode: unknown mode {mode!r}")
        o.mode = mode
        if mode == "per_crane":
            rows = _list(tl.get("per_crane"), "tools.per_crane", C)
            o.per_crane = [[_num(x, f"tools.per_crane[{c}][{j}]") for j, x in enumerate(_list(r, f"tools.per_crane[{c}]", T))]
                           for c, r in enumerate(rows)]
        if mode == "stations":
            sts = _list(tl.get("stations"), "tools.stations", T)
            o.st_pos, o.st_copies = [math.nan] * T, [0] * T
            seen = set()
            for i, st in enumerate(sts):
                st = _dict(st, f"tools.stations[{i}]", {"type", "pos", "copies"})
                j = _int(st.get("type"), f"tools.stations[{i}].type", 0, T - 1)
                if j in seen:
                    raise ValueError(f"tools.stations: type {j} has two stations")
                seen.add(j)
                o.st_pos[j] = _num(st.get("pos"), f"tools.stations[{i}].pos")
                o.st_copies[j] = _int(st.get("copies"), f"tools.stations[{i}].copies", 0, 10 ** 9)

    # E. Pauses
    for i, p in enumerate(_list(raw.get("pauses", []), "pauses")):
        p = _dict(p, f"pauses[{i}]", {"crane", "pos", "duration", "earliest", "latest_end"})
        q = {"crane": _int(p.get("crane"), f"pauses[{i}].crane", 0, C - 1),
             "pos": _num(p.get("pos"), f"pauses[{i}].pos"),
             "duration": _num(p.get("duration"), f"pauses[{i}].duration", 0),
             "earliest": _num(p.get("earliest", 0), f"pauses[{i}].earliest", 0),
             "latest_end": math.inf if p.get("latest_end") is None else _num(p["latest_end"], f"pauses[{i}].latest_end")}
        if q["earliest"] + q["duration"] > q["latest_end"]:
            raise ValueError(f"pauses[{i}]: the window is shorter than the duration")
        o.pauses.append(q)

    # F. Zones
    for i, z in enumerate(_list(raw.get("zones", []), "zones")):
        z = _dict(z, f"zones[{i}]", {"lo", "hi", "from", "to"})
        q = {k: _num(z.get(k), f"zones[{i}].{k}") for k in ("lo", "hi", "from", "to")}
        if q["lo"] > q["hi"] or q["from"] > q["to"]:
            raise ValueError(f"zones[{i}]: lo > hi or from > to")
        o.zones.append(q)
    return o


# ---------------------------------------------------------------------------------------------
# The checks


def at(tr: list[tuple[float, float]], t: float) -> float:
    """Position on a piecewise-linear trajectory, constant before its first and after its last
    breakpoint."""
    if t <= tr[0][0]:
        return tr[0][1]
    if t > tr[-1][0]:
        return tr[-1][1]
    # the first breakpoint at or after t (binary search; times are non-decreasing, or reported)
    lo, hi = 1, len(tr) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if tr[mid][0] < t:
            lo = mid + 1
        else:
            hi = mid
    (t0, x0), (t1, x1) = tr[lo - 1], tr[lo]
    return x1 if t1 <= t0 else x0 + (x1 - x0) * (t - t0) / (t1 - t0)


def check(inst: Inst, opts: dict, plan: Plan) -> tuple[list[str], float, float]:
    """(violations, makespan, plain makespan) of `plan`. `opts` is the options JSON as a dict
    ({} for none); bad options raise ValueError. Every violation starts with a `[tag]`."""
    o = parse_options(inst, opts)
    err: list[str] = []
    N, C, s, v = inst.n, inst.cranes, inst.safety, o.v_empty
    allowed = getattr(inst, "allowed", None) or [set(range(inst.lo[a], inst.hi[a] + 1)) for a in range(N)]

    # ---- 1. trajectories
    tr: list[list[tuple[float, float]]] = [[] for _ in range(C)]
    for c, pts in plan.traj:
        if not 0 <= c < C:
            err.append(f"[traj] trajectory of unknown crane {c}")
        elif tr[c]:
            err.append(f"[traj] crane {c} has two trajectories")
        else:
            tr[c] = pts
    for c in range(C):
        if not tr[c]:
            err.append(f"[traj] crane {c} has no trajectory")
            tr[c] = [(0.0, inst.init[c])]
        t0, x0 = tr[c][0]
        if abs(t0) > tt(0) or abs(x0 - inst.init[c]) > tx(inst.init[c]):
            err.append(f"[traj] crane {c} starts at {x0} at {t0}, not at {inst.init[c]} at 0")
        for t, x in tr[c]:
            if x < inst.minpos[c] - tx(x) or x > inst.maxpos[c] + tx(x):
                err.append(f"[range] crane {c} at {x} outside [{inst.minpos[c]}, {inst.maxpos[c]}] at {t}")

    def near(c: int, t: float, want: float) -> bool:
        return abs(at(tr[c], t) - want) <= tx(want) + v * tt(t)

    def inside(tr_c, a: float, b: float) -> list[float]:
        """Breakpoint times strictly inside (a, b)."""
        return [t for t, _ in tr_c if a < t < b]

    def still(c: int, a: float, b: float, pos: float) -> bool:
        return all(near(c, t, pos) for t in [a, b] + inside(tr[c], a, b))

    # Valid activity records, by activity (the first one if repeated).
    act: dict[int, tuple[int, float, float]] = {}
    for a, k, p, d in plan.acts:
        if not 0 <= a < N:
            err.append(f"[act] unknown activity {a}")
        elif a in act:
            err.append(f"[act] activity {a} done twice")
        elif not 0 <= k < C:
            err.append(f"[act] activity {a} on unknown crane {k}")
        else:
            act[a] = (k, p, d)
    for a in range(N):
        if a not in act:
            err.append(f"[act] activity {a} not done")

    # Speeds: the strictest limit of every state the segment overlaps for a positive time.
    r = o.pickup_share
    loaded = [[(p + r * inst.service, d - (1 - r) * inst.service, o.v_loaded[a]) for a, (k, p, d) in act.items() if k == c]
              for c in range(C)]
    for c in range(C):
        for (t0, x0), (t1, x1) in zip(tr[c], tr[c][1:]):
            if t1 < t0 - tt(t0):
                err.append(f"[traj] crane {c}: time goes back from {t0} to {t1}")
                continue
            dx = abs(x1 - x0)
            if t1 <= t0:
                if dx > tx(x1):
                    err.append(f"[speed] crane {c} jumps from {x0} to {x1} at {t0}")
                continue
            lim = v
            for l0, l1, vl in loaded[c]:
                if min(t1, l1) - max(t0, l0) > tt(t1):
                    lim = min(lim, vl)
            if dx > lim * (t1 - t0) + tx(x1) + lim * tt(t1):
                err.append(f"[speed] crane {c} moves {dx:.10g} in {t1 - t0:.10g} s from {t0:.10g} "
                           f"({dx / (t1 - t0):.10g} > {lim:.10g}{' loaded' if lim < v else ''})")

    # ---- 2. safety, at the union of both neighbours' breakpoints
    for c in range(C - 1):
        for t in sorted({t for t, _ in tr[c]} | {t for t, _ in tr[c + 1]}):
            x0, x1 = at(tr[c], t), at(tr[c + 1], t)
            if x1 - x0 < s - tx(max(abs(x0), abs(x1))):
                err.append(f"[safety] cranes {c}, {c + 1} only {x1 - x0:.10g} apart at {t:.10g}")
                break

    # ---- 3. activities
    for a, (k, p, d) in sorted(act.items()):
        P, D, vl = inst.pickup[a], inst.dropoff[a], o.v_loaded[a]
        e0 = p + r * inst.service              # the pickup service ends, the load leaves P
        e1 = d - (1 - r) * inst.service        # the load reaches D, the dropoff service starts
        if k not in allowed[a]:
            err.append(f"[act] activity {a} on crane {k}, not allowed")
        if e1 < e0 - tt(e0):
            err.append(f"[act] activity {a}: drop {d:.10g} before the end of its service {p + inst.service:.10g}")
            continue
        if not still(k, p, e0, P):
            err.append(f"[service] activity {a}: crane {k} not at the pickup {P:.10g} throughout [{p:.10g}, {e0:.10g}]")
        if r < 1 and not still(k, e1, d, D):
            err.append(f"[service] activity {a}: crane {k} not at the dropoff {D:.10g} throughout [{e1:.10g}, {d:.10g}]")
        elif not near(k, d, D):
            err.append(f"[loaded] activity {a}: crane {k} at {at(tr[k], d):.10g}, not at the dropoff {D:.10g}, at drop {d:.10g}")
        if not o.push_loaded:
            want = e0 + abs(D - P) / vl
            if abs(e1 - want) > tt(want):
                err.append(f"[loaded] activity {a}: drop {d:.10g}, not {want + (1 - r) * inst.service:.10g} (straight at full loaded speed)")
            elif e1 > e0 and any(not near(k, t, P + (D - P) * (t - e0) / (e1 - e0)) for t in inside(tr[k], e0, e1)):
                err.append(f"[loaded] activity {a}: crane {k} leaves the straight loaded move")
        if o.max_excess is not None:
            ex = (e1 - e0) - abs(D - P) / vl
            if ex > o.max_excess + tt(d):
                err.append(f"[excess] activity {a}: excess under load {ex:.10g} > {o.max_excess:.10g}")
        if p < inst.ready[a] - tt(p):
            err.append(f"[ready] activity {a} picked at {p:.10g} before its ready time {inst.ready[a]:.10g}")
        if inst.due[a] > 0 and d > inst.due[a] + tt(d):
            err.append(f"[due] activity {a} dropped at {d:.10g} after its due date {inst.due[a]:.10g}")
        for q in inst.preds[a]:
            if q in act and p < act[q][2] - tt(p):
                err.append(f"[prec] activity {a} picked at {p:.10g} before predecessor {q} drops at {act[q][2]:.10g}")

    # ---- 4. one thing at a time; still during changes and pauses
    chg = [ch for ch in plan.changes if 0 <= ch[0] < C]
    for ch in plan.changes:
        if not 0 <= ch[0] < C:
            err.append(f"[change] change on unknown crane {ch[0]}")
    pau = [pp for pp in plan.pauses if 0 <= pp[1] < C]
    for pp in plan.pauses:
        if not 0 <= pp[1] < C:
            err.append(f"[pause] pause {pp[0]} on unknown crane {pp[1]}")
    for c in range(C):
        iv = [(p, d, f"activity {a}") for a, (k, p, d) in act.items() if k == c]
        iv += [(st, en, f"change at {st:.10g}") for cc, st, en, *_ in chg if cc == c]
        iv += [(st, en, f"pause {i}") for i, cc, _, st, en in pau if cc == c]
        iv.sort()
        for (s0, e0_, w0), (s1, e1, w1) in zip(iv, iv[1:]):
            if s1 < e0_ - tt(e0_):
                err.append(f"[overlap] crane {c}: {w0} [{s0:.10g}, {e0_:.10g}] and {w1} [{s1:.10g}, {e1:.10g}] overlap")
        # a later interval can also overlap an earlier, longer one
        for i, (s1, e1, w1) in enumerate(iv):
            for s0, e0_, w0 in iv[:max(0, i - 1)]:
                if s1 < e0_ - tt(e0_):
                    err.append(f"[overlap] crane {c}: {w0} [{s0:.10g}, {e0_:.10g}] and {w1} [{s1:.10g}, {e1:.10g}] overlap")
    for a, (k, p, d) in act.items():
        if p < -tt(0):
            err.append(f"[act] activity {a} picked at {p:.10g} before 0")
    for c, st, en, pos, fr, to in chg:
        if st < -tt(0):
            err.append(f"[change] crane {c}: change starts at {st:.10g} before 0")
        if en < st - tt(st):
            err.append(f"[change] crane {c}: change ends at {en:.10g} before it starts at {st:.10g}")
        elif not still(c, st, en, pos):
            err.append(f"[still] crane {c} not standing at {pos:.10g} during its change [{st:.10g}, {en:.10g}]")
    for i, c, _, st, en in pau:
        if 0 <= i < len(o.pauses) and not still(c, st, en, o.pauses[i]["pos"]):
            err.append(f"[still] crane {c} not standing at {o.pauses[i]['pos']:.10g} during pause {i} [{st:.10g}, {en:.10g}]")

    # ---- 5. tools
    if not o.tools:
        if chg:
            err.append("[change] change lines but no tools option")
    else:
        T = o.ntypes
        for c, st, en, pos, fr, to in chg:
            if abs((en - st) - o.change_time) > tt(en):
                err.append(f"[change] crane {c}: change [{st:.10g}, {en:.10g}] does not take {o.change_time:.10g}")
        takes, returns = [], []          # (time, type, crane)
        for c in range(C):
            cur = o.initial[c]
            mine = sorted((ch for ch in chg if ch[0] == c), key=lambda ch: ch[1])
            timeline = []                # (end, tool after the change)
            for _, st, en, pos, fr, to in mine:
                where = f"crane {c} change at {st:.10g}"
                if not (-1 <= fr < T and -1 <= to < T):
                    err.append(f"[change] {where}: unknown tool type")
                    continue
                if o.mode is None:
                    err.append(f"[change] {where}: no mode, no change possible")
                    continue
                if fr != cur:
                    err.append(f"[tool] {where}: from type {fr} but the crane carries {cur}")
                if o.mode == "per_crane":
                    if to < 0:
                        err.append(f"[change] {where}: per_crane change to no tool")
                    elif abs(pos - o.per_crane[c][to]) > tx(pos):
                        err.append(f"[change] {where}: at {pos:.10g}, not at per_crane[{c}][{to}] = {o.per_crane[c][to]:.10g}")
                else:
                    if fr < 0 and to < 0:
                        err.append(f"[change] {where}: neither a return nor a take")
                        continue
                    for j in (fr, to):
                        if j >= 0 and abs(pos - o.st_pos[j]) > tx(pos):
                            err.append(f"[station] {where}: at {pos:.10g}, not at station {j} ({o.st_pos[j]:.10g})")
                    if fr >= 0:
                        returns.append((en, fr, c))
                    if to >= 0:
                        takes.append((st, to, c))
                cur = to
                timeline.append((en, cur))
            for a, (k, p, d) in act.items():
                if k != c or o.required[a] < 0:
                    continue
                tool = o.initial[c]
                for en, after in timeline:   # changes done by the pick (one overlapping it is an [overlap])
                    if en <= p + tt(p):
                        tool = after
                if tool != o.required[a]:
                    err.append(f"[tool] activity {a}: crane {c} carries tool {tool}, needs {o.required[a]}")
        if o.mode == "stations":
            # copies: a take needs a copy at its start; a return adds one at its end
            takes.sort()
            for i, (ts, j, c) in enumerate(takes):
                have = (o.st_copies[j] + sum(1 for te, jj, _ in returns if jj == j and te <= ts + tt(ts))
                        - sum(1 for _, jj, _ in takes[:i] if jj == j))
                if have < 1:
                    err.append(f"[copies] crane {c} takes type {j} at {ts:.10g} but the station has no copy")
            # one crane at a time stopping at a station position
            for i, (c0, s0, e0_, x0, *_) in enumerate(chg):
                for c1, s1, e1, x1, *_ in chg[i + 1:]:
                    if c0 != c1 and abs(x0 - x1) <= tx(x0) and s1 < e0_ - tt(e0_) and s0 < e1 - tt(e1):
                        err.append(f"[station] cranes {c0} and {c1} stop at {x0:.10g} at once ([{s0:.10g}, {e0_:.10g}], [{s1:.10g}, {e1:.10g}])")

    # ---- 6. pauses
    seen: set[int] = set()
    for i, c, trip, st, en in plan.pauses:
        if not 0 <= i < len(o.pauses):
            err.append(f"[pause] unknown pause {i}")
            continue
        if i in seen:
            err.append(f"[pause] pause {i} twice")
            continue
        seen.add(i)
        q = o.pauses[i]
        if c != q["crane"]:
            err.append(f"[pause] pause {i} on crane {c}, not {q['crane']}")
        if st < q["earliest"] - tt(st):
            err.append(f"[pause] pause {i} starts at {st:.10g} before {q['earliest']:.10g}")
        if en > q["latest_end"] + tt(en):
            err.append(f"[pause] pause {i} ends at {en:.10g} after {q['latest_end']:.10g}")
        if abs((en - st) - q["duration"]) > tt(en):
            err.append(f"[pause] pause {i} lasts {en - st:.10g}, not {q['duration']:.10g}")
        if trip < -tt(0):
            err.append(f"[pause] pause {i}: trip start {trip:.10g} before 0")
        if trip > st + tt(st):
            err.append(f"[pause] pause {i}: trip start {trip:.10g} after its start {st:.10g}")
        elif 0 <= c < C:
            # the trip goes towards the pause position: the distance to it never grows (so no
            # other movement, e.g. a give-way, can hide in the trip)
            ts = [trip] + [t for t, _ in tr[c] if trip < t < st] + [st]
            gaps = [abs(at(tr[c], t) - q["pos"]) for t in ts]
            if any(b > a_ + tx(q["pos"]) for a_, b in zip(gaps, gaps[1:])):
                err.append(f"[pause] pause {i}: crane {c} moves away from the pause position during its trip from {trip:.10g}")
            # nothing else on the crane in [trip_start, end] (touching at the ends is fine)
            other = [(p, d, f"activity {a}") for a, (k, p, d) in act.items() if k == c]
            other += [(s0, e0_, f"change at {s0:.10g}") for cc, s0, e0_, *_ in chg if cc == c]
            other += [(s0, e0_, f"pause {j}") for j, cc, _, s0, e0_ in pau if cc == c and (j, s0) != (i, st)]
            for s0, e0_, w in other:
                if s0 < en - tt(en) and e0_ > trip + tt(trip):
                    err.append(f"[pause] pause {i}: crane {c} does {w} [{s0:.10g}, {e0_:.10g}] during its trip and pause [{trip:.10g}, {en:.10g}]")
    for i in range(len(o.pauses)):
        if i not in seen:
            err.append(f"[pause] pause {i} not taken")

    # ---- 7. zones
    for zi, z in enumerate(o.zones):
        lo, hi = z["lo"], z["hi"]
        for c in range(C):
            # the window [from, to) minus the crane's pauses, as pieces [a, b)
            pieces, a = [], z["from"]
            for _, cc, _, st, en in sorted((pp for pp in pau if pp[1] == c), key=lambda pp: pp[3]):
                if st > a:
                    pieces.append((a, min(st, z["to"])))
                a = max(a, en)
            pieces.append((a, z["to"]))
            hit = None
            for a, b in pieces:
                if b <= a:
                    continue
                ts = [a] + inside(tr[c], a, b) + [b]
                for u, w in zip(ts, ts[1:]):
                    xu, xw = at(tr[c], u), at(tr[c], w)
                    if min(xu, xw) < hi - tx(hi) and max(xu, xw) > lo + tx(lo):
                        hit = (u, w, xu, xw)
                        break
                if hit:
                    break
            if hit:
                err.append(f"[zone] crane {c} inside zone {zi} ({lo:.10g}, {hi:.10g}) between {hit[0]:.10g} and {hit[1]:.10g} "
                           f"({hit[2]:.10g} to {hit[3]:.10g})")

    # ---- 8. makespan
    ms, plain = makespans(o, act, chg, pau, tr)
    if plan.makespan is None:
        err.append("[makespan] no makespan line")
    elif abs(plan.makespan - ms) > tt(ms):
        err.append(f"[makespan] reported {plan.makespan:.10g}, but it is {ms:.10g}")
    return err, ms, plain


def makespans(o: Opts, act, chg, pau, tr) -> tuple[float, float]:
    """(makespan, plain makespan). The makespan: the latest drop, change end, and breakpoint of
    every crane's trajectory that is not in (trip_start, end] of one of its own pauses (pushes of
    other cranes count). The plain one: the latest drop, change end and breakpoint of any kind."""
    base = [d for _, _, d in act.values()] + [en for _, _, en, *_ in chg]
    ms = plain = max(base, default=0.0)
    for c, pts in enumerate(tr):
        own = [(trip, en) for _, cc, trip, _, en in pau if cc == c]
        for t, _ in pts:
            plain = max(plain, t)
            if not any(trip + tt(trip) < t <= en + tt(en) for trip, en in own):
                ms = max(ms, t)
    return ms, plain


# ---------------------------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__.split("\n\n")[1].strip(), file=sys.stderr)
        return 1
    try:
        inst = read_instance(argv[1])
        opts = {} if argv[2] == "-" else json.loads(Path(argv[2]).read_text())
        plan = read_plan(argv[3])
        err, ms, plain = check(inst, opts, plan)
    except (OSError, ValueError, IndexError) as e:   # json.JSONDecodeError is a ValueError
        print(f"bad input: {e}", file=sys.stderr)
        return 1
    for e in err:
        print(e)
    print(f"CHECK {'FAILED' if err else 'ok'} makespan {ms:.10g} plain {plain:.10g}")
    return 2 if err else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
