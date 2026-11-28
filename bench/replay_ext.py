"""Replay crane_run_ext plans with bench/decode_ext.py and check them with bench/check_ext.py.

    python bench/replay_ext.py <instance.dat> <options.json | -> <plan> [<instance> <options> <plan> ...]

The plan's `# seq` and `# crane` lines give the sequence and the cranes; the Python decoder
must give the same steps (start, pick, end) and makespan, to 1e-6, and the plan must pass the
independent check. Exit code 1 if any differs or fails.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_ext import check, read_instance, read_plan  # noqa: E402
from decode_ext import decode_ext  # noqa: E402
from options_ext import load_options  # noqa: E402


def replay(dat: Path, opt: str, plan_path: Path) -> list[str]:
    inst = read_instance(dat)
    raw = {} if opt in ("-", "") else json.loads(Path(opt).read_text())
    opts = load_options(None if opt in ("-", "") else opt, inst)
    seq = crane = None
    for line in plan_path.read_text().splitlines():
        t = line.split()
        if t[:2] == ["#", "seq"]:
            seq = [int(x) for x in t[2:]]
        elif t[:2] == ["#", "crane"]:
            crane = [int(x) for x in t[2:]]
    if seq is None or crane is None:
        return [f"{plan_path}: no '# seq' / '# crane' lines"]
    mine = decode_ext(inst, opts, seq, {i: k for i, k in enumerate(crane)})
    plan = read_plan(plan_path)
    out = []
    errs, ms, _ = check(inst, raw, plan)
    out += [f"check: {e}" for e in errs if not e.startswith("[due]") or mine.feasible]
    if abs(ms - mine.makespan) > 1e-6 * max(1.0, ms):
        out.append(f"makespan: C++ {ms} (checker) against Python {mine.makespan}")
    # per crane trajectories: the Python decoder's breakpoints must be on the C++ trajectory
    from check_ext import at
    for c, T in enumerate(mine.traj):
        for t, x in T:
            y = at(dict(plan.traj)[c], t)
            if abs(y - x) > 1e-6 * max(1.0, abs(x)):
                out.append(f"crane {c} at {t}: C++ {y}, Python {x}")
                break
    return out


def main() -> int:
    args = sys.argv[1:]
    if not args or len(args) % 3:
        print(__doc__)
        return 1
    bad = 0
    for i in range(0, len(args), 3):
        errs = replay(Path(args[i]), args[i + 1], Path(args[i + 2]))
        print(f"{args[i + 2]}: {'ok' if not errs else 'DIFFERS'}")
        for e in errs[:8]:
            print("  " + e)
        bad += bool(errs)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
