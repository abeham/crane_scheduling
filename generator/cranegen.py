"""Parameterizable instance generator for crane scheduling on one runway.

Writes the format of crane_scheduling_best4.dat with the optional Allowed block (see
src/data.cpp):

    N C L SafetyDistance Speed ServiceTime
    Pickup[N] Dropoff[N] ReadyTime[N] DueDate[N]
    InitPos[C] MinPos[C] MaxPos[C]
    Allowed[N][C]
    Precedences[N][N]            Precedences[suc][pre] = 1

Warehouse model. The runway is [0, L]. Crane c (left to right) may travel in
[c * gap, L - (C - 1 - c) * gap] with gap >= SafetyDistance, so a crane at any point of its
range can always be evaded by every other crane. Activities move one unit load:

    store     dock -> storage bay
    retrieve  storage bay -> dock
    relocate  storage bay -> storage bay  (also the moves that clear a blocked bay)

With layout "uniform" pickup and dropoff are independent uniform positions instead.

A retrieval (or relocation) may be blocked: loads at neighbouring bays (+-1, +-2 positions)
have to be relocated first. Those relocations are predecessors of the blocked activity and can
themselves be blocked (chains), as in crane_scheduling_best4.dat.

Every instance is feasible by construction: each activity's pickup and dropoff lie in the
range of at least one crane (Allowed lists exactly those cranes), precedences are acyclic,
and due dates are either one loose horizon or per-activity windows that a one-crane-at-a-time
schedule meets (see `due`). Fixed seeds; the parameters go into the manifest.

Options of the extended model (docs/extended-model.md, OptParams below; all off by default):
switched on, they go into a sidecar `<name>.options.json` next to the .dat, drawn from their
own seeded streams after the base instance (so the base draws never change), and the due dates
are recomputed so that the sequential schedule still meets them under the options (see
make_options for what is guaranteed). With every option off the output is the base output.
A family entry may carry a `label`, which then names it instead of its parameters.

    python generator/cranegen.py families [--config generator/families.toml] [--out instances]
    python generator/cranegen.py single --n 50 --cranes 3 --seed 1 [--param value ...] -o x.dat
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import math
import random
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Params:
    n: int = 50                  # activities
    cranes: int = 2
    length: int = 400            # runway length
    safety: int = 10             # safety distance between neighbouring cranes
    gap: int = 15                # crane range offset (>= safety): crane c in [c*gap, L-(C-1-c)*gap]
    speed: float = 1.66
    service: float = 62.0

    layout: str = "docks"        # "docks" | "uniform"
    docks: str = "spread"        # where the docks are: "left", "right", "both", "middle", "spread"
    n_docks: int = 6
    dock_zone: int = 30          # width of a dock zone (left/right/both/middle)
    store: float = 0.3           # share of store activities (dock -> bay)
    retrieve: float = 0.4        # share of retrievals (bay -> dock); the rest are relocations
    locality: float = 0.0        # 0: bays uniform; > 0: bays near the dock, exponential with mean locality*L

    blocked: float = 0.25        # probability that a retrieval/relocation is blocked
    max_blockers: int = 2        # blockers per blocked activity (1..max)
    chain: float = 0.2           # probability that a blocker is itself blocked (one level)

    arrivals: str = "static"     # "static" (all ready at 0) | "poisson"
    load: float = 0.8            # poisson: offered load (work arriving per crane and time unit)
    due: str = "horizon"         # "horizon" | "window"
    horizon: float = 0.0         # "horizon": the due date of all; 0: computed (one crane at a time)
    slack: float = 4.0           # "window": due = ready + slack * work + one crane-at-a-time backlog bound

    def check(self) -> None:
        if self.cranes < 1 or self.cranes > 5:
            raise ValueError("cranes must be 1..5 (the Solventia model's limit)")
        if self.gap < self.safety:
            raise ValueError("gap must be >= safety")
        if (self.cranes - 1) * self.gap * 2 >= self.length:
            raise ValueError("runway too short for the crane ranges")
        if self.layout not in ("docks", "uniform"):
            raise ValueError("layout: docks | uniform")
        if self.docks not in ("left", "right", "both", "middle", "spread"):
            raise ValueError("docks: left | right | both | middle | spread")
        if self.arrivals not in ("static", "poisson"):
            raise ValueError("arrivals: static | poisson")
        if self.due not in ("horizon", "window"):
            raise ValueError("due: horizon | window")


@dataclass
class OptParams:
    """The options of the extended model (docs/extended-model.md), written to a sidecar
    `<name>.options.json`. Every option is off by default; the settings below a switch only
    matter when the switch is on."""
    # C. speeds
    loaded: float = 0.0          # switch: loaded speed = loaded * speed (0 < loaded <= 1); 0: off
    loaded_min: float = 0.0      # > 0: per activity a factor uniform in [loaded_min, loaded] (load weight)
    # A. pushing a loaded crane, B. maximum excess time under load
    push_loaded: bool = False
    max_excess_loaded: float = 0.0   # seconds; 0: no bound
    # D. tools
    tools: int = 0               # switch: number of tool types; 0: off
    tool_share: list[float] = field(default_factory=list)   # share of activities needing type j; []: 1/tools each
    tool_mode: str = "per_crane"     # "per_crane" | "stations"
    tool_change: float = 30.0    # change time (each stop)
    tool_initial: str = "cycle"  # "cycle": crane c starts with type c mod tools; "none": no tool
    tool_spacing: int = 5        # per_crane: crane c's change positions, this far apart around InitPos[c]
    tool_stations: str = "spread"    # stations: "spread" over the rail part every crane reaches | "shared" (one spot)
    tool_copies: int = 1         # stations: copies of each type at its station at the start
    # E. pauses (one per crane, at its initial position)
    pause_duration: float = 0.0  # switch: seconds; 0: off
    pause_window: float = 1800.0     # window length (>= duration)
    pause_start: float = 0.5     # window start of crane 0, as a share of the instance's lower bound
    pause_stagger: float = 0.0   # crane c's window starts c * stagger later
    # F. blocked zones
    zones: int = 0               # switch: number of zones; 0: off
    zone_width: int = 40
    zone_duration: float = 600.0
    zone_span: float = 1.0       # zones lie in time inside [L / speed, zone_span * lower bound]

    def on(self) -> bool:
        return (self.loaded > 0 or self.push_loaded or self.max_excess_loaded > 0 or self.tools > 0
                or self.pause_duration > 0 or self.zones > 0)

    def check(self, p: Params) -> None:
        if not 0 <= self.loaded <= 1:
            raise ValueError("loaded must be in (0, 1] (0: off)")
        if self.loaded_min and not 0 < self.loaded_min <= self.loaded:
            raise ValueError("loaded_min must be in (0, loaded]")
        if self.max_excess_loaded < 0:
            raise ValueError("max_excess_loaded must be >= 0")
        if self.tools < 0:
            raise ValueError("tools must be >= 0")
        if self.tools:
            if self.tool_share and (len(self.tool_share) != self.tools or any(x < 0 for x in self.tool_share)
                                    or sum(self.tool_share) > 1 + 1e-9):
                raise ValueError("tool_share: one share >= 0 per type, summing to at most 1")
            if self.tool_mode not in ("per_crane", "stations"):
                raise ValueError("tool_mode: per_crane | stations")
            if self.tool_initial not in ("cycle", "none"):
                raise ValueError("tool_initial: cycle | none")
            if self.tool_stations not in ("spread", "shared"):
                raise ValueError("tool_stations: spread | shared")
            if self.tool_change < 0 or self.tool_copies < 0 or self.tool_spacing < 0:
                raise ValueError("tool_change, tool_copies, tool_spacing must be >= 0")
            held = p.cranes if self.tool_initial == "cycle" else 0
            if self.tool_mode == "stations" and self.tools * self.tool_copies + held < p.cranes + 1:
                raise ValueError("stations: tools * tool_copies + tools carried at the start must exceed the "
                                 "number of cranes (else a crane may wait for a copy forever)")
        if self.pause_duration < 0 or (self.pause_duration and self.pause_window < self.pause_duration):
            raise ValueError("pause_window must be >= pause_duration > 0")
        if self.pause_start < 0 or self.pause_stagger < 0:
            raise ValueError("pause_start, pause_stagger must be >= 0")
        if self.zones < 0 or (self.zones and (self.zone_width <= 0 or self.zone_duration <= 0
                                             or self.zone_width >= p.length)):
            raise ValueError("zones need 0 < zone_width < length and zone_duration > 0")


@dataclass
class Instance:
    p: Params
    pickup: list[int] = field(default_factory=list)
    dropoff: list[int] = field(default_factory=list)
    ready: list[float] = field(default_factory=list)
    due: list[float] = field(default_factory=list)
    init: list[int] = field(default_factory=list)
    lo: list[int] = field(default_factory=list)
    hi: list[int] = field(default_factory=list)
    allowed: list[list[int]] = field(default_factory=list)
    preds: list[list[int]] = field(default_factory=list)   # preds[a]: activities before a
    kind: list[str] = field(default_factory=list)


def crane_ranges(p: Params) -> tuple[list[int], list[int]]:
    lo = [c * p.gap for c in range(p.cranes)]
    hi = [p.length - (p.cranes - 1 - c) * p.gap for c in range(p.cranes)]
    return lo, hi


def dock_positions(p: Params, rng: random.Random) -> list[int]:
    L, z, k = p.length, p.dock_zone, max(1, p.n_docks)
    edge = (p.cranes - 1) * p.gap   # reachable by crane 0 and by the last crane respectively
    if p.docks == "left":
        spots = [rng.randint(0, min(z, L - edge - 1)) for _ in range(k)]
    elif p.docks == "right":
        spots = [rng.randint(max(L - z, edge + 1), L) for _ in range(k)]
    elif p.docks == "both":
        spots = [rng.randint(0, z) if i % 2 == 0 else rng.randint(L - z, L) for i in range(k)]
    elif p.docks == "middle":
        spots = [rng.randint(L // 2 - z // 2, L // 2 + z // 2) for _ in range(k)]
    else:  # spread: evenly over the runway with jitter
        spots = [int(round((i + 0.5) * L / k + rng.uniform(-L / (4 * k), L / (4 * k)))) for i in range(k)]
    return [min(max(x, 0), L) for x in spots]


def storage_bounds(p: Params) -> tuple[int, int]:
    # bays are where every crane's range overlaps enough for evasion; keep the dock zones free
    lo, hi = 0, p.length
    if p.layout == "docks":
        if p.docks in ("left", "both"):
            lo = p.dock_zone + 1
        if p.docks in ("right", "both"):
            hi = p.length - p.dock_zone - 1
    return lo, hi


def covers(lo: list[int], hi: list[int], a: int, b: int) -> list[int]:
    return [int(lo[c] <= min(a, b) and max(a, b) <= hi[c]) for c in range(len(lo))]


def generate(p: Params, seed: int) -> Instance:
    p.check()
    rng = random.Random(seed)
    inst = Instance(p=p)
    lo, hi = crane_ranges(p)
    inst.lo, inst.hi = lo, hi
    # initial positions: evenly spread, at least gap apart, inside the ranges
    inst.init = [min(max(int(round((c + 0.5) * p.length / p.cranes)), lo[c]), hi[c]) for c in range(p.cranes)]
    for c in range(1, p.cranes):
        inst.init[c] = max(inst.init[c], inst.init[c - 1] + p.gap)

    docks = dock_positions(p, rng)
    bay_lo, bay_hi = storage_bounds(p)
    occupied: set[int] = set()   # bays holding a load that a blocked activity refers to

    def bay(near: int | None = None) -> int:
        for _ in range(1000):
            if near is not None and p.locality > 0:
                x = near + int(round(rng.expovariate(1.0 / (p.locality * p.length)))) * rng.choice((-1, 1))
            else:
                x = rng.randint(bay_lo, bay_hi)
            if bay_lo <= x <= bay_hi:
                return x
        return rng.randint(bay_lo, bay_hi)

    def coverable(a: int, b: int) -> bool:
        return any(covers(lo, hi, a, b))

    acts: list[tuple[int, int, str]] = []
    preds: list[list[int]] = []

    def add(pick: int, drop: int, kind: str) -> int:
        acts.append((pick, drop, kind))
        preds.append([])
        return len(acts) - 1

    def blockers_for(a: int, x: int, depth: int) -> None:
        # loads at neighbouring bays must be relocated first
        k = rng.randint(1, max(1, p.max_blockers))
        offsets = rng.sample([-2, -1, 1, 2], k=min(k, 4))
        for off in offsets:
            if len(acts) >= p.n:
                return
            y = x + off
            if not (bay_lo <= y <= bay_hi) or y in occupied:
                continue
            for _ in range(100):
                d = bay(y)
                if d != y and coverable(y, d):
                    break
            else:
                continue
            occupied.add(y)
            b = add(y, d, "unblock")
            preds[a].append(b)
            if depth == 0 and rng.random() < p.chain:
                blockers_for(b, y, 1)

    while len(acts) < p.n:
        for _ in range(1000):
            if p.layout == "uniform":
                a_, b_ = rng.randint(0, p.length), rng.randint(0, p.length)
                kind = "move"
            else:
                r = rng.random()
                dock = rng.choice(docks)
                if r < p.store:
                    a_, b_, kind = dock, bay(dock), "store"
                elif r < p.store + p.retrieve:
                    a_, b_, kind = bay(dock), dock, "retrieve"
                else:
                    a_ = bay()
                    b_, kind = bay(a_), "relocate"
            if coverable(a_, b_) and a_ not in occupied:
                break
        else:
            raise RuntimeError("cannot place an activity that some crane covers; check the parameters")
        a = add(a_, b_, kind)
        if kind in ("retrieve", "relocate", "move") and rng.random() < p.blocked:
            occupied.add(a_)
            blockers_for(a, a_, 0)

    # shuffle the ids so that blockers don't always come right after their activity
    perm = list(range(p.n))
    rng.shuffle(perm)            # perm[old] = new id
    inv = [0] * p.n
    for old, new in enumerate(perm):
        inv[new] = old
    inst.pickup = [acts[inv[i]][0] for i in range(p.n)]
    inst.dropoff = [acts[inv[i]][1] for i in range(p.n)]
    inst.kind = [acts[inv[i]][2] for i in range(p.n)]
    inst.preds = [sorted(perm[q] for q in preds[inv[i]]) for i in range(p.n)]
    inst.allowed = [covers(lo, hi, a, b) for a, b in zip(inst.pickup, inst.dropoff)]

    work = [p.service + abs(b - a) / p.speed for a, b in zip(inst.pickup, inst.dropoff)]
    # a one-crane-at-a-time schedule: each activity costs at most its work plus a full-length
    # deadhead and evasion; that bounds any backlog
    worst = [w + 2 * p.length / p.speed for w in work]

    # ready times
    if p.arrivals == "static":
        inst.ready = [0.0] * p.n
    else:
        mean_gap = (sum(work) / p.n) / (p.cranes * p.load)
        t, ready = 0.0, [0.0] * p.n
        order = topo_order(inst.preds)
        for a in order:
            t += rng.expovariate(1.0 / mean_gap)
            ready[a] = round(t, 1)
        inst.ready = ready

    set_due(inst, worst)
    return inst


def set_due(inst: Instance, worst: list[float], delay: float = 0.0) -> None:
    """Due dates feasible for the sequential schedule that does the activities one at a time
    in topological order, each starting at max(previous end, ready) and taking at most
    worst[a]; `delay` is time that schedule loses on top (pauses and zones, see make_options)."""
    p = inst.p
    seq_end = [0.0] * p.n
    t = 0.0
    for a in topo_order(inst.preds, key=inst.ready):
        t = max(t, inst.ready[a]) + worst[a]
        seq_end[a] = t + delay
    if p.due == "horizon":
        H = p.horizon if p.horizon > 0 else math.ceil(max(seq_end) / 100) * 100
        inst.due = [float(H)] * p.n
    else:
        inst.due = [float(math.ceil(max(seq_end[a], inst.ready[a] + p.slack * worst[a]))) for a in range(p.n)]


def topo_order(preds: list[list[int]], key: list[float] | None = None) -> list[int]:
    n = len(preds)
    succ = [[] for _ in range(n)]
    indeg = [0] * n
    for a in range(n):
        for q in preds[a]:
            succ[q].append(a)
            indeg[a] += 1
    import heapq
    k = key or [0.0] * n
    heap = [(k[a], a) for a in range(n) if indeg[a] == 0]
    heapq.heapify(heap)
    out = []
    while heap:
        _, a = heapq.heappop(heap)
        out.append(a)
        for b in succ[a]:
            indeg[b] -= 1
            if indeg[b] == 0:
                heapq.heappush(heap, (k[b], b))
    if len(out) != n:
        raise RuntimeError("precedences have a cycle")
    return out


def lower_bound(inst: Instance) -> float:
    """A simple makespan bound: work spread over the cranes, and the longest chain of
    ready time plus work along the precedences (deadheads and interference ignored)."""
    p = inst.p
    work = [p.service + abs(b - a) / p.speed for a, b in zip(inst.pickup, inst.dropoff)]
    fin = [0.0] * p.n
    for a in topo_order(inst.preds):
        start = max([inst.ready[a]] + [fin[q] for q in inst.preds[a]])
        fin[a] = start + work[a]
    return max(max(fin), sum(work) / p.cranes)


def park(inst: Instance, zlo: int, zhi: int) -> list[int] | None:
    """A configuration with every crane outside the open interval (zlo, zhi), neighbours at
    least gap apart, everyone inside its range; None if there is none."""
    p = inst.p
    for k in range(p.cranes + 1):          # cranes 0..k-1 left of zlo, k.. right of zhi
        x, xs = None, []
        for c in range(p.cranes):
            x = inst.lo[c] if x is None else max(inst.lo[c], x + p.gap)
            if c == k:
                x = max(x, zhi)
            xs.append(x)
        if all(xs[c] <= inst.hi[c] for c in range(p.cranes)) and all(xs[c] <= zlo for c in range(k)):
            return xs
    return None


def make_options(inst: Instance, o: OptParams, seed: int, lb: float) -> dict:
    """The options file of an instance, and its due dates recomputed so that the sequential
    schedule of `generate` still meets them under the options.

    Guarantees (by construction, each also checked here or in OptParams.check):
    - loaded speeds are at most the empty speed (= the .dat speed);
    - per_crane change positions lie inside the crane's range, distinct between cranes;
    - stations lie in the part of the rail every crane reaches, and tools * copies + tools carried
      at the start exceed the number of cranes, so a missing copy can always be freed by a change
      of the crane that holds it;
    - each crane pauses at its InitPos (a configuration that respects the safety distance),
      windows start after L / speed and end inside the horizon;
    - for every zone there is a configuration with all cranes outside it, it starts after L / speed,
      and the events (the pause round, each zone) are at least L / speed apart in time.
    The sequential schedule then stops before each event, parks (InitPos for the pauses, the zone's
    configuration for a zone), waits it out and resumes, losing at most max worst + L / speed + the
    event's length; the due dates include that loss and the slower loaded legs and tool changes.
    Not guaranteed: anything about a fixed `horizon` (> 0), which is kept as given. A zone may cover
    a dock or bay; activities there just wait for the zone to end."""
    p = inst.p
    o.check(p)
    L, v, C, n = p.length, p.speed, p.cranes, p.n
    run = L / v
    opts: dict = {}

    vload = [v] * n
    if o.loaded > 0:
        loaded = round(v * o.loaded, 4)
        opts["speed"] = {"empty": v, "loaded": loaded}
        vload = [loaded] * n
        if o.loaded_min > 0:
            rng = random.Random(f"speed-{seed}")
            vload = [round(v * round(rng.uniform(o.loaded_min, o.loaded), 3), 4) for _ in range(n)]
            opts["speed"]["loaded_by_activity"] = vload
    if o.push_loaded:
        opts["push_loaded"] = True
    if o.max_excess_loaded > 0:
        opts["max_excess_loaded"] = o.max_excess_loaded

    tool_extra = 0.0
    if o.tools > 0:
        rng = random.Random(f"tools-{seed}")
        T = o.tools
        share = o.tool_share or [1.0 / T] * T
        req = []
        for _ in range(n):
            r, j = rng.random(), -1
            for t, s in enumerate(share):
                if r < s:
                    j = t
                    break
                r -= s
            req.append(j)
        tools = {"types": [f"tool{j}" for j in range(T)], "required": req,
                 "initial": [c % T if o.tool_initial == "cycle" else -1 for c in range(C)],
                 "change_time": o.tool_change, "mode": o.tool_mode}
        if o.tool_mode == "per_crane":
            pc = [[min(max(int(round(inst.init[c] + (j - (T - 1) / 2) * o.tool_spacing)), inst.lo[c]), inst.hi[c])
                   for j in range(T)] for c in range(C)]
            if len({x for row in pc for x in row}) < sum(len(set(row)) for row in pc):
                raise ValueError("per_crane change positions collide between cranes; lower tool_spacing")
            tools["per_crane"] = pc
            tool_extra = run + o.tool_change
        else:
            a, b = (C - 1) * p.gap, L - (C - 1) * p.gap      # every crane reaches [a, b]
            pos = [int(round((a + b) / 2)) if o.tool_stations == "shared" else int(round(a + (j + 0.5) * (b - a) / T))
                   for j in range(T)]
            tools["stations"] = [{"type": j, "pos": pos[j], "copies": o.tool_copies} for j in range(T)]
            # another crane frees the copy (return, take another type), then this crane changes
            tool_extra = 4 * (run + o.tool_change)
        opts["tools"] = tools

    work = [p.service + abs(b - a) / vl for a, b, vl in zip(inst.pickup, inst.dropoff, vload)]
    worst = [w + 2 * run + tool_extra for w in work]
    events: list[tuple[float, float]] = []

    if o.pause_duration > 0:
        e = round(o.pause_start * lb)
        if e < run:
            raise ValueError(f"pause window starts at {e} s, before L / speed = {run:.0f} s")
        pauses = [{"crane": c, "pos": inst.init[c], "duration": o.pause_duration,
                   "earliest": e + c * o.pause_stagger, "latest_end": e + c * o.pause_stagger + o.pause_window}
                  for c in range(C)]
        opts["pauses"] = pauses
        events.append((e, e + (C - 1) * o.pause_stagger + o.pause_duration))

    if o.zones > 0:
        rng = random.Random(f"zones-{seed}")
        last = o.zone_span * lb - o.zone_duration
        if last < run:
            raise ValueError("zone_span * lower bound leaves no room for a zone after L / speed")
        zones = []
        for _ in range(o.zones):
            for _ in range(1000):
                zlo = rng.randint(0, L - o.zone_width)
                fr = max(round(rng.uniform(run, last)), math.ceil(run))
                to = fr + o.zone_duration
                if park(inst, zlo, zlo + o.zone_width) is not None and \
                        all(fr >= e1 + run or to + run <= e0 for e0, e1 in events):
                    break
            else:
                raise ValueError("cannot place the zones apart in time; fewer or shorter zones, or a larger zone_span")
            zones.append({"lo": zlo, "hi": zlo + o.zone_width, "from": fr, "to": to})
            events.append((fr, to))
        opts["zones"] = sorted(zones, key=lambda z: z["from"])

    delay = sum(max(worst) + run + (e1 - e0) for e0, e1 in events)
    set_due(inst, worst, delay)
    for pz in opts.get("pauses", []):
        if pz["latest_end"] > max(inst.due):
            raise ValueError(f"pause window ends at {pz['latest_end']}, after the horizon {max(inst.due)}")
    return opts


def write_options(opts: dict, path: Path) -> None:
    def norm(x):   # integral numbers as ints, whether they came from TOML or the command line
        if isinstance(x, dict):
            return {k: norm(y) for k, y in x.items()}
        if isinstance(x, list):
            return [norm(y) for y in x]
        if isinstance(x, float) and x.is_integer():
            return int(x)
        return x
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(norm(opts), indent=1) + "\n", encoding="ascii", newline="\n")


def options_path(dat: Path) -> Path:
    return dat.with_name(dat.stem + ".options.json")


def validate_options(dat: Path, side: Path) -> None:
    """Check a written sidecar with the reader of the extended model (bench/options_ext.py)."""
    bench = Path(__file__).resolve().parent.parent / "bench"
    if str(bench) not in sys.path:
        sys.path.insert(0, str(bench))
    from options_ext import load_options   # noqa: E402
    from cranedat import read_dat           # noqa: E402
    load_options(side, read_dat(dat))


def fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else repr(round(x, 6))


def write_dat(inst: Instance, path: Path) -> None:
    p = inst.p
    lines = [" ".join([str(p.n), str(p.cranes), str(p.length), str(p.safety), fmt(p.speed), fmt(p.service)])]
    for v in (inst.pickup, inst.dropoff, inst.ready, inst.due):
        lines.append(" ".join(fmt(x) for x in v))
    for v in (inst.init, inst.lo, inst.hi):
        lines.append(" ".join(fmt(x) for x in v))
    for row in inst.allowed:
        lines.append(" ".join(map(str, row)))
    for suc in range(p.n):
        row = [0] * p.n
        for q in inst.preds[suc]:
            row[q] = 1
        lines.append(" ".join(map(str, row)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")


def params_from(d: dict) -> Params:
    names = {f.name for f in dataclasses.fields(Params)}
    bad = set(d) - names
    if bad:
        raise ValueError(f"unknown parameters: {sorted(bad)}")
    return Params(**d)


OPT_NAMES = {f.name for f in dataclasses.fields(OptParams)}


def split_params(d: dict) -> tuple[Params, OptParams]:
    """Base parameters and options parameters of one family entry."""
    return params_from({k: x for k, x in d.items() if k not in OPT_NAMES}), \
        OptParams(**{k: x for k, x in d.items() if k in OPT_NAMES})


MANIFEST_FIELDS = ["name", "family", "file", "seed", "n", "cranes", "length", "precedences", "lower_bound", "params"]


def run_families(config: Path, out: Path) -> None:
    cfg = tomllib.loads(config.read_text(encoding="utf-8"))
    rows = []
    for fam, spec in cfg["family"].items():
        base = dict(spec.get("params", {}))
        seeds = spec.get("seeds", [1, 2, 3])
        grid = spec.get("grid", [{}])
        for g in grid:
            g = dict(g)
            label = g.pop("label", None)     # names the entry instead of its parameters
            for seed in seeds:
                d = {**base, **g}
                p, o = split_params(d)
                if label is not None:
                    name = f"{fam}_n{p.n}_c{p.cranes}_{label}_s{seed}"
                else:
                    tag = "_".join(f"{k}{v}" for k, v in g.items()) if g else ""
                    name = f"{fam}_n{p.n}_c{p.cranes}" + (f"_{tag}" if tag and set(g) - {"n", "cranes"} else "") + f"_s{seed}"
                inst = generate(p, seed)
                lb = lower_bound(inst)
                params = dataclasses.asdict(p)
                file = out / fam / f"{name}.dat"
                if o.on():
                    try:
                        opts = make_options(inst, o, seed, lb)
                    except ValueError as e:
                        raise ValueError(f"{name}: {e}") from None
                    params["options"] = dataclasses.asdict(o)
                write_dat(inst, file)
                if o.on():
                    write_options(opts, options_path(file))
                    validate_options(file, options_path(file))
                rows.append({
                    "name": name, "family": fam, "file": file.relative_to(out).as_posix(), "seed": seed,
                    "n": p.n, "cranes": p.cranes, "length": p.length,
                    "precedences": sum(len(q) for q in inst.preds),
                    "lower_bound": round(lb, 3),
                    "params": json.dumps(params, sort_keys=True),
                })
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "manifest.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} instances in {len(cfg['family'])} families -> {out}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("families", help="generate every family of a config file")
    f.add_argument("--config", type=Path, default=Path(__file__).with_name("families.toml"))
    f.add_argument("--out", type=Path, default=Path("instances"))
    s = sub.add_parser("single", help="generate one instance")
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("-o", "--output", type=Path, required=True)
    for fld in dataclasses.fields(Params):
        s.add_argument(f"--{fld.name}", type=type(fld.default), default=fld.default)
    o_args = s.add_argument_group("options of the extended model (any switched on: also writes <output stem>.options.json)")
    for fld in dataclasses.fields(OptParams):
        if fld.type in ("bool", bool):
            o_args.add_argument(f"--{fld.name}", action="store_true")
        elif fld.name == "tool_share":
            o_args.add_argument(f"--{fld.name}", type=lambda x: [float(t) for t in x.split(",") if t], default=[],
                                help="comma-separated shares, one per tool type")
        else:
            o_args.add_argument(f"--{fld.name}", type=type(fld.default), default=fld.default)
    a = ap.parse_args(argv)
    if a.cmd == "families":
        run_families(a.config, a.out)
    else:
        p = Params(**{fld.name: getattr(a, fld.name) for fld in dataclasses.fields(Params)})
        o = OptParams(**{fld.name: getattr(a, fld.name) for fld in dataclasses.fields(OptParams)})
        inst = generate(p, a.seed)
        lb = lower_bound(inst)
        opts = make_options(inst, o, a.seed, lb) if o.on() else None
        write_dat(inst, a.output)
        if opts is not None:
            write_options(opts, options_path(a.output))
            validate_options(a.output, options_path(a.output))
        print(f"{a.output}: {p.n} activities, {p.cranes} cranes, {sum(len(q) for q in inst.preds)} precedences, "
              f"lower bound {lb:.1f}" + (f", options {options_path(a.output)}" if opts is not None else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
