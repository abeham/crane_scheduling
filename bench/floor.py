"""The best makespan a decoder rule can express at all: every sequence (every order that keeps
the precedences) times every crane assignment, decoded with bench/decode.py, for the small
sub-instances with a proven optimum.

    python bench/floor.py results/scale results/scale3 [--rule track] [--max-n 6] [--csv out.csv]

floor - optimum is what the rule's move model can't express (start order, straight moves at
full speed, the pick right after the deadhead, minimal pushes); crane_run's result - floor
is what its search misses.
"""
from __future__ import annotations

import argparse
import csv
import itertools
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import read_dat  # noqa: E402
from decode import decode  # noqa: E402


def orders(inst):
    """Every topological order of the activities."""
    def rec(done, seq):
        if len(seq) == inst.n:
            yield list(seq)
            return
        for a in range(inst.n):
            if a not in done and all(p in done for p in inst.preds[a]):
                done.add(a)
                seq.append(a)
                yield from rec(done, seq)
                seq.pop()
                done.remove(a)
    yield from rec(set(), [])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", type=Path, nargs="+")
    ap.add_argument("--rule", default="track")
    ap.add_argument("--max-n", type=int, default=6)
    ap.add_argument("--csv", type=Path)
    a = ap.parse_args()
    rows = []
    for d in a.dirs:
        for r in csv.DictReader(open(d / "scale.csv", newline="", encoding="utf-8")):
            if r["status"] != "OPTIMAL" or int(r["n"]) > a.max_n:
                continue
            inst = read_dat(d / "dat" / f"{r['name']}.dat")
            best, count = float("inf"), 0
            doms = [range(inst.lo[x], inst.hi[x] + 1) for x in range(inst.n)]
            for asg in itertools.product(*doms):
                for seq in orders(inst):
                    count += 1
                    best = min(best, decode(inst, seq, dict(enumerate(asg)), a.rule).makespan)
            opt = float(r["value"])
            rows.append(dict(name=r["name"], cranes=inst.cranes, n=inst.n, opt=opt, floor=round(best, 3), decodes=count))
            print(f"{r['name']}: optimum {opt:.2f}, floor {best:.2f} ({100 * (best / opt - 1):.1f} %), {count} decodes", flush=True)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    for C in sorted({r["cranes"] for r in rows}):
        rs = [r for r in rows if r["cranes"] == C]
        print(f"C={C} ({len(rs)}): floor above the optimum, mean {100 * st.mean(r['floor'] / r['opt'] - 1 for r in rs):.1f} %, "
              f"{sum(1 for r in rs if r['floor'] <= r['opt'] * 1.001)} within 0.1 %")
    return 0


if __name__ == "__main__":
    sys.exit(main())
