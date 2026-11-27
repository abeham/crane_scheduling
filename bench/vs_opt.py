"""crane_run against proven optima: every sub-instance of bench/scale.py that CP-SAT solved to
optimality, with both decoders and the benchmark budget.

    python bench/vs_opt.py [--scale results/scale] [--seeds 1 2 3] [--work 2000000] [--threads 4]
                           [--out results/scale/vs_opt.csv]

Writes one row per run (name, cranes, decoder, seed, makespan, check, optimum) and prints the
mean loss to the optimum per decoder and crane count.
"""
from __future__ import annotations

import argparse
import csv
import re
import statistics as st
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "build/Release/crane_run.exe"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scale", type=Path, default=ROOT / "results/scale")
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--work", type=int, default=2_000_000)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--decoders", nargs="+", default=["strict", "entry"])
    ap.add_argument("--max-cranes", type=int, default=None)
    ap.add_argument("--out", type=Path, default=ROOT / "results/scale/vs_opt.csv")
    ap.add_argument("--summary", action="store_true", help="only summarise an existing --out")
    a = ap.parse_args()
    if a.summary:
        rows = [(r["name"], int(r["cranes"]), r["decoder"], float(r["makespan"]), r["check"], float(r["optimum"]))
                for r in csv.DictReader(open(a.out, newline="", encoding="utf-8"))]
        return summarise(rows, a.decoders)
    opt = [r for r in csv.DictReader(open(a.scale / "scale.csv", newline="", encoding="utf-8")) if r["status"] == "OPTIMAL"
           and (a.max_cranes is None or int(r["cranes"]) <= a.max_cranes)]
    rows = []
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["name", "cranes", "decoder", "seed", "makespan", "check", "optimum"])
        for r in opt:
            for dec in a.decoders:
                for s in a.seeds:
                    p = subprocess.run([str(EXE), str(a.scale / "dat" / f"{r['name']}.dat"), "600", "--threads", str(a.threads),
                                        "--seed", str(s), "--work", str(a.work), "--decoder", dec], capture_output=True, text=True)
                    m = re.search(r"RESULT (\S+) (\d)", p.stdout)
                    ok = "ok" if p.returncode == 0 and m and m.group(2) == "1" else "FAILED"
                    ms = float(m.group(1)) if m else float("nan")
                    w.writerow([r["name"], r["cranes"], dec, s, ms, ok, r["value"]])
                    f.flush()
                    rows.append((r["name"], int(r["cranes"]), dec, ms, ok, float(r["value"])))
                    if ok != "ok":
                        print(f"{r['name']} {dec} seed {s}: {ok}\n{p.stdout[-600:]}", flush=True)
    return summarise(rows, a.decoders)


def summarise(rows, decoders) -> int:
    for dec in decoders:
        for C in sorted({c for _, c, *_ in rows}):
            low, o_of = {}, {}
            for n, c, d, ms, ok, o in rows:
                if d == dec and c == C and ok == "ok":
                    low[n], o_of[n] = min(low.get(n, ms), ms), o
            best = {n: low[n] / o_of[n] - 1 for n in low}
            if best:
                print(f"{dec} C={C}: {len(best)} instances, loss to optimum (best seed) mean {100 * st.mean(best.values()):.1f} %, "
                      f"min {100 * min(best.values()):.1f} %, max {100 * max(best.values()):.1f} %")
    fails = sum(1 for *_, ok, _ in rows if ok != "ok")
    print(f"{len(rows)} runs, {fails} failed the check")
    return 0


if __name__ == "__main__":
    sys.exit(main())
