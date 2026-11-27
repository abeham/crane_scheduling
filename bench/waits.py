"""Where does a plan's makespan come from? Follow its critical chain back from the move that ends
last, through whatever bounds each step's start (bench/decode.py records it).

    python bench/waits.py <plan> ...        (crane_run plans; the decoder is in the name: *_entry.plan)

The chain is a list of pieces, each one crane's own move, plus the couplings between them:

  pieces   work      service and loaded travel of an activity
           deadhead  the empty run to the pickup
           push      a pushed crane's move
           ready     the time before the first piece, when a ready time bounds it
           overlap   minus the offset where a start is bound by a later event (a predecessor's
                     end, bounding the pick; a neighbour's free time, bounding when the crane
                     comes close)
  coupling what joins a piece to the next one on the chain
           own       the same crane finishing its previous move
           pred      a predecessor's end
           zone      a neighbour's free time (the entry rule)
           lead      the start of a neighbour's last straight leg (the follow rule)
           push      a pushed crane's free time (the strict rule)
           order     the start of the previous step in the sequence
           late push a pushed crane starting late, when its previous move ends
           push at S a pushed crane starting with the step

work + deadhead + push + ready - overlap is the makespan exactly. Each piece's time is also
credited to the coupling that put it on the chain ("final" for the last piece): time credited
to zone, order and pred is chain time on another crane's move that the next piece waited for.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import Inst, read_dat, read_plan  # noqa: E402
from decode import Plan, decode  # noqa: E402

EPS = 1e-6


def chain(inst: Inst, plan: Plan) -> tuple[dict[str, float], dict[str, float], list[str]]:
    steps, C = plan.steps, inst.cranes
    setter = [-1] * C
    pos = list(inst.init)
    for i, st in enumerate(steps):
        for c in range(C):
            if c == st.k or st.pos[c] != pos[c]:
                setter[c] = i
            pos[c] = st.pos[c]
    ends = [steps[setter[c]].arrive[c] if setter[c] >= 0 else 0.0 for c in range(C)]
    c0 = max(range(C), key=lambda c: ends[c])
    part: dict[str, float] = defaultdict(float)
    via: dict[str, float] = defaultdict(float)
    trail: list[str] = []

    def event(j: int, c: int):
        return ("end", j) if steps[j].k == c else (("arr", j, c) if steps[j].moved[c] else ("S", j))

    ev, how = (event(setter[c0], c0) if setter[c0] >= 0 else None), "final"
    while ev is not None:
        if ev[0] == "S":                 # strict: a standing crane's free time raised to a step's start
            ev, how = bound(steps, ev[1], part, event)
            continue
        if ev[0] == "end":
            st = steps[ev[1]]
            part["deadhead"] += st.pick - st.S
            part["work"] += st.end - st.pick
            via[how] += st.end - st.S
            trail.append(f"{how}->a{st.a}@{st.k}")
            ev, how = bound(steps, ev[1], part, event)
        else:
            _, j, c = ev
            st = steps[j]
            part["push"] += st.arrive[c] - st.move[c]
            via[how] += st.arrive[c] - st.move[c]
            trail.append(f"{how}->push{c}")
            if st.move[c] > st.S + EPS:
                ev, how = (event(st.setby[c], c) if st.setby[c] >= 0 else None), "late push"
            else:
                ev, how = bound(steps, j, part, event)
    return part, via, trail


def bound(steps, i: int, part, event):
    """The event that bounds step i's start, and the coupling."""
    while True:
        st = steps[i]
        if st.why == "order":
            if i == 0:
                return None, "start"
            i -= 1
            continue
        if st.why == "ready":
            part["ready"] += st.S
            return None, "ready"
        if st.why == "safe":
            part["safe"] += st.S
            return None, "safe"
        part["overlap"] -= st.off
        j = st.setby[st.src]
        if j < 0:
            part["ready"] += st.S + st.off
            return None, "start"
        return event(j, st.src), st.why


def main() -> int:
    tot: dict[tuple[str, int], dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for f in map(Path, sys.argv[1:]):
        name, rule = f.stem.rsplit("_", 1)
        inst = read_dat(f.parent.parent / "dat" / f"{name}.dat")
        steps = read_plan(f)
        plan = decode(inst, [s[0] for s in steps], {s[0]: s[1] for s in steps}, rule)
        part, via, _ = chain(inst, plan)
        total = sum(part.values())
        assert abs(total - plan.makespan) < 1e-6 * max(1.0, plan.makespan), (f, total, plan.makespan)
        for k_, x in list(part.items()) + [("via " + k_, x) for k_, x in via.items()]:
            tot[(rule, inst.cranes)][k_].append(x / plan.makespan)
        for k_ in ("work", "deadhead", "push", "ready", "overlap"):
            tot[(rule, inst.cranes)].setdefault(k_, [])
    keys = ["work", "deadhead", "push", "ready", "overlap", "via final", "via own", "via pred", "via zone", "via push",
            "via order", "via late push", "via push at S"]
    print("share of the makespan (mean over plans)")
    print(f"{'':10s}" + "".join(f"{k_.replace('via ', '>'):>11s}" for k_ in keys))
    for (rule, C), d in sorted(tot.items()):
        n = max(len(v) for v in d.values())
        print(f"{rule:6s} C={C} " + "".join(f"{100 * sum(d.get(k_, [])) / n:10.1f}%" for k_ in keys) + f"   ({n} plans)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
