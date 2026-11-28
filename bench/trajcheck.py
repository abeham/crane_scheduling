"""Check a schedule given as crane trajectories against the problem's rules, independently of
the model that made it.

A schedule is a list of rows (time, position of every crane), sorted by time, with every crane
moving in a straight line between consecutive rows, plus per activity its crane and pick
time. Checked, with a tolerance of the rounding the trajectories were written with (0.01 s,
0.01 of a unit) and the slack of bench/cpsat.py (0.05 of a unit):

  - the cranes start at their initial positions at time 0;
  - no crane moves faster than the speed; neighbours keep the safety distance and every crane
    stays in its range (both exact at the rows, as distances are linear between them);
  - every activity once: its crane is at the pickup from the pick through its share of the
    service (inst.pick_share), carries the load straight to the dropoff at full speed, and is
    there through the rest of the service; at most one activity per crane at
    a time; pick >= ready, pick >= end of each predecessor, end <= due.
"""
from __future__ import annotations

from cranedat import Inst

TT, TX = 0.011, 0.051


def check(inst: Inst, rows: list[tuple[float, list[float]]], acts: list[tuple[int, int, float]]) -> list[str]:
    err: list[str] = []
    C, v, s = inst.cranes, inst.speed, inst.safety
    tol = TX + v * 2 * TT

    def at(c: int, t: float) -> float:
        if t <= rows[0][0]:
            return rows[0][1][c]
        for (t0, p0), (t1, p1) in zip(rows, rows[1:]):
            if t <= t1:
                return p1[c] if t1 <= t0 else p0[c] + (p1[c] - p0[c]) * (t - t0) / (t1 - t0)
        return rows[-1][1][c]

    if abs(rows[0][0]) > TT or any(abs(rows[0][1][c] - inst.init[c]) > TX for c in range(C)):
        err.append("the cranes don't start at their initial positions at time 0")
    for (t0, p0), (t1, p1) in zip(rows, rows[1:]):
        for c in range(C):
            if abs(p1[c] - p0[c]) > v * (t1 - t0) + tol:
                err.append(f"crane {c} moves {abs(p1[c] - p0[c]):.2f} in {t1 - t0:.2f} s from {t0:.2f}")
    for t, p in rows:
        for c in range(C):
            if p[c] < inst.minpos[c] - TX or p[c] > inst.maxpos[c] + TX:
                err.append(f"crane {c} at {p[c]} outside its range at {t:.2f}")
            if c + 1 < C and p[c + 1] - p[c] < s - 2 * TX:
                err.append(f"cranes {c}, {c + 1} only {p[c + 1] - p[c]:.2f} apart at {t:.2f}")

    seen = sorted(a for a, _, _ in acts)
    if seen != list(range(inst.n)):
        err.append("not every activity exactly once")
    pick = {a: p for a, _, p in acts}
    end = {a: p + inst.work(a) for a, _, p in acts}
    for a, k, p in acts:
        P, D = inst.pickup[a], inst.dropoff[a]
        e0 = p + inst.pick_share * inst.service              # the pickup service ends
        e1 = end[a] - (1 - inst.pick_share) * inst.service   # the dropoff service starts
        ts = [p, e0] + [t for t, _ in rows if p < t < e0]
        if any(abs(at(k, t) - P) > tol for t in ts):
            err.append(f"activity {a}: crane {k} leaves the pickup during the service")
        ts = [e1, end[a]] + [t for t, _ in rows if e1 < t < end[a]]
        if inst.pick_share < 1 and any(abs(at(k, t) - D) > tol for t in ts):
            err.append(f"activity {a}: crane {k} leaves the dropoff during the service")
        for t in [e0, e1] + [t for t, _ in rows if e0 < t < e1]:
            want = P + (D - P) * (t - e0) / max(1e-9, e1 - e0)
            if abs(at(k, t) - want) > tol:
                err.append(f"activity {a}: crane {k} not on the straight loaded move at {t:.2f}")
                break
        if p < inst.ready[a] - TT:
            err.append(f"activity {a} picked before its ready time")
        if inst.due[a] > 0 and end[a] > inst.due[a] + TT:
            err.append(f"activity {a} ends after its due date")
        for q in inst.preds[a]:
            if p < end[q] - TT:
                err.append(f"activity {a} picked before predecessor {q} ends")
    by: dict[int, list[int]] = {}
    for a, k, _ in acts:
        by.setdefault(k, []).append(a)
    for k, xs in by.items():
        xs.sort(key=lambda a: pick[a])
        for a, b in zip(xs, xs[1:]):
            if pick[b] < end[a] - TT:
                err.append(f"crane {k}: activities {a} and {b} overlap")
    return err
