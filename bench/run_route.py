"""The best timing of a fixed routing: bench/cpsat.py --route on the entry decoder's best plan
of every sub-instance with a proven optimum.

    python bench/run_route.py results/scale results/scale3 [--seconds 300] [--workers 2] [--jobs 4]

Writes <dir>/route.csv (cpsat.py's columns). The routing is each activity's crane and each
crane's order of activities, as in <dir>/plans/<name>_entry.plan.
"""
from __future__ import annotations

import argparse
import csv
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", type=Path, nargs="+")
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    tasks = []
    for d in a.dirs:
        out = d / "route.csv"
        out.unlink(missing_ok=True)
        for r in csv.DictReader(open(d / "scale.csv", newline="", encoding="utf-8")):
            plan = d / "plans" / f"{r['name']}_entry.plan"
            if r["status"] == "OPTIMAL" and plan.exists():
                tasks.append((d / "dat" / f"{r['name']}.dat", plan, out))

    def one(t):
        dat, plan, out = t
        p = subprocess.run([sys.executable, str(ROOT / "bench/cpsat.py"), str(dat), "--hint", str(plan), "--route",
                            "--seconds", str(a.seconds), "--workers", str(a.workers), "--csv", str(out),
                            "--traj", str(plan.with_suffix(".route.traj"))], capture_output=True, text=True)
        return p.stdout.strip().replace("\n", " | ")

    with ThreadPoolExecutor(max_workers=a.jobs) as ex:
        for line in ex.map(one, tasks):
            print(line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
