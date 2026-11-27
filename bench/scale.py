"""How long does CP-SAT take to prove the optimum, as the instance grows?

    python bench/scale.py <instance.dat> ... [--sizes 4 6 8 10 12 15 20 25] [--cap 1800]
                          [--workers 2] [--jobs 3] [--out results/scale]

For every instance and size k, a sub-instance of the first k activities of a topological order
of the precedences (the smallest index first), so every kept activity keeps its predecessors.
Each sub-instance is solved by crane_run (a short budget, for the cap and the hint) and then by
bench/cpsat.py with a time cap. Once a size hits the cap, the larger sizes of that instance are
skipped. Writes <out>/dat/*.dat, <out>/plans/*.plan, <out>/*.traj and <out>/scale.csv.
"""
from __future__ import annotations

import argparse
import csv
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import Inst, read_dat  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "build/Release/crane_run.exe"


def sub(inst: Inst, k: int) -> list[int]:
    """The first k activities of a topological order, the smallest index first."""
    done: list[int] = []
    left = set(range(inst.n))
    while len(done) < k:
        a = min(a for a in left if all(p in done for p in inst.preds[a]))
        done.append(a)
        left.remove(a)
    return sorted(done)


def write_dat(path: Path, inst: Inst, keep: list[int]) -> None:
    ix = {a: i for i, a in enumerate(keep)}
    C, n = inst.cranes, len(keep)
    rows = [[n, C, inst.length, inst.safety, inst.speed, inst.service]]
    rows += [[inst.pickup[a] for a in keep], [inst.dropoff[a] for a in keep],
             [inst.ready[a] for a in keep], [inst.due[a] for a in keep],
             inst.init, inst.minpos, inst.maxpos]
    rows += [[1 if inst.lo[a] <= c <= inst.hi[a] else 0 for c in range(C)] for a in keep]
    rows += [[1 if p in inst.preds[a] else 0 for p in keep] for a in keep]
    assert all(p in ix for a in keep for p in inst.preds[a])
    path.write_text("\n".join(" ".join(f"{x:g}" for x in r) for r in rows) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("instance", type=Path, nargs="+")
    ap.add_argument("--sizes", type=int, nargs="+", default=[4, 6, 8, 10, 12, 15, 20, 25])
    ap.add_argument("--cap", type=float, default=1800)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--out", type=Path, default=ROOT / "results/scale")
    a = ap.parse_args()
    for d in ("dat", "plans"):
        (a.out / d).mkdir(parents=True, exist_ok=True)
    out_csv = a.out / "scale.csv"
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow(["name", "n", "cranes", "status", "value", "bound", "analytic", "ub", "seconds", "workers", "check"])

    def chain(path: Path) -> list[str]:
        inst = read_dat(path)
        log = []
        for k in sorted(s for s in a.sizes if s <= inst.n):
            name = f"{inst.name}_k{k}"
            dat, plan = a.out / "dat" / f"{name}.dat", a.out / "plans" / f"{name}.plan"
            write_dat(dat, inst, sub(inst, k))
            r = subprocess.run([str(EXE), str(dat), "120", "--threads", "1", "--seed", "1", "--work", "200000",
                                "--out", str(plan)], capture_output=True, text=True)
            m = re.search(r"RESULT (\S+) 1", r.stdout)
            if not m:
                log.append(f"{name}: crane_run found no feasible plan\n{r.stdout[-300:]}")
                break
            ub = float(m.group(1))
            r = subprocess.run([sys.executable, str(ROOT / "bench/cpsat.py"), str(dat), "--seconds", str(a.cap),
                                "--workers", str(a.workers), "--hint", str(plan), "--ub", str(ub + 0.01),
                                "--traj", str(a.out / f"{name}.traj"), "--csv", str(out_csv)],
                               capture_output=True, text=True)
            log.append(f"{name} (crane_run {ub:.2f}): " + r.stdout.strip().replace("\n", " | ")
                       + (("\n" + r.stderr[-300:]) if r.returncode else ""))
            print(log[-1], flush=True)
            if "status OPTIMAL" not in r.stdout:
                break
        return log

    print(f"{len(a.instance)} instances, sizes {a.sizes}, cap {a.cap} s x {a.workers} workers, {a.jobs} at a time", flush=True)
    with ThreadPoolExecutor(max_workers=a.jobs) as ex:
        list(ex.map(chain, a.instance))
    return 0


if __name__ == "__main__":
    sys.exit(main())
