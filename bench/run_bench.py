"""Run the Solventia crane model on the benchmark instances and summarise the results.

    python bench/run_bench.py [--manifest instances/manifest.csv] [--seconds 30] [--threads 4]
                              [--work units] [--jobs 4] [--seeds 1] [--family NAME ...] [--extra FILE.dat ...]
                              [--out results/<tag>]

Each run calls build/Release/crane_run.exe and parses its `RESULT <makespan> <feasible> <s>`
line. Writes <out>/results.csv (one row per instance and seed), <out>/summary.md (per
family) and the plans under <out>/plans/.
"""
from __future__ import annotations

import argparse
import csv
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def find_exe() -> Path:
    for p in (ROOT / "build/Release/crane_run.exe", ROOT / "build/crane_run.exe", ROOT / "build/crane_run"):
        if p.exists():
            return p
    sys.exit("crane_run not built: cmake -S . -B build && cmake --build build --config Release")


def run_one(exe: Path, inst: dict, seed: int, a, out: Path) -> dict:
    plan = out / "plans" / f"{inst['name']}_seed{seed}.plan"
    plan.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(exe), str(inst["path"]), str(a.seconds), "--threads", str(a.threads), "--seed", str(seed), "--out", str(plan)]
    if a.work:
        cmd += ["--work", str(a.work)]
    if a.decoder:
        cmd += ["--decoder", a.decoder]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True)
    row = {"name": inst["name"], "family": inst["family"], "n": inst["n"], "cranes": inst["cranes"], "seed": seed,
           "lower_bound": inst["lower_bound"], "makespan": "", "feasible": 0, "check": "error", "seconds": round(time.time() - t0, 2)}
    for line in p.stdout.splitlines():
        if line.startswith("RESULT "):
            _, ms, feas, used = line.split()
            row.update(makespan=round(float(ms), 3), feasible=int(feas), seconds=float(used))
    row["check"] = {0: "ok", 2: "failed"}.get(p.returncode, f"exit {p.returncode}")
    if p.returncode not in (0, 2):
        print(f"  {inst['name']}: {p.stderr.strip()[:200]}", file=sys.stderr)
    return row


def summarise(rows: list[dict], a) -> str:
    fams: dict[str, list[dict]] = {}
    for r in rows:
        fams.setdefault(r["family"], []).append(r)
    out = [f"# Solventia crane model: " + (f"work {a.work} per thread (cap {a.seconds} s)" if a.work else f"{a.seconds} s") + f", {a.threads} threads, seeds {a.seeds}"
           + (f", decoder {a.decoder}" if a.decoder else ""), "",
           "Gap = makespan / lower bound - 1. The lower bound is the trivial one from the manifest "
           "(work spread over the cranes, longest ready + precedence chain; no deadheads, no interference).", "",
           "| Family | Runs | Feasible + checked | Mean makespan | Mean gap to LB | Min gap | Max gap |",
           "|---|---|---|---|---|---|---|"]
    for fam, rs in fams.items():
        ok = [r for r in rs if r["feasible"] == 1 and r["check"] == "ok"]
        gaps = [r["makespan"] / float(r["lower_bound"]) - 1 for r in ok if r["lower_bound"] not in ("", None) and float(r["lower_bound"]) > 0]
        mk = [r["makespan"] for r in ok]
        out.append(f"| {fam} | {len(rs)} | {len(ok)} | {statistics.mean(mk):.1f} | "
                   f"{statistics.mean(gaps) * 100:.1f}% | {min(gaps) * 100:.1f}% | {max(gaps) * 100:.1f}% |" if gaps else
                   f"| {fam} | {len(rs)} | {len(ok)} | {statistics.mean(mk):.1f} | – | – | – |" if mk else
                   f"| {fam} | {len(rs)} | 0 | – | – | – | – |")
    out += ["", "## Per instance", "", "| Instance | n | C | seed | makespan | LB | gap | check |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lb = float(r["lower_bound"]) if r["lower_bound"] not in ("", None) else 0
        gap = f"{(r['makespan'] / lb - 1) * 100:.1f}%" if lb > 0 and r["makespan"] != "" else "–"
        out.append(f"| {r['name']} | {r['n']} | {r['cranes']} | {r['seed']} | {r['makespan']} | {lb:g} | {gap} | {r['check']} |")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, default=ROOT / "instances/manifest.csv")
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--work", type=int, default=0, help="fixed work units per thread (load-independent); --seconds is then a cap")
    ap.add_argument("--jobs", type=int, default=4, help="runs at the same time")
    ap.add_argument("--seeds", type=int, nargs="+", default=[1])
    ap.add_argument("--family", nargs="*", default=None)
    ap.add_argument("--max-cranes", type=int, default=None, help="only instances with at most this many cranes")
    ap.add_argument("--decoder", choices=["auto", "strict", "entry", "follow", "track"], default=None, help="crane_run's --decoder (default: its own)")
    ap.add_argument("--extra", type=Path, nargs="*", default=[], help="further .dat files (family 'extra', no bound)")
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args()
    exe = find_exe()
    insts = []
    with open(a.manifest, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if a.family and r["family"] not in a.family:
                continue
            if a.max_cranes and int(r["cranes"]) > a.max_cranes:
                continue
            r["path"] = a.manifest.parent / r["file"]
            insts.append(r)
    for x in a.extra:
        insts.append({"name": x.stem, "family": "extra", "n": "", "cranes": "", "lower_bound": "", "path": x})
    out = a.out or ROOT / "results" / time.strftime("run-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    tasks = [(i, s) for i in insts for s in a.seeds]
    print(f"{len(tasks)} runs, {a.jobs} at a time, {a.seconds} s each -> {out}")
    rows = []
    with ThreadPoolExecutor(max_workers=a.jobs) as ex:
        for r in ex.map(lambda t: run_one(exe, t[0], t[1], a, out), tasks):
            print(f"  {r['name']} seed {r['seed']}: {r['makespan']} feasible {r['feasible']} check {r['check']}", flush=True)
            rows.append(r)
    with open(out / "results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    (out / "summary.md").write_text(summarise(rows, a), encoding="utf-8")
    bad = [r for r in rows if r["check"] != "ok" or r["feasible"] != 1]
    print(f"done: {len(rows) - len(bad)}/{len(rows)} feasible and checked; {out / 'summary.md'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
