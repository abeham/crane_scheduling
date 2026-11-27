"""Replay crane_run plans with bench/decode.py: the same sequence and assignment must give the
same plan, step by step (start, pick, end, positions, move starts).

    python bench/replay.py results/scale/plans/*_entry.plan ...   (the decoder is in the name)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import read_dat, read_plan  # noqa: E402
from decode import decode  # noqa: E402


def main() -> int:
    bad = 0
    for f in map(Path, sys.argv[1:]):
        name, rule = f.stem.rsplit("_", 1)
        inst = read_dat(f.parent.parent / "dat" / f"{name}.dat")
        steps = read_plan(f)
        plan = decode(inst, [st[0] for st in steps], {st[0]: st[1] for st in steps}, rule)
        worst = 0.0
        for st, mine in zip(steps, plan.steps):
            a, k, S, pick, end, pos, mv = st
            got = [mine.S, mine.pick, mine.end, *mine.pos, *mine.move]
            want = [S, pick, end, *pos, *mv]
            worst = max(worst, max(abs(x - y) for x, y in zip(got, want)))
        ok = worst < 1e-6 and mine.a == steps[-1][0]
        bad += not ok
        if not ok:
            print(f"{f.name}: differs by {worst:.3g}")
    print(f"{len(sys.argv) - 1} plans replayed, {bad} differ")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
