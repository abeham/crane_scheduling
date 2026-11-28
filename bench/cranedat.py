"""Read a crane instance (.dat, the format of README "Instance format") and a crane_run plan.

Shared by bench/bounds.py and bench/cpsat.py. `domain` mirrors craneDomain in src/model.cpp:
the cranes that can do an activity with every crane inside its range. It is a property of the
problem, not of the decoder: while crane k serves at min(P, D), every crane c < k is at most
min(P, D) - (k - c) s, and likewise to the right.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Inst:
    name: str
    n: int
    cranes: int
    length: float
    safety: float
    speed: float
    service: float
    pickup: list[float]
    dropoff: list[float]
    ready: list[float]
    due: list[float]
    init: list[float]
    minpos: list[float]
    maxpos: list[float]
    preds: list[list[int]]                       # preds[a]: activities that must end before a's pick
    lo: list[int] = field(default_factory=list)  # allowed cranes of a: lo[a]..hi[a]
    pick_share: float = 1.0                      # share of the service at the pickup, the rest at the dropoff
    hi: list[int] = field(default_factory=list)

    def work(self, a: int) -> float:
        """Service plus loaded travel: the time a crane spends on a after reaching its pickup."""
        return self.service + abs(self.dropoff[a] - self.pickup[a]) / self.speed


def read_dat(path: Path | str) -> Inst:
    path = Path(path)
    v = [float(t) for t in path.read_text().split()]
    n, c = int(v[0]), int(v[1])
    i = 6

    def take(k: int) -> list[float]:
        nonlocal i
        out = v[i:i + k]
        i += k
        return out

    pick, drop, ready, due = take(n), take(n), take(n), take(n)
    init, mn, mx = take(c), take(c), take(c)
    base = 6 + 4 * n + 3 * c + n * n
    allowed = None
    if len(v) == base + n * c:
        allowed = take(n * c)
    elif len(v) != base:
        raise ValueError(f"{path}: expected {base} values (or {base + n * c} with Allowed), found {len(v)}")
    prec = take(n * n)
    preds = [[p for p in range(n) if prec[s * n + p] != 0] for s in range(n)]
    inst = Inst(path.stem, n, c, v[2], v[3], v[4], v[5], pick, drop, ready, due, init, mn, mx, preds)
    for a in range(n):
        ks = [k for k in range(c) if allowed is None or allowed[a * c + k] != 0]
        lo, hi = domain(inst, a, min(ks), max(ks))
        inst.lo.append(lo)
        inst.hi.append(hi)
    return inst


def domain(inst: Inst, a: int, lo: int, hi: int) -> tuple[int, int]:
    m, M, s = min(inst.pickup[a], inst.dropoff[a]), max(inst.pickup[a], inst.dropoff[a]), inst.safety
    ok = [k for k in range(lo, hi + 1)
          if inst.minpos[k] <= m and M <= inst.maxpos[k]
          and all(m - (k - c) * s >= inst.minpos[c] for c in range(k))
          and all(M + (c - k) * s <= inst.maxpos[c] for c in range(k + 1, inst.cranes))]
    if not ok:
        raise ValueError(f"{inst.name}: activity {a} has no crane")
    return min(ok), max(ok)


def plan_share(path: Path | str) -> float:
    """The pickup share a crane_run plan was made with: `pickup_share r` in its first line, else 1."""
    head = Path(path).read_text().splitlines()[0].split()
    return float(head[head.index("pickup_share") + 1]) if "pickup_share" in head else 1.0


def read_plan(path: Path | str) -> list[tuple[int, int, float, float, float, list[float], list[float]]]:
    """(activity, crane, start, pick, end, positions after the step, move starts) per step of a
    crane_run plan. Plans without move columns (before the entry decoder) start every move at
    the step's start."""
    out, moves = [], False
    for line in Path(path).read_text().splitlines():
        if line.startswith("#"):
            moves = moves or " move0" in line
            continue
        if not line.strip():
            continue
        t = line.split()
        rest = [float(x) for x in t[6:]]
        C = len(rest) // 2 if moves else len(rest)
        mv = rest[C:] if moves else [float(t[3])] * C
        out.append((int(t[1]), int(t[2]), float(t[3]), float(t[4]), float(t[5]), rest[:C], mv))
    return out


def trajectories(inst: Inst, plan) -> list[list[tuple[float, float]]]:
    """Each crane's piecewise-linear trajectory [(t, x), ...] in a plan, built as src/check.cpp
    builds it: the assigned crane goes to the pickup, serves there for its share of the service
    (inst.pick_share), goes to the dropoff and serves there for the rest; a crane
    whose position changes in a step moves there at speed from its move start."""
    tr = [[(0.0, x)] for x in inst.init]
    pos = list(inst.init)

    def move(c: int, t0: float, x: float) -> float:
        t, last = max(t0, tr[c][-1][0]), tr[c][-1][1]
        if t > tr[c][-1][0]:
            tr[c].append((t, last))
        arrive = t + abs(x - last) / inst.speed
        if x != last:
            tr[c].append((arrive, x))
        return arrive

    for a, k, start, pick, end, after, starts in plan:
        arrive = move(k, start, inst.pickup[a])
        pick = max(pick, arrive)
        if pick > tr[k][-1][0]:
            tr[k].append((pick, inst.pickup[a]))
        up = pick + inst.pick_share * inst.service
        tr[k].append((up, inst.pickup[a]))
        if inst.dropoff[a] != inst.pickup[a]:
            # with the whole service at the pickup, the arrival is the end (as src/check.cpp)
            down = up + abs(inst.dropoff[a] - inst.pickup[a]) / inst.speed if inst.pick_share < 1 else pick + inst.work(a)
            tr[k].append((down, inst.dropoff[a]))
        if inst.pick_share < 1 and pick + inst.work(a) > tr[k][-1][0]:
            tr[k].append((pick + inst.work(a), inst.dropoff[a]))
        pos[k] = inst.dropoff[a]
        for c in range(inst.cranes):
            if c != k and after[c] != pos[c]:
                move(c, starts[c], after[c])
                pos[c] = after[c]
    return tr


def at(tr: list[tuple[float, float]], t: float) -> float:
    if t <= tr[0][0]:
        return tr[0][1]
    for (t0, x0), (t1, x1) in zip(tr, tr[1:]):
        if t <= t1:
            return x1 if t1 <= t0 else x0 + (x1 - x0) * (t - t0) / (t1 - t0)
    return tr[-1][1]
