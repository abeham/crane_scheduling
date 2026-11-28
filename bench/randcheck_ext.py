"""Random decodes of the extended decoder against the independent checker: for every instance,
random options (speeds, pauses, zones, tools in both modes), random sequences that place the
pauses and zones anywhere, random cranes; decoded with bench/decode_ext.py, written as a plan
and checked with bench/check_ext.py. Due dates and pause windows are left out of the check (a
random plan need not meet them: the pause windows are wide, the due dates ignored); everything
else must hold.

    python bench/randcheck_ext.py <instance.dat> ... [--n 20] [--seed 1] [--options speed pauses zones tools push]
"""
from __future__ import annotations

import argparse
import random
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_ext import check, read_instance, read_plan  # noqa: E402
from decode_ext import decode_ext, write_plan  # noqa: E402
from randcheck import random_order  # noqa: E402

ALL = ["speed", "pauses", "zones", "tools", "push"]


def random_options(inst, rng, which):
    """Options as a raw JSON dict (for the checker) and filled (for the decoder)."""
    C, N, v = inst.cranes, inst.n, inst.speed
    lo, hi = min(inst.minpos), max(inst.maxpos)
    raw: dict = {}
    if "speed" in which:
        raw["speed"] = {"empty": v, "loaded": round(rng.uniform(0.5, 1.0) * v, 4),
                        "loaded_by_activity": [round(rng.uniform(0.4, 1.0) * v, 4) for _ in range(N)]}
    if "pauses" in which:
        raw["pauses"] = [{"crane": c, "pos": round(rng.uniform(inst.minpos[c], inst.maxpos[c]), 2),
                          "duration": rng.choice([60, 300, 900]), "earliest": 0, "latest_end": 1e9}
                         for c in range(C) if rng.random() < 0.7]
    if "zones" in which:
        raw["zones"] = []
        for _ in range(rng.randint(1, 2)):
            a = rng.uniform(lo, hi - 30)
            t0 = (hi - lo) / v + rng.uniform(0, 3000)     # after a run over the whole rail
            raw["zones"].append({"lo": round(a, 2), "hi": round(a + rng.uniform(10, 60), 2),
                                 "from": round(t0, 2), "to": round(t0 + rng.uniform(100, 1500), 2)})
    if "tools" in which:
        mode = rng.choice(["per_crane", "stations"])
        t = {"types": ["magnetic", "plain"], "required": [rng.choice([-1, 0, 1]) for _ in range(N)],
             "initial": [rng.choice([-1, 0, 1]) for _ in range(C)], "change_time": rng.choice([0, 20, 60]), "mode": mode}
        if mode == "per_crane":
            t["per_crane"] = [[round(rng.uniform(inst.minpos[c], inst.maxpos[c]), 2) for _ in range(2)] for c in range(C)]
        else:
            # in the stretch every crane reaches, with a copy for every crane (so that a random
            # plan rarely runs out and the check rarely has to excuse it)
            a_, b_ = max(inst.minpos), min(inst.maxpos)
            p0 = round(rng.uniform(a_, b_), 2)
            p1 = p0 if rng.random() < 0.3 else round(rng.uniform(a_, b_), 2)
            t["stations"] = [{"type": 0, "pos": p0, "copies": C}, {"type": 1, "pos": p1, "copies": C}]
        raw["tools"] = t
    if "push" in which:
        raw["push_loaded"] = True
        if rng.random() < 0.7:
            raw["max_excess_loaded"] = rng.choice([0, 10, 60, 300])
    sp = raw.get("speed", {})
    filled = {"speed": {"empty": sp.get("empty", v), "loaded": sp.get("loaded", v),
                        "loaded_by_activity": sp.get("loaded_by_activity", [sp.get("loaded", v)] * N)},
              "pauses": raw.get("pauses", []), "zones": raw.get("zones", []), "tools": raw.get("tools"),
              "push_loaded": raw.get("push_loaded", False), "max_excess_loaded": raw.get("max_excess_loaded")}
    return raw, filled


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", type=Path, nargs="+")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--options", nargs="+", default=ALL)
    ap.add_argument("--pickup-share", type=float, default=1.0, help="the share of the service at the pickup")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    runs, bad, kinds, excused = Counter(), Counter(), Counter(), Counter()
    tmp = Path(tempfile.mkdtemp())
    for f in a.files:
        inst = read_instance(f)
        for _ in range(a.n):
            raw, opts = random_options(inst, rng, a.options)
            if a.pickup_share != 1:
                raw["pickup_share"] = opts["pickup_share"] = a.pickup_share
            acts = random_order(inst, rng)
            # pauses anywhere; zones first, so that their clearing can be in time (a zone placed
            # late is infeasible, and the check would then have to excuse its violations)
            seq = list(acts)
            for x in range(inst.n, inst.n + len(opts["pauses"])):
                seq.insert(rng.randint(0, len(seq)), x)
            zs = list(range(inst.n + len(opts["pauses"]), inst.n + len(opts["pauses"]) + len(opts["zones"])))
            seq = zs + seq
            asg = {x: rng.randint(inst.lo[x], inst.hi[x]) for x in acts}
            plan = decode_ext(inst, opts, seq, asg)
            write_plan(tmp / "p.plan", inst, plan)
            errs, _, _ = check(inst, raw, read_plan(tmp / "p.plan"))
            # a random plan need not meet due dates; a push or a zone's clearing may leave a
            # range only where the decoder said infeasible
            # (and what the decoder itself reports as infeasible: a zone cleared too late, a
            # push out of range, no tool copy left)
            allowed = {"[due]"}
            if "zone" in plan.why_not:
                allowed.add("[zone]")
            if "range" in plan.why_not:
                allowed.add("[range]")
            if "copy" in plan.why_not:
                allowed |= {"[copies]", "[tool]"}
            errs = [e for e in errs if e.split("]")[0] + "]" not in allowed]
            runs[inst.cranes] += 1
            for w in plan.why_not:
                excused[w] += 1
            if errs:
                bad[inst.cranes] += 1
                for e in errs:
                    kinds[e.split("]")[0] + "]"] += 1
                if sum(bad.values()) <= 5:
                    print(f"{f.name}: {errs[:3]}", flush=True)
    for c in sorted(runs):
        print(f"C={c}: {runs[c]} decodes, {bad[c]} failed")
    print("plans the decoder itself reports infeasible, by reason (their violations of that kind are excused):", dict(excused))
    if kinds:
        print("violations by kind:", dict(kinds))
    return 1 if sum(bad.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
