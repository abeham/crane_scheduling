"""Lower bounds on the makespan of a crane instance, valid for the problem itself (not only for
the decoder of src/model.cpp), and a table of them for the benchmark.

    python bench/bounds.py [--manifest instances/manifest.csv] [--extra FILE.dat ...] [--out instances/bounds.csv]

Every bound below holds for every feasible plan. The makespan is when the last crane stops, and
every crane starts at time 0, so a crane's busy time is at most the makespan.

  chain    the longest chain of ready time, the empty run from the nearest allowed crane's
           start to the first pickup, and work (service + loaded travel) along the precedences.
  trivial  the bound of the generator's manifest: max(chain without the empty run, work / C).
  cranes   for every run K of neighbouring cranes: the activities that only cranes of K can do
           (their domain, cranedat.domain) need their work plus their empty runs from K's cranes,
           spread over |K| cranes. Each activity's empty run comes from the dropoff of another
           activity or from a crane's start, and each of those is used at most once: the least
           total over all such choices is an assignment problem. A predecessor's dropoff
           counts only if the two can share a crane and it isn't a successor in the precedences.
           With ready times: the activities released at or after r need r + their work / |K|.
  rail     cranes keep the safety distance s between neighbours, so a stretch of rail of
           width w holds at most floor(w / s) + 1 cranes at a time (and no more than the
           cranes whose range reaches it). The crane-time the stretch needs is every service
           at a pickup inside it plus the loaded travel through it, so the makespan is at least
           that over the number of cranes it can hold. Also with ready times as above.
"""
from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import Inst, read_dat  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BIG = 1e12


def topo(inst: Inst) -> list[int]:
    indeg = [len(p) for p in inst.preds]
    succ: list[list[int]] = [[] for _ in range(inst.n)]
    for a, ps in enumerate(inst.preds):
        for p in ps:
            succ[p].append(a)
    out = [a for a in range(inst.n) if indeg[a] == 0]
    for a in out:
        for b in succ[a]:
            indeg[b] -= 1
            if indeg[b] == 0:
                out.append(b)
    return out


def descendants(inst: Inst) -> list[set[int]]:
    succ: list[list[int]] = [[] for _ in range(inst.n)]
    for a, ps in enumerate(inst.preds):
        for p in ps:
            succ[p].append(a)
    desc = [set() for _ in range(inst.n)]
    for a in reversed(topo(inst)):
        for b in succ[a]:
            desc[a].add(b)
            desc[a] |= desc[b]
    return desc


def chain(inst: Inst, deadhead: bool) -> float:
    fin = [0.0] * inst.n
    for a in topo(inst):
        start = max([inst.ready[a]] + [fin[q] for q in inst.preds[a]])
        if deadhead:
            start = max(start, min(abs(inst.init[k] - inst.pickup[a]) for k in range(inst.lo[a], inst.hi[a] + 1)) / inst.speed)
        fin[a] = start + inst.work(a)
    return max(fin)


def thresholds(inst: Inst, acts: list[int], most: int = 12) -> list[float]:
    rs = sorted({inst.ready[a] for a in acts})
    if len(rs) <= most:
        return rs
    return [rs[int(round(q * (len(rs) - 1) / (most - 1)))] for q in range(most)]


def cranes_bound(inst: Inst) -> float:
    desc = descendants(inst)
    v, best = inst.speed, 0.0
    for i in range(inst.cranes):
        for j in range(i, inst.cranes):
            K = j - i + 1
            acts = [a for a in range(inst.n) if inst.lo[a] >= i and inst.hi[a] <= j]
            if not acts:
                continue
            # empty runs: rows = acts, columns = dropoffs of every activity, then the starts of K
            cols = [("d", b) for b in range(inst.n) if inst.lo[b] <= j and inst.hi[b] >= i] + [("s", k) for k in range(i, j + 1)]
            cost = np.full((len(acts), len(cols)), BIG)
            for r, a in enumerate(acts):
                P = inst.pickup[a]
                for col, (kind, x) in enumerate(cols):
                    if kind == "s":
                        if inst.lo[a] <= x <= inst.hi[a]:
                            cost[r, col] = abs(inst.init[x] - P) / v
                    elif x != a and x not in desc[a] and inst.lo[x] <= inst.hi[a] and inst.lo[a] <= inst.hi[x]:
                        cost[r, col] = abs(inst.dropoff[x] - P) / v
            rows, cs = linear_sum_assignment(cost)
            dh = float(cost[rows, cs].sum())
            if dh >= BIG:
                raise RuntimeError(f"{inst.name}: no empty-run assignment for cranes {i}..{j}")
            work = sum(inst.work(a) for a in acts)
            best = max(best, (work + dh) / K)
            for r0 in thresholds(inst, acts):
                if r0 > 0:
                    best = max(best, r0 + sum(inst.work(a) for a in acts if inst.ready[a] >= r0) / K)
    return best


def rail_bound(inst: Inst) -> float:
    P = np.array(inst.pickup)
    lo = np.minimum(P, np.array(inst.dropoff))
    hi = np.maximum(P, np.array(inst.dropoff))
    R = np.array(inst.ready)
    X = np.unique(np.concatenate([lo, hi]))
    mn, mx = np.array(inst.minpos), np.array(inst.maxpos)
    best = 0.0
    for r0 in [0.0] + [r for r in thresholds(inst, list(range(inst.n))) if r > 0]:
        sel = R >= r0
        if not sel.any():
            continue
        Ps, ls, hs = P[sel], lo[sel], hi[sel]
        for x in X:
            ys = X[X >= x]                                                     # right ends
            w = ys - x
            fit = np.floor(w / inst.safety + 1e-9) + 1
            reach = ((mn[None, :] <= ys[:, None]) & (mx[None, :] >= x)).sum(axis=1)
            cap = np.minimum(fit, reach)
            serve = inst.service * ((Ps[None, :] >= x) & (Ps[None, :] <= ys[:, None])).sum(axis=1)
            through = np.clip(np.minimum(hs[None, :], ys[:, None]) - np.maximum(ls[None, :], x), 0, None).sum(axis=1) / inst.speed
            occ = serve + through
            ok = cap > 0
            if ok.any():
                best = max(best, r0 + float((occ[ok] / cap[ok]).max()))
    return best


def bounds(inst: Inst) -> dict[str, float]:
    work = sum(inst.work(a) for a in range(inst.n))
    b = {"trivial": max(chain(inst, False), work / inst.cranes), "chain": chain(inst, True),
         "cranes": cranes_bound(inst), "rail": rail_bound(inst)}
    b["best"] = max(b.values())
    return b


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, default=ROOT / "instances/manifest.csv")
    ap.add_argument("--extra", type=Path, nargs="*", default=[])
    ap.add_argument("--out", type=Path, default=ROOT / "instances/bounds.csv")
    a = ap.parse_args()
    files = []
    with open(a.manifest, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            files.append((r["name"], r["family"], a.manifest.parent / r["file"]))
    files += [(x.stem, "extra", x) for x in a.extra]
    rows = []
    for name, fam, path in files:
        b = bounds(read_dat(path))
        rows.append({"name": name, "family": fam, **{k: round(v, 3) for k, v in b.items()}})
        print(f"{name:32s} " + "  ".join(f"{k} {v:9.1f}" for k, v in b.items()), flush=True)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"-> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
