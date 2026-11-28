"""An event-based CP-SAT model of the crane problem. Every bound CP-SAT proves on it is a lower
bound on the makespan of the problem itself.

    python bench/cpsat.py <instance.dat> [--seconds 300] [--workers 8] [--hint plan.txt] [--ub X]
                          [--verify] [--csv out.csv]

The model. Each activity a has three events: its pick (the crane reaches the pickup), the end
of its service, and its end (the load is at the dropoff). With the start at time 0 that makes
3N + 1 events. At every event the model has the position of every crane. Its constraints:

  - every activity on one crane of its domain (cranedat.domain), at most one at a time per
    crane (no overlap of [pick, end]);
  - the assigned crane is at the pickup at the pick and at the service end, and at the
    dropoff at the end; it stays at the pickup at every event during the service;
  - end = pick + service + loaded travel; pick >= ready, pick >= end of every predecessor,
    end <= due;
  - at every event, neighbours keep the safety distance and every crane is in its range;
  - for every two events, no crane moves further than speed x the time between them.

The model is exact, which is easy to see the other way round. Take positions that satisfy
these constraints and join each crane's positions at consecutive events by straight lines.
Every crane then moves at most at speed, and the distance of two cranes is linear between
events, so a gap that holds at the events holds throughout. The loaded travel is a straight
move at full speed, because the speed limit between the service end and the end leaves no
other way. Empty runs, waits and pushes are whatever the positions say.

Times are in 1/100 s and positions in 1/100 of a unit. Durations are rounded down, and the
speed, safety and stationarity limits get the slack that rounding needs: the rounded times
and positions of any feasible plan satisfy the model. So the model is a slight relaxation, and
its bounds are valid. Its solutions may be infeasible by that slack, so the plans that count
are crane_run's; CP-SAT's value only shows how far its own search got.

--hint takes a crane_run plan as a solution hint: its assignment, picks, and every crane's
position at every event, read from the plan's trajectories (cranedat.trajectories).
--verify fixes the assignment and the picks to the plan, and the model must then be
feasible: a check of the model. --ub caps the makespan (e.g. the best known plan). --route
fixes the --hint plan's routing, the crane of every activity and every crane's order, and
leaves times and positions free: the best timing of that routing.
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
from cranedat import Inst, at, read_dat, read_plan, trajectories  # noqa: E402

S = 100  # time units per second
Q = 100  # position units per unit


def fl(x: float) -> int:
    return math.floor(x * S + 1e-9)


class Model:
    def __init__(self, inst: Inst, ub: float | None, lb: float, excess: float | None = 0.0):
        self.inst = inst
        n, C = inst.n, inst.cranes
        m = self.m = cp_model.CpModel()
        H = fl(ub) if ub else fl(max(inst.due))
        svc = fl(inst.service)
        dur = [fl(inst.work(a)) for a in range(n)]
        W = math.ceil(Q * inst.speed * 100 - 1e-9)       # speed in 1/10 units per 1/100 s, x 100*S/S
        tol = 1 + math.ceil(2 * Q * inst.speed / S)     # stationarity slack

        self.pick = [m.NewIntVar(fl(inst.ready[a]), H, f"pick{a}") for a in range(n)]
        # the end: the direct loaded move, or (--excess) up to `excess` later, or any later (None)
        if excess == 0:
            self.end = [self.pick[a] + dur[a] for a in range(n)]
        else:
            top = H if excess is None else fl(excess)
            self.size = [m.NewIntVar(dur[a], dur[a] + top, f"size{a}") for a in range(n)]
            self.end = [m.NewIntVar(0, H + top, f"end{a}") for a in range(n)]
            for a in range(n):
                m.Add(self.end[a] == self.pick[a] + self.size[a])
        # event times: 0, then pick, service end, end of each activity
        self.t = [m.NewConstant(0)]
        for a in range(n):
            self.t += [self.pick[a], self.pick[a] + svc, self.end[a]]
        E = len(self.t)
        self.pos = [[m.NewIntVar(Q * int(inst.minpos[c]), Q * int(inst.maxpos[c]), f"p{c}_{e}") for e in range(E)] for c in range(C)]
        for c in range(C):
            m.Add(self.pos[c][0] == Q * int(inst.init[c]))
        for e in range(E):
            for c in range(C - 1):
                m.Add(self.pos[c + 1][e] - self.pos[c][e] >= Q * int(inst.safety) - 1)

        for a in range(n):
            if inst.due[a] > 0:
                m.Add(self.end[a] <= fl(inst.due[a]))
            for p in inst.preds[a]:
                m.Add(self.pick[a] >= self.end[p])
        self.ms = m.NewIntVar(fl(lb), H, "makespan")
        m.AddMaxEquality(self.ms, self.end)

        self.x = {}
        ivs = {c: [] for c in range(C)}
        for a in range(n):
            ks = range(inst.lo[a], inst.hi[a] + 1)
            for k in ks:
                xa = self.x[a, k] = m.NewBoolVar(f"x{a}_{k}")
                if excess == 0:
                    ivs[k].append(m.NewOptionalFixedSizeIntervalVar(self.pick[a], dur[a], xa, f"iv{a}_{k}"))
                else:
                    ivs[k].append(m.NewOptionalIntervalVar(self.pick[a], self.size[a], self.end[a], xa, f"iv{a}_{k}"))
                e0 = 1 + 3 * a
                m.Add(self.pos[k][e0] == Q * int(inst.pickup[a])).OnlyEnforceIf(xa)
                m.Add(self.pos[k][e0 + 1] == Q * int(inst.pickup[a])).OnlyEnforceIf(xa)
                m.Add(self.pos[k][e0 + 2] == Q * int(inst.dropoff[a])).OnlyEnforceIf(xa)
            m.AddExactlyOne(self.x[a, k] for k in ks)
        for c in range(C):
            m.AddNoOverlap(ivs[c])

        # stays at the pickup during the service: events of other activities inside it
        for a in range(n):
            ps, pe = self.pick[a], self.pick[a] + svc
            for e in range(E):
                if 1 + 3 * a <= e <= 3 + 3 * a:
                    continue
                after = m.NewBoolVar("")
                before = m.NewBoolVar("")
                m.Add(self.t[e] >= ps).OnlyEnforceIf(after)
                m.Add(self.t[e] < ps).OnlyEnforceIf(after.Not())
                m.Add(self.t[e] <= pe).OnlyEnforceIf(before)
                m.Add(self.t[e] > pe).OnlyEnforceIf(before.Not())
                for k in range(inst.lo[a], inst.hi[a] + 1):
                    en = [self.x[a, k], after, before]
                    m.Add(self.pos[k][e] <= Q * int(inst.pickup[a]) + tol).OnlyEnforceIf(en)
                    m.Add(self.pos[k][e] >= Q * int(inst.pickup[a]) - tol).OnlyEnforceIf(en)

        # speed: 100 S |dpos| <= W (|dt| + 2) + 100 S, for every two events
        for e in range(E):
            for f in range(e + 1, E):
                dt = m.NewIntVar(0, H, "")
                m.AddAbsEquality(dt, self.t[f] - self.t[e])
                for c in range(C):
                    d = self.pos[c][f] - self.pos[c][e]
                    m.Add(100 * S * d <= W * dt + 2 * W + 100 * S)
                    m.Add(-100 * S * d <= W * dt + 2 * W + 100 * S)
        m.Minimize(self.ms)
        self.E = E

    def fix_routing(self, plan) -> None:
        """Fix the plan's routing, each activity's crane and each crane's order of activities, and
        leave the times and positions free."""
        inst, m = self.inst, self.m
        on = {st[0]: st[1] for st in plan}
        for a in range(inst.n):
            for k in range(inst.lo[a], inst.hi[a] + 1):
                m.Add(self.x[a, k] == (1 if on[a] == k else 0))
        for k in range(inst.cranes):
            mine = sorted((st[3], st[0]) for st in plan if st[1] == k)
            for (_, a), (_, b) in zip(mine, mine[1:]):
                m.Add(self.pick[b] >= self.pick[a] + fl(inst.work(a)))

    def use_plan(self, plan, fix: bool) -> None:
        inst, m = self.inst, self.m
        tr = trajectories(inst, plan)
        on = {a: k for a, k, *_ in plan}
        pk = {st[0]: st[3] for st in plan}
        times = [0.0]
        for a in range(inst.n):
            p = pk[a]
            times += [p, p + inst.service, p + inst.work(a)]
        for a in range(inst.n):
            for k in range(inst.lo[a], inst.hi[a] + 1):
                v = 1 if on[a] == k else 0
                m.Add(self.x[a, k] == v) if fix else m.AddHint(self.x[a, k], v)
            m.Add(self.pick[a] == fl(pk[a])) if fix else m.AddHint(self.pick[a], fl(pk[a]))
        for c in range(inst.cranes):
            for e in range(1, self.E):
                m.AddHint(self.pos[c][e], round(Q * at(tr[c], times[e])))


def write_traj(path: Path, inst: Inst, mod: Model, sol: cp_model.CpSolver) -> None:
    """One line per event, in time order: time, then every crane's position; then one line per
    activity: 'a' activity crane pick."""
    rows = sorted((sol.Value(t) / S, [sol.Value(mod.pos[c][e]) / Q for c in range(inst.cranes)]) for e, t in enumerate(mod.t))
    with open(path, "w") as f:
        for t, ps in rows:
            print(f"{t:.2f} " + " ".join(f"{x:.2f}" for x in ps), file=f)
        for a in range(inst.n):
            k = next(k for k in range(inst.lo[a], inst.hi[a] + 1) if sol.Value(mod.x[a, k]))
            print(f"a {a} {k} {sol.Value(mod.pick[a]) / S:.2f}", file=f)


def read_traj(path: Path):
    ev, acts = [], []
    for line in Path(path).read_text().splitlines():
        t = line.split()
        if t[0] == "a":
            acts.append((int(t[1]), int(t[2]), float(t[3])))
        else:
            ev.append((float(t[0]), [float(x) for x in t[1:]]))
    return ev, acts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("instance", type=Path)
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--hint", type=Path)
    ap.add_argument("--ub", type=float)
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--route", action="store_true", help="fix the --hint plan's routing (crane and order per crane), free the times")
    ap.add_argument("--csv", type=Path)
    ap.add_argument("--excess", type=float, default=0.0,
                    help="the loaded move may end this much later than the direct one (-1: any later); "
                         "a measurement of option A/B (docs/extended-model.md); no --traj check then")
    ap.add_argument("--traj", type=Path, help="write the solution's trajectories (and check them, bench/trajcheck.py)")
    a = ap.parse_args()
    inst = read_dat(a.instance)
    lb = bounds(inst)["best"]
    t0 = time.time()
    mod = Model(inst, a.ub, lb, None if a.excess < 0 else a.excess)
    if a.hint:
        plan = read_plan(a.hint)
        if a.route:
            mod.fix_routing(plan)
        mod.use_plan(plan, a.verify)
    sol = cp_model.CpSolver()
    sol.parameters.max_time_in_seconds = a.seconds
    sol.parameters.num_workers = a.workers
    st = sol.Solve(mod.m)
    name = sol.StatusName(st)
    found = st in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    bound = math.floor(sol.BestObjectiveBound()) / S if st != cp_model.INFEASIBLE else float("nan")
    value = sol.ObjectiveValue() / S if found else float("nan")
    used = time.time() - t0
    print(f"{inst.name}: n {inst.n} C {inst.cranes} events {mod.E} status {name} value {value:.2f} "
          f"bound {bound:.2f} analytic {lb:.2f} time {used:.1f}s", flush=True)
    verdict = ""
    if a.traj and found and a.excess == 0:
        write_traj(a.traj, inst, mod, sol)
        from trajcheck import check
        errs = check(inst, *read_traj(a.traj))
        verdict = "ok" if not errs else f"{len(errs)} errors"
        print(f"trajectory check: {verdict}")
        for e in errs[:10]:
            print("  " + e)
    if a.verify and not found:
        print("verify: the plan is not feasible in the model", file=sys.stderr)
        return 2
    if a.csv:
        new = not a.csv.exists()
        with open(a.csv, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["name", "n", "cranes", "status", "value", "bound", "analytic", "ub", "seconds", "workers", "check"])
            w.writerow([inst.name, inst.n, inst.cranes, name, value, bound, round(lb, 3), a.ub or "", round(used, 1), a.workers, verdict])
    return 0


if __name__ == "__main__":
    sys.exit(main())
