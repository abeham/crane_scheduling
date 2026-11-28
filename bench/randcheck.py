"""Random decodes against the trajectory check: for every instance, random sequences (a random
topological order) and random cranes from each activity's domain, decoded with bench/decode.py
and checked with bench/trajcheck.py in continuous time. Due dates are ignored (a random plan
need not meet them); everything else must hold.

    python bench/randcheck.py <instance.dat> ... [--rules track] [--n 200] [--seed 1] [--prefix 12]

--prefix k also decodes the first k activities only (more steps where cranes interact early).
Prints, per rule and crane count, the decodes, the failures and what sets each step's start
(bench/decode.py's `why`); exit code 1 if any failed.
"""
from __future__ import annotations

import argparse
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import read_dat  # noqa: E402
from decode import decode, plan_rows  # noqa: E402
from trajcheck import check  # noqa: E402


def random_order(inst, rng):
    left = set(range(inst.n))
    done, seq = set(), []
    while left:
        ready = [a for a in left if all(p in done for p in inst.preds[a])]
        a = rng.choice(sorted(ready))
        seq.append(a)
        done.add(a)
        left.remove(a)
    return seq


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", type=Path, nargs="+")
    ap.add_argument("--rules", nargs="+", default=["track"])
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--prefix", type=int, default=0)
    ap.add_argument("--pickup-share", type=float, default=1.0, help="the share of the service at the pickup")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    runs, bad, steps, why = Counter(), Counter(), Counter(), Counter()
    for f in a.files:
        inst = read_dat(f)
        inst.pick_share = a.pickup_share
        for _ in range(a.n):
            seq = random_order(inst, rng)
            if a.prefix:      # a prefix of a topological order keeps every kept activity's predecessors
                seq = seq[: a.prefix]
            asg = {x: rng.randint(inst.lo[x], inst.hi[x]) for x in seq}
            for rule in a.rules:
                plan = decode(inst, seq, asg, rule)
                rows, acts = plan_rows(inst, plan)
                if a.prefix:
                    sub = _restrict(inst, seq)
                    err = [e for e in check(sub, rows, [(seq.index(x), k, p) for x, k, p in acts]) if "due" not in e]
                else:
                    err = [e for e in check(inst, rows, acts) if "due" not in e]
                runs[rule, inst.cranes] += 1
                steps[rule, inst.cranes] += len(plan.steps)
                for st in plan.steps:
                    why[rule, inst.cranes, st.why] += 1
                if err:
                    bad[rule, inst.cranes] += 1
                    if bad[rule, inst.cranes] <= 3:
                        print(f"{f.name} {rule}: {err[:3]}", flush=True)
    for key in sorted(runs):
        kinds = ", ".join(f"{w} {100 * n / steps[key]:.2f} %" for (r, c, w), n in sorted(why.items()) if (r, c) == key)
        print(f"{key[0]} C={key[1]}: {runs[key]} decodes, {bad[key]} failed; what sets the start, share of {steps[key]} steps: {kinds}")
    return 1 if sum(bad.values()) else 0


def _restrict(inst, seq):
    """The instance cut to the activities of seq, renumbered in seq's order (for the check)."""
    from dataclasses import replace
    idx = {x: i for i, x in enumerate(seq)}
    return replace(inst, n=len(seq), pickup=[inst.pickup[x] for x in seq], dropoff=[inst.dropoff[x] for x in seq],
                   ready=[inst.ready[x] for x in seq], due=[inst.due[x] for x in seq],
                   preds=[[idx[p] for p in inst.preds[x] if p in idx] for x in seq],
                   lo=[inst.lo[x] for x in seq], hi=[inst.hi[x] for x in seq])


if __name__ == "__main__":
    sys.exit(main())
