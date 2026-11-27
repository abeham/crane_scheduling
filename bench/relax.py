"""A lower bound from the crane problem without interference, solved with CP-SAT.

    python bench/relax.py <instance.dat> [--seconds 60] [--workers 8] [--csv out.csv]

Drop the safety distance, so cranes may pass each other, and what is left is an assignment and
sequencing problem: every activity on one crane of its domain (cranedat.domain, a property of
the problem itself), each crane does its activities one after another, and between two of them
it travels empty from the first one's dropoff to the next one's pickup. The first activity of a
crane starts no earlier than the empty run from its initial position. Ready times, predecessors
and due dates stay. Every schedule of the real problem is a schedule of this one, so its
optimum, and every bound CP-SAT proves on it, is a lower bound on the real makespan.

Each crane's sequence is a circuit over a depot and the activities (AddCircuit); an activity
the crane doesn't do takes its self-loop. A linear cut per crane, makespan >= the sum of the
work and the incoming empty runs on its circuit, gives the search a usable bound. Times are in 1/100 s and rounded down, which keeps
the relaxation valid. The makespan starts at bench/bounds.py's bound, so the value and bound
reported are those of the relaxation or the analytic bound, whichever is higher; both are valid.
"""
from __future__ import annotations

import argparse
import csv
import math
import sys
import time
from pathlib import Path

from ortools.sat.python import cp_model

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bounds import bounds  # noqa: E402
from cranedat import Inst, read_dat  # noqa: E402

S = 100


def fl(x: float) -> int:
    return math.floor(x * S + 1e-9)


def solve(inst: Inst, seconds: float, workers: int, lb: float = 0.0) -> tuple[str, float, float]:
    """(status, value, bound) in seconds; value is nan when no solution was found."""
    n, C, v = inst.n, inst.cranes, inst.speed
    m = cp_model.CpModel()
    dur = [fl(inst.work(a)) for a in range(n)]
    H = sum(dur) + sum(fl(inst.length / v) for _ in range(n)) + fl(max(inst.ready))
    if any(d > 0 for d in inst.due):
        H = min(H, fl(max(inst.due)))
    pick = [m.NewIntVar(fl(inst.ready[a]), H, f"pick{a}") for a in range(n)]
    for a in range(n):
        if inst.due[a] > 0:
            m.Add(pick[a] + dur[a] <= fl(inst.due[a]))
        for p in inst.preds[a]:
            m.Add(pick[a] >= pick[p] + dur[p])
    x, loads = {}, []
    for a in range(n):
        for k in range(inst.lo[a], inst.hi[a] + 1):
            x[a, k] = m.NewBoolVar(f"x{a}_{k}")
        m.AddExactlyOne(x[a, k] for k in range(inst.lo[a], inst.hi[a] + 1))
    for k in range(C):
        mine = [a for a in range(n) if (a, k) in x]
        arcs, ivs, load = [], [], []                  # load: (literal, time) of the crane's arcs
        used = m.NewBoolVar(f"used{k}")
        arcs.append((0, 0, used.Not()))
        for a in mine:
            arcs.append((a + 1, a + 1, x[a, k].Not()))
            ivs.append(m.NewOptionalFixedSizeIntervalVar(pick[a], dur[a], x[a, k], ""))
            m.AddImplication(x[a, k], used)
            s0 = m.NewBoolVar("")
            arcs.append((0, a + 1, s0))
            load.append((s0, dur[a] + fl(abs(inst.init[k] - inst.pickup[a]) / v)))
            m.Add(pick[a] >= fl(abs(inst.init[k] - inst.pickup[a]) / v)).OnlyEnforceIf(s0)
            arcs.append((a + 1, 0, m.NewBoolVar("")))
            for b in mine:
                if a == b or b in inst.preds[a]:   # b ends before a starts: no arc a -> b
                    continue
                l = m.NewBoolVar("")
                arcs.append((a + 1, b + 1, l))
                load.append((l, dur[b] + fl(abs(inst.dropoff[a] - inst.pickup[b]) / v)))
                m.Add(pick[b] >= pick[a] + dur[a] + fl(abs(inst.dropoff[a] - inst.pickup[b]) / v)).OnlyEnforceIf(l)
        m.AddCircuit(arcs)
        m.AddNoOverlap(ivs)
        loads.append(load)
    ms = m.NewIntVar(fl(lb), H, "makespan")
    for load in loads:   # a crane's last end >= its empty runs plus its work
        m.Add(ms >= sum(t * l for l, t in load))
    m.AddMaxEquality(ms, [pick[a] + dur[a] for a in range(n)])
    m.Minimize(ms)
    sol = cp_model.CpSolver()
    sol.parameters.max_time_in_seconds = seconds
    sol.parameters.num_workers = workers
    st = sol.Solve(m)
    found = st in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    bound = math.floor(sol.BestObjectiveBound() + 1e-9) / S if st != cp_model.INFEASIBLE else float("nan")
    return sol.StatusName(st), (sol.ObjectiveValue() / S if found else float("nan")), bound


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("instance", type=Path, nargs="+")
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--csv", type=Path)
    a = ap.parse_args()
    for path in a.instance:
        inst = read_dat(path)
        lb = bounds(inst)["best"]
        t0 = time.time()
        status, value, bound = solve(inst, a.seconds, a.workers, lb)
        used = time.time() - t0
        print(f"{inst.name}: n {inst.n} C {inst.cranes} status {status} value {value:.2f} bound {bound:.2f} "
              f"analytic {lb:.2f} time {used:.1f}s", flush=True)
        if a.csv:
            new = not a.csv.exists()
            with open(a.csv, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["name", "n", "cranes", "status", "value", "bound", "analytic", "seconds", "workers"])
                w.writerow([inst.name, inst.n, inst.cranes, status, value, bound, round(lb, 3), round(used, 1), a.workers])
    return 0


if __name__ == "__main__":
    sys.exit(main())
