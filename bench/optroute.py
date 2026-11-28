"""Can the decoder express the optimum? For every sub-instance with a proven optimum, give the
decoder the optimal schedule's routing (each activity's crane from CP-SAT's .traj) and look
for the best sequence for it.

    python bench/optroute.py results/scale results/scale3 [--rule track] [--budget 4000] [--csv out.csv]

pick   the activities in the order of their picks in the optimal schedule
seq    the best of a local search over the sequence only (moves keep the precedences; the
       cranes stay the optimum's), from the pick order; simulated annealing, seeds 1-3
seq is only an upper bound on the best the rule can do with those cranes: the search is not
exhaustive, and the optimum's cranes are those of one optimal schedule. bench/floor.py gives
the exact floor (every sequence, every assignment) for the small sub-instances.
"""
from __future__ import annotations

import argparse
import csv
import random
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import read_dat  # noqa: E402
from decode import decode  # noqa: E402


def read_acts(path: Path) -> list[tuple[int, int, float]]:
    out = []
    for line in path.read_text().splitlines():
        t = line.split()
        if t and t[0] == "a":
            out.append((int(t[1]), int(t[2]), float(t[3])))
    return out


def seq_search(inst, seq, asg, rule, budget, seed):
    rng = random.Random(seed)
    cur = best = decode(inst, seq, asg, rule).makespan
    temp = 0.02 * cur
    for it in range(budget):
        s2 = list(seq)
        a = rng.choice(s2)
        i = s2.index(a)
        s2.pop(i)
        lo = max([s2.index(p) + 1 for p in inst.preds[a]], default=0)
        hi = min([j for j, b in enumerate(s2) if a in inst.preds[b]], default=len(s2))
        s2.insert(rng.randint(lo, hi), a)
        v = decode(inst, s2, asg, rule).makespan
        t = temp * (1 - it / budget) + 1e-9
        if v <= cur or rng.random() < pow(2.718, (cur - v) / t):
            seq, cur = s2, v
            best = min(best, v)
    return best


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", type=Path, nargs="+")
    ap.add_argument("--rule", default="track")
    ap.add_argument("--budget", type=int, default=4000)
    ap.add_argument("--csv", type=Path)
    a = ap.parse_args()
    rows = []
    for d in a.dirs:
        for r in csv.DictReader(open(d / "scale.csv", newline="", encoding="utf-8")):
            if r["status"] != "OPTIMAL":
                continue
            n = r["name"]
            inst = read_dat(d / "dat" / f"{n}.dat")
            acts = read_acts(d / f"{n}.traj")
            asg = {x: k for x, k, _ in acts}
            seq = [x for x, _, _ in sorted(acts, key=lambda t: t[2])]
            opt = float(r["value"])
            pick = decode(inst, seq, asg, a.rule).makespan
            best = min(seq_search(inst, seq, asg, a.rule, a.budget, s) for s in (1, 2, 3))
            rows.append(dict(name=n, cranes=inst.cranes, n=inst.n, opt=opt, pick=pick, seq=best))
            print(f"{n}: optimum {opt:.1f}, pick order {100 * (pick / opt - 1):.1f} %, best sequence {100 * (best / opt - 1):.1f} %", flush=True)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    for C in sorted({r["cranes"] for r in rows}):
        rs = [r for r in rows if r["cranes"] == C]
        at = sum(1 for r in rs if r["seq"] <= r["opt"] * 1.001)
        print(f"C={C} ({len(rs)}): pick order {100 * st.mean(r['pick'] / r['opt'] - 1 for r in rs):.1f} %, "
              f"best sequence {100 * st.mean(r['seq'] / r['opt'] - 1 for r in rs):.1f} %, {at} within 0.1 % of the optimum")
    return 0


if __name__ == "__main__":
    sys.exit(main())
