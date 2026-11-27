"""Split the entry decoder's loss to the proven optimum into its causes, per sub-instance:

    entry -> exact   the compression of the history into the scan's state (bench/decode.py's
                     exact rule on the same routing; an upper bound on what exact can do)
    exact -> R       the rules exact still keeps: start order, earliest starts, minimal pushes
    R -> optimum     the routing (crane and order per crane) the search settled on

R is the best timing of the entry plan's routing (bench/run_route.py). With --search, exact
and entry also get a local search from that plan (same budget for both), so the routing can
change.

    python bench/split.py results/scale results/scale3 [--search N]
"""
from __future__ import annotations

import argparse
import csv
import random
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import read_dat, read_plan  # noqa: E402
from decode import decode  # noqa: E402


def neighbours(inst, seq, asg, rng):
    """A random valid change: move one activity in the sequence, or give it another crane."""
    seq, asg = list(seq), dict(asg)
    a = rng.choice(seq)
    if rng.random() < 0.5 and inst.hi[a] > inst.lo[a]:
        asg[a] = rng.choice([k for k in range(inst.lo[a], inst.hi[a] + 1) if k != asg[a]])
        return seq, asg
    i = seq.index(a)
    seq.pop(i)
    lo = max([seq.index(p) + 1 for p in inst.preds[a]], default=0)
    hi = min([j for j, b in enumerate(seq) if a in inst.preds[b]], default=len(seq))
    seq.insert(rng.randint(lo, hi), a)
    return seq, asg


def search(inst, seq, asg, rule, budget, seed=1):
    rng = random.Random(seed)
    cur = best = decode(inst, seq, asg, rule).makespan
    bs = (seq, asg)
    temp = 0.02 * cur
    for it in range(budget):
        s2, a2 = neighbours(inst, seq, asg, rng)
        v = decode(inst, s2, a2, rule).makespan
        t = temp * (1 - it / budget) + 1e-9
        if v <= cur or rng.random() < pow(2.718, (cur - v) / t):
            seq, asg, cur = s2, a2, v
            if v < best - 1e-9:
                best, bs = v, (s2, a2)
    return best, bs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", type=Path, nargs="+")
    ap.add_argument("--search", type=int, default=0)
    ap.add_argument("--csv", type=Path)
    a = ap.parse_args()
    rows = []
    for d in a.dirs:
        route = {r["name"]: float(r["value"]) for r in csv.DictReader(open(d / "route.csv", newline="", encoding="utf-8"))}
        for r in csv.DictReader(open(d / "scale.csv", newline="", encoding="utf-8")):
            n = r["name"]
            if r["status"] != "OPTIMAL" or n not in route:
                continue
            inst = read_dat(d / "dat" / f"{n}.dat")
            steps = read_plan(d / "plans" / f"{n}_entry.plan")
            seq, asg = [s[0] for s in steps], {s[0]: s[1] for s in steps}
            row = dict(name=n, cranes=inst.cranes, n=inst.n, opt=float(r["value"]), R=route[n],
                       entry=decode(inst, seq, asg, "entry").makespan, exact=decode(inst, seq, asg, "exact").makespan)
            if a.search:
                row["entry_s"] = search(inst, seq, asg, "entry", a.search)[0]
                row["exact_s"] = search(inst, seq, asg, "exact", a.search)[0]
            rows.append(row)
            print(n, {k: round(v, 1) for k, v in row.items() if isinstance(v, float)}, flush=True)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    for C in sorted({r["cranes"] for r in rows}):
        rs = [r for r in rows if r["cranes"] == C]
        def m(x, y):
            return 100 * st.mean(r[y] / r[x] - 1 for r in rs)
        print(f"C={C} ({len(rs)}): entry over optimum {m('opt', 'entry'):.1f} % = "
              f"compression {100 * st.mean(r['entry'] / r['exact'] - 1 for r in rs):.1f} % x "
              f"kept rules {100 * st.mean(r['exact'] / r['R'] - 1 for r in rs):.1f} % x "
              f"routing {100 * st.mean(r['R'] / r['opt'] - 1 for r in rs):.1f} %")
        if a.search:
            print(f"      with search: entry over optimum {m('opt', 'entry_s'):.1f} %, exact over optimum {m('opt', 'exact_s'):.1f} %")
    return 0


if __name__ == "__main__":
    sys.exit(main())
