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

    # due dates: feasible for the sequential schedule that does the activities one at a time
    # in topological order, each starting at max(previous end, ready)
    seq_end = [0.0] * p.n
    t = 0.0
    for a in topo_order(inst.preds, key=inst.ready):
        t = max(t, inst.ready[a]) + worst[a]
        seq_end[a] = t
    if p.due == "horizon":
        H = p.horizon if p.horizon > 0 else math.ceil(max(seq_end) / 100) * 100
        inst.due = [float(H)] * p.n
    else:
        inst.due = [float(math.ceil(max(seq_end[a], inst.ready[a] + p.slack * worst[a]))) for a in range(p.n)]
    return inst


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


MANIFEST_FIELDS = ["name", "family", "file", "seed", "n", "cranes", "length", "precedences", "lower_bound", "params"]


def run_families(config: Path, out: Path) -> None:
    cfg = tomllib.loads(config.read_text(encoding="utf-8"))
    rows = []
    for fam, spec in cfg["family"].items():
        base = dict(spec.get("params", {}))
        seeds = spec.get("seeds", [1, 2, 3])
        grid = spec.get("grid", [{}])
        for g in grid:
            for seed in seeds:
                d = {**base, **g}
                p = params_from(d)
                tag = "_".join(f"{k}{v}" for k, v in g.items()) if g else ""
                name = f"{fam}_n{p.n}_c{p.cranes}" + (f"_{tag}" if tag and set(g) - {"n", "cranes"} else "") + f"_s{seed}"
                inst = generate(p, seed)
                file = out / fam / f"{name}.dat"
                write_dat(inst, file)
                rows.append({
                    "name": name, "family": fam, "file": file.relative_to(out).as_posix(), "seed": seed,
                    "n": p.n, "cranes": p.cranes, "length": p.length,
                    "precedences": sum(len(q) for q in inst.preds),
                    "lower_bound": round(lower_bound(inst), 3),
                    "params": json.dumps(dataclasses.asdict(p), sort_keys=True),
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
    a = ap.parse_args(argv)
    if a.cmd == "families":
        run_families(a.config, a.out)
    else:
        p = Params(**{fld.name: getattr(a, fld.name) for fld in dataclasses.fields(Params)})
        inst = generate(p, a.seed)
        write_dat(inst, a.output)
        print(f"{a.output}: {p.n} activities, {p.cranes} cranes, {sum(len(q) for q in inst.preds)} precedences, "
              f"lower bound {lower_bound(inst):.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
