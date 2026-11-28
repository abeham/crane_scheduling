"""Replay crane_run plans with bench/decode.py: the same sequence and assignment must give the
same plan, step by step (start, pick, end, positions, move starts).

    python bench/replay.py results/scale/plans/*_entry.plan ...   (the decoder is in the name)
    python bench/replay.py --rule track results/work2M_track/plans/*.plan   (benchmark plans: <name>_seed<s>.plan)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import plan_share, read_dat, read_plan  # noqa: E402
from decode import decode  # noqa: E402


def main() -> int:
    args = sys.argv[1:]
    fixed = None
    if args[:1] == ["--rule"]:
        fixed, args = args[1], args[2:]
    root = Path(__file__).resolve().parent.parent
    bad = 0
    for f in map(Path, args):
        name, rule = f.stem.rsplit("_", 1)
        if fixed:
            rule = fixed
            hits = [root / f"{name}.dat", *root.glob(f"instances/*/{name}.dat")]
            dat = next(h for h in hits if h.exists())
        else:
            dat = f.parent.parent / "dat" / f"{name}.dat"
        inst = read_dat(dat)
        inst.pick_share = plan_share(f)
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
    print(f"{len(args)} plans replayed, {bad} differ")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
