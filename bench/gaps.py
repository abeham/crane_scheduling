"""Combine a benchmark run, the lower bounds and the CP-SAT results into one gap table.

    python bench/gaps.py [--results results/work2M [more ...]] [--bounds instances/bounds.csv]
                         [--cpsat results/cpsat/cpsat.csv] [--relax results/relax/relax.csv]
                         [--out results/gaps.md]

Per instance:
  crane_run   the mean and the best makespan over the seeds of the run;
  LB          the best lower bound: the highest of bench/bounds.py's, CP-SAT's proven bound
              and the bound of the relaxation without interference (bench/relax.py);
  best known  the best schedule: crane_run's best, or CP-SAT's if it passed bench/trajcheck.py;
  gap         mean crane_run / LB - 1: an upper bound on the true gap of a run;
  lost        mean crane_run / best known - 1: a lower bound on it.
The true gap of a run is between "lost" and "gap".
With several --results, an instance's runs come from the last one that has it (e.g. a run of
the entry decoder over the strict baseline).
"""
from __future__ import annotations

import argparse
import csv
import statistics as st
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", type=Path, nargs="+", default=[ROOT / "results/work2M"])
    ap.add_argument("--bounds", type=Path, default=ROOT / "instances/bounds.csv")
    ap.add_argument("--cpsat", type=Path, default=ROOT / "results/cpsat/cpsat.csv")
    ap.add_argument("--relax", type=Path, default=ROOT / "results/relax/relax.csv")
    ap.add_argument("--out", type=Path, default=ROOT / "results/gaps.md")
    a = ap.parse_args()
    runs: dict[str, list[float]] = {}
    fam: dict[str, str] = {}
    for d in a.results:
        mine: dict[str, list[float]] = {}
        with open(d / "results.csv", newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["check"] == "ok":
                    mine.setdefault(r["name"], []).append(float(r["makespan"]))
        runs.update(mine)
    bnd = {r["name"]: r for r in csv.DictReader(open(a.bounds, newline="", encoding="utf-8"))}
    for n, r in bnd.items():
        fam[n] = "best4" if r["family"] == "extra" else r["family"]
    cps = {r["name"]: r for r in csv.DictReader(open(a.cpsat, newline="", encoding="utf-8"))} if a.cpsat.exists() else {}

    rel = {r["name"]: float(r["bound"]) for r in csv.DictReader(open(a.relax, newline="", encoding="utf-8"))
           if r["bound"] not in ("", "nan")} if a.relax.exists() else {}

    rows = []
    for name, ms in runs.items():
        b = bnd[name]
        lb = max(float(b["best"]), rel.get(name, 0.0))
        best = min(ms)
        c = cps.get(name)
        cval = cbound = None
        if c:
            if c["bound"] not in ("", "nan"):
                cbound = float(c["bound"])
                lb = max(lb, cbound)
            if c["check"] == "ok" and c["value"] not in ("", "nan"):
                cval = float(c["value"])
        known = min(best, cval) if cval is not None else best
        mean = st.mean(ms)
        rows.append(dict(name=name, family=fam[name], mean=mean, best=best, trivial=float(b["trivial"]), lb=lb,
                         cpsat=cval, known=known, gap_old=mean / float(b["trivial"]) - 1, gap=mean / lb - 1,
                         lost=mean / known - 1, ran=c is not None))

    def pct(x: float) -> str:
        return f"{100 * x:.1f} %"

    out = ["# Gaps of the crane_run benchmark run " + " over ".join(d.name for d in reversed(a.results)), "",
           "The true gap of a run lies between *lost* (to the best known schedule) and *gap* (to the best lower bound).", "",
           "| Family | Instances | Gap to trivial LB | Gap to best LB | With CP-SAT | Lost to best known | Gap to best LB there |",
           "|---|---|---|---|---|---|---|"]
    order = list(dict.fromkeys(r["family"] for r in rows))
    for f_ in order:
        rs = [r for r in rows if r["family"] == f_]
        cs = [r for r in rs if r["ran"]]
        out.append(f"| {f_} | {len(rs)} | {pct(st.mean(r['gap_old'] for r in rs))} | {pct(st.mean(r['gap'] for r in rs))} | {len(cs)} | "
                   + (f"{pct(st.mean(r['lost'] for r in cs))} | {pct(st.mean(r['gap'] for r in cs))} |" if cs else "– | – |"))
    out += ["", "## Per instance", "",
            "| Instance | crane_run mean | crane_run best | CP-SAT | best known | trivial LB | best LB | lost | gap |",
            "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['name']} | {r['mean']:.1f} | {r['best']:.1f} | " + (f"{r['cpsat']:.1f}" if r["cpsat"] is not None else "–")
                   + f" | {r['known']:.1f} | {r['trivial']:.1f} | {r['lb']:.1f} | {pct(r['lost'])} | {pct(r['gap'])} |")
    a.out.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out[:6 + len(order)]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
