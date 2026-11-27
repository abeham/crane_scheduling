"""Run bench/cpsat.py on the small benchmark instances, hinted with the best crane_run plan.

    python bench/run_cpsat.py --results results/work2M [--max-n 50] [--max-cranes 3]
                              [--seconds 300] [--workers 4] [--jobs 2] [--extra FILE.dat ...]
                              [--out results/cpsat]

For each instance the best seed's plan from <results>/plans is the hint and its makespan the
cap. Writes <out>/cpsat.csv (one row per instance) and <out>/<name>.traj, CP-SAT's schedule;
cpsat.py checks each with bench/trajcheck.py and the log says whether it passed.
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
    ap.add_argument("--manifest", type=Path, default=ROOT / "instances/manifest.csv")
    ap.add_argument("--results", type=Path, required=True)
    ap.add_argument("--max-n", type=int, default=50)
    ap.add_argument("--max-cranes", type=int, default=3)
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--extra", type=Path, nargs="*", default=[])
    ap.add_argument("--out", type=Path, default=ROOT / "results/cpsat")
    a = ap.parse_args()
    best: dict[str, tuple[float, int]] = {}
    with open(a.results / "results.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["check"] == "ok" and r["makespan"]:
                ms = float(r["makespan"])
                if r["name"] not in best or ms < best[r["name"]][0]:
                    best[r["name"]] = (ms, int(r["seed"]))
    insts = []
    with open(a.manifest, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if int(r["n"]) <= a.max_n and int(r["cranes"]) <= a.max_cranes:
                insts.append((r["name"], a.manifest.parent / r["file"]))
    insts += [(x.stem, x) for x in a.extra]
    a.out.mkdir(parents=True, exist_ok=True)
    out_csv = a.out / "cpsat.csv"
    with open(out_csv, "w", newline="", encoding="utf-8") as f:   # the header, before the runs append
        csv.writer(f).writerow(["name", "n", "cranes", "status", "value", "bound", "analytic", "ub", "seconds", "workers", "check"])

    def one(item):
        name, path = item
        ms, seed = best[name]
        cmd = [sys.executable, str(ROOT / "bench/cpsat.py"), str(path), "--seconds", str(a.seconds),
               "--workers", str(a.workers), "--hint", str(a.results / "plans" / f"{name}_seed{seed}.plan"),
               "--ub", str(ms + 0.01), "--traj", str(a.out / f"{name}.traj"), "--csv", str(out_csv)]
        p = subprocess.run(cmd, capture_output=True, text=True)
        return name, ms, p.stdout.strip() + (("\n" + p.stderr.strip()[-300:]) if p.returncode else "")

    print(f"{len(insts)} instances, {a.jobs} at a time, {a.seconds} s x {a.workers} workers -> {a.out}", flush=True)
    with ThreadPoolExecutor(max_workers=a.jobs) as ex:
        for name, ms, text in ex.map(one, insts):
            print(f"{name} (crane_run best {ms}):\n  " + text.replace("\n", "\n  "), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
