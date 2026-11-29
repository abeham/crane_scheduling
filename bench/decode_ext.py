"""The extended crane decoder in Python (docs/extended-model.md), the prototype of src/model_ext.cpp.

    from decode_ext import decode_ext, write_plan
    plan = decode_ext(inst, opts, seq, asg)      # opts from bench/options_ext.py (load_options)

It is the track rule of bench/decode.py, generalised:

  items   the sequence holds activities 0..N-1, then pauses N..N+P-1 (option E): a pause is
          a step of its own crane that goes to the pause position and stands there for the
          duration, with the window as ready time and due date. A crane that pauses is busy
          until the pause ends, so a push of it queues behind its pause like any push.
  speeds  (option C) an empty crane moves at speed.empty, a loaded one at the activity's loaded
          speed (never faster than empty). The track bounds work on any piecewise-linear paths;
          only their crossing times now use each segment's own slope.
  zones   (option F) a zone is an item too, after the pauses: its step pushes every crane that
          stands strictly inside the zone out of it (those left of the middle to the left, the
          others to the right, neighbours pushed along as usual), and must be done by the
          zone's start (its due date). Every move of every step either leaves the zone before
          the zone's start or enters it only at its end: if a mover's path, started at st, is
          inside the zone from offset u_in to u_out, then st + u_out <= from or
          st + u_in >= to. Before the zone's own step, a path may end inside the zone (the
          zone's step clears it); after it, a crane that ends inside stays there, so it may
          enter only at the zone's end. Each mover and zone forbid an open interval of starts; the step
          starts at the least time >= its other bounds in none of them (always one exists). (A paused crane may
          stand in a zone; the decoder doesn't use that.)
  tools   (option D) a crane that lacks the tool an activity needs changes on its way to the
          pickup: per_crane, a stop of change_time at its change position for that type;
          stations, a stop at the old tool's station to return it, then one at the new tool's
          station to take a copy (one stop if they share a position). The empty run becomes
          pos -> stop(s) -> P, and pushes clear the whole run. Two cranes are never at one
          position at once (safety), so a station serves one crane at a time by itself. A
          take needs a copy at the station when the stop starts: the step starts late enough
          for the crane to arrive no earlier than the first copy is back (a bound, so the path
          stays rigid; it never binds, since a copy comes back at the station's own position and
          the next crane gets there only after the returning one has left); with no copy at
          all, the plan is infeasible. With tools a crane keeps
          10 breakpoints instead of 8.
  loads   (options A, B) with push_loaded the loaded leg has its own start: the crane may hold
          its load at the pickup after the service until the way to the dropoff is clear (the
          leg's own track bound), for at most max_excess_loaded (beyond, the step starts
          later). The empty run and service are bounded as a path that then stands at the
          pickup. A loaded crane is never displaced mid-leg: one forward pass over the sequence
          can't move a leg whose end it has already passed on, and a hold at the pickup covers
          the same situations from the other side of the sequence. One more breakpoint per
          crane.

With every option off and no pauses it gives exactly bench/decode.py's track plans.
"""
from __future__ import annotations

from dataclasses import dataclass, field

KNOTS = 8
INF = 1e18
EPS = 1e-9


@dataclass
class ExtStep:
    item: int                # activity a, or N + pause index
    kind: str                # "act" or "pause"
    k: int
    S: float
    pick: float
    end: float
    pos: list[float]
    move: list[float]
    arrive: list[float]
    why: str


@dataclass
class ExtPlan:
    steps: list[ExtStep] = field(default_factory=list)
    traj: list[list[tuple[float, float]]] = field(default_factory=list)
    makespan: float = 0.0
    feasible: bool = True    # due dates, pause windows, zone clearings, ranges and tool copies held
    why_not: set = field(default_factory=set)            # what failed: due, zone, range, copy
    changes: list[tuple] = field(default_factory=list)   # (crane, start, end, pos, from, to)


def _last_below(h, y):
    """The last time the piecewise-linear h (knots (t, x), constant after the last) is below y."""
    best = -INF
    for (t0, x0), (t1, x1) in zip(h, h[1:]):
        if x1 < y:
            best = max(best, t1)
        elif x0 < y:                       # x0 < y <= x1, so x1 > x0
            best = max(best, t0 + (y - x0) * (t1 - t0) / (x1 - x0))
    assert h[-1][1] >= y - 1e-9, "a target within safety of the neighbour's final position"
    return best


def _first_above(f, y):
    """The first offset at which the path f (knots (u, x), constant after the last) is above y."""
    best = INF
    for (u0, x0), (u1, x1) in zip(f, f[1:] + [f[-1]]):
        if x0 > y:
            best = min(best, u0)
        elif x1 > y:                       # x0 <= y < x1
            best = min(best, u0 + (y - x0) * (u1 - u0) / (x1 - x0))
    return best


def _targets(inst, k, P, D, pos, via=()):
    s, C = inst.safety, inst.cranes
    mn, mx = min(P, D, *via), max(P, D, *via)
    q, mv = [], []
    for c in range(C):
        p = pos[c]
        qc = D if c == k else (min(p, mn - (k - c) * s) if k > c else max(p, mx + (c - k) * s))
        q.append(qc)
        mv.append(c == k or qc != p)
    return q, mv


def item_data(inst, opts, item):
    """(kind, crane or None, P, D, service, loaded speed, ready, due) of a sequence item."""
    N = inst.n
    if item < N:
        return ("act", None, inst.pickup[item], inst.dropoff[item], inst.service,
                opts["speed"]["loaded_by_activity"][item], inst.ready[item], inst.due[item])
    P_ = len(opts["pauses"])
    if item < N + P_:
        p = opts["pauses"][item - N]
        return ("pause", p["crane"], p["pos"], p["pos"], p["duration"], opts["speed"]["empty"],
                p["earliest"], p["latest_end"])
    z = opts["zones"][item - N - P_]
    return ("zone", None, z["lo"], z["hi"], 0.0, opts["speed"]["empty"], 0.0, z["from"])


def _inside(f, lo, hi, tail=True):
    """(first, last) offset at which the path f (knots (u, x), standing after the last) is
    strictly inside (lo, hi), or None; last is INF if it ends inside (with tail=False, the
    standing after the last knot doesn't count: a zone that is still to be cleared will push
    the crane out)."""
    first, last = INF, -INF
    for (u0, x0), (u1, x1) in zip(f, f[1:]):
        a, b = min(x0, x1), max(x0, x1)
        if b <= lo or a >= hi:
            continue
        if x1 == x0:                       # standing inside
            first, last = min(first, u0), max(last, u1)
            continue
        # the open part of the segment inside (lo, hi)
        ua = u0 + (min(max(lo, a), hi) - x0) / (x1 - x0) * (u1 - u0)
        ub = u0 + (max(min(hi, b), lo) - x0) / (x1 - x0) * (u1 - u0)
        first, last = min(first, ua, ub), max(last, ua, ub)
    if lo < f[-1][1] < hi:
        first, last = min(first, f[-1][0]), (INF if tail else max(last, f[-1][0]))
    return None if first == INF else (first, last)


def _zone_targets(inst, lo, hi, pos):
    """Push targets that clear (lo, hi): cranes inside left of the middle go to lo, the others
    to hi, neighbours along. (Cranes in order; the left group is a prefix of those inside.)"""
    C, s = inst.cranes, inst.safety
    inside = [c for c in range(C) if lo < pos[c] < hi]
    mid = 0.5 * (lo + hi)
    left = [c for c in inside if pos[c] <= mid]
    right = [c for c in inside if pos[c] > mid]
    q = list(pos)
    if left:
        r = max(left)
        for c in range(r + 1):
            q[c] = min(pos[c], lo - (r - c) * s)
    if right:
        l_ = min(right)
        for c in range(l_, C):
            q[c] = max(pos[c], hi + (c - l_) * s)
    split = max(left) if left else (min(right) - 1 if right else -1)
    return q, [q[c] != pos[c] for c in range(C)], split


def decode_ext(inst, opts, seq, asg) -> ExtPlan:
    C, s = inst.cranes, inst.safety
    ve = opts["speed"]["empty"]
    zones = opts.get("zones", [])
    tools = opts.get("tools")
    K = KNOTS + (2 if tools else 0)
    push_loaded = opts.get("push_loaded", False)
    max_excess = opts.get("max_excess_loaded")
    if push_loaded:
        K += 1
    if opts.get("pickup_share", 1.0) < 1:      # as src/model_ext.cpp: a slot for the arrival at D
        K = min(KNOTS + 3, K + 1)
    tool = list(tools["initial"]) if tools else [-1] * C
    ch = tools["change_time"] if tools else 0.0
    avail = {}                                   # stations: per type, when each copy is there
    if tools and tools["mode"] == "stations":
        avail = {st["type"]: [0.0] * st["copies"] for st in tools["stations"]}
        spos = {st["type"]: st["pos"] for st in tools["stations"]}
    kn = [[(0.0, x)] * K for x in inst.init]
    traj = [[(0.0, x)] for x in inst.init]
    last = [-1] * C
    end_of: dict[int, float] = {}
    prevS = 0.0
    plan = ExtPlan()
    span = 0.0
    cleared = [False] * len(zones)              # F: the zone's own step is done
    for item in seq:
        kind, kfix, P, D, svc, vl, ready, due = item_data(inst, opts, item)
        # up: when the pickup service ends (pickup_share < 1: the rest is served at D, standing
        # there after the loaded leg until the end; a pause keeps its duration whole)
        r = opts.get("pickup_share", 1.0)
        up = r * svc if kind == "act" and r < 1 else svc
        pos = [kn[c][-1][1] for c in range(C)]
        free = [kn[c][-1][0] for c in range(C)]
        if kind == "zone":
            k, need = None, -1
            q, mv, split = _zone_targets(inst, P, D, pos)
            dead = flow = 0.0
            cands = [(prevS, "order")]
            # pairs: left of the split the crane nearer the zone pushes towards its left
            # neighbour, right of it towards its right one; across the split they part
            pairs = [((c + 1, c, -1.0) if c + 1 <= split else (c, c + 1, 1.0)) for c in range(C - 1) if c != split]
        else:
            k = asg[item] if kfix is None else kfix
            # the empty run: straight, or by way of tool-change stops [(position, kind, type)]
            stops = []
            need = tools["required"][item] if tools and kind == "act" else -1
            if need >= 0 and tool[k] != need:
                if tools["mode"] == "per_crane":
                    stops = [(tools["per_crane"][k][need], "change", need)]
                else:
                    if tool[k] >= 0 and spos[tool[k]] != spos[need]:
                        stops.append((spos[tool[k]], "return", tool[k]))
                    stops.append((spos[need], "take", need))
            run = [(0.0, pos[k])]
            for x, _, _ in stops:
                u = run[-1][0] + abs(x - run[-1][1]) / ve
                run += [(u, x), (u + ch, x)]
            dead = run[-1][0] + abs(P - run[-1][1]) / ve
            q, mv = _targets(inst, k, P, D, pos, [x for x, _, _ in stops])
            flow = abs(D - P) / vl
            cands = [(prevS, "order"), (ready - dead, "ready"), (free[k], "own")]
            if kind == "act":
                for d in range(C):
                    if last[d] >= 0 and last[d] in inst.preds[item]:
                        cands.append((end_of[last[d]] - dead, "pred"))
            pairs = [((c, c + 1, 1.0) if k <= c else (c + 1, c, -1.0)) for c in range(C - 1)]

        hold = 0.0

        def path(c, leg1=False):
            """c's new path as offsets from its start (leg1: k's empty run and service only, then
            standing at the pickup)."""
            if c == k:
                if leg1:
                    return run + [(dead, P), (dead + up, P)]
                if push_loaded:
                    return run + [(dead, P), (dead + up, P), (dead + up + hold, P), (dead + up + hold + flow, D)]
                return run + [(dead, P), (dead + up, P), (dead + up + flow, D)]
            return [(0.0, pos[c]), (abs(q[c] - pos[c]) / ve, q[c])]

        def track_bound(m, d, g, f):
            """The last start of path f (offsets) of mover m from which it would come within safety
            of d's trajectory, in direction g; None if it never would."""
            fg = [(u, g * x) for u, x in f]
            h = list(kn[d])
            fd = h[-1][0]
            if mv[d]:
                h = h + [(fd + abs(q[d] - h[-1][1]) / ve, q[d])]
            h = [(t, g * x - s) for t, x in h]
            X = max([_last_below(h, y) - u for u, y in fg] + [t - _first_above(fg, y) for t, y in h])
            if mv[d]:
                X = min(X, fd)         # d escapes at the empty speed, never slower than m
            return X

        if kind == "zone":
            run, stops = [], []
        for c in range(C):
            if c != k and mv[c]:
                cands.append((kn[c][2 - K][0], "knots"))
        # stations: arrive at a take no earlier than the first copy is there
        for i, (x, what, j) in enumerate(stops):
            if what == "take":
                if not avail[j]:
                    plan.feasible = False
                    plan.why_not.add("copy")
                else:
                    cands.append((min(avail[j]) - run[2 * i + 1][0], "copy"))
        for m, d, g in pairs:
            if not mv[m]:
                continue
            X = track_bound(m, d, g, path(m, leg1=push_loaded and m == k))
            if free[m] < X:
                cands.append((X, "track"))
        S, why = max(cands, key=lambda t: t[0])
        L2 = S + dead + up                      # A: when the loaded leg starts
        if push_loaded and kind != "zone":
            for m, d, g in pairs:
                if m == k:
                    L2 = max(L2, track_bound(m, d, g, [(0.0, P), (flow, D)]))
            if max_excess is not None and L2 - (S + dead + up) > max_excess + EPS:
                S, why = L2 - max_excess - dead - up, "excess"
            hold = L2 - (S + dead + up)
        # zones: every mover leaves a zone before it is blocked or enters only after
        own_zone = item - inst.n - len(opts["pauses"]) if kind == "zone" else -1
        # each (mover, zone) pair forbids the starts in an open interval (L, H); the start is the
        # least point >= S in none of them (as src/model_ext.cpp, in its closed form)
        movers = [c for c in range(C) if mv[c]]
        ivs = []                               # (L, H, target to - first)
        for c in range(C):
            if not mv[c]:
                continue
            f = path(c)
            for zi, z in enumerate(zones):
                if zi == own_zone:
                    continue
                iv = _inside(f, z["lo"], z["hi"], tail=cleared[zi])
                if iv is None:
                    continue
                L0, H0 = z["from"] + EPS - iv[1], z["to"] - EPS - iv[0]
                if c != k and free[c] >= H0:   # a push starts at max(S, free): never inside
                    continue
                ivs.append((L0 if c == k or free[c] <= L0 else -INF, H0, z["to"] - iv[0]))
        free_t = [t for _, _, t in ivs if not any(L < t < H for L, H, _ in ivs)]
        Sz = S
        for L, H, _ in ivs:
            if L < S < H:
                Sz = max(Sz, min(t for t in free_t if t > H))
        if Sz > S:
            S, why = Sz, "zone"
        if any(not (inst.minpos[c] - 1e-9 <= q[c] <= inst.maxpos[c] + 1e-9) for c in range(C)) or                 any(not (inst.minpos[k] - 1e-9 <= x <= inst.maxpos[k] + 1e-9) for x, _, _ in stops):
            plan.feasible = False                  # a push (or a zone's clearing) leaves a range
            plan.why_not.add("range")
        pick = S + dead
        end = pick + svc + hold + flow
        move, arrive = [S] * C, list(free)
        for c in range(C):
            if c == k:
                arrive[c] = end
                # absolute times summed as src/model_ext.cpp sums them (from the pick on)
                pts = [(S + u, x) for u, x in run] + [(pick, P), (pick + up, P)]
                t = pick + up
                if push_loaded:
                    t = t + hold
                    pts.append((t, P))
                pts.append((t + flow, D))
                if up < svc and end > pts[-1][0]:      # the dropoff service, standing at D
                    pts.append((end, D))
                kn[c] = kn[c][len(pts) - K:] + pts
            elif mv[c]:
                st = max(S, free[c])
                move[c], arrive[c] = st, st + abs(q[c] - pos[c]) / ve
                kn[c] = kn[c][2 - K:] + [(st, pos[c]), (arrive[c], q[c])]
                pts = [(st, pos[c]), (arrive[c], q[c])]
            else:
                continue
            for t, x in pts:
                if t > traj[c][-1][0] + 1e-12:
                    traj[c].append((t, x))
                else:
                    traj[c][-1] = (traj[c][-1][0], x)
            # the makespan: everything but a crane's own pause trip and pause
            if not (kind == "pause" and c == k):
                span = max(span, arrive[c])
        if kind == "act":
            last[k] = item
            end_of[item] = end
        for i, (x, what, j) in enumerate(stops):      # tool changes: records and copies
            t0, t1 = S + run[2 * i + 1][0], S + run[2 * i + 2][0]
            if what == "take" and avail[j]:
                avail[j].remove(min(avail[j]))
            elif what == "return":
                avail[j].append(t1)
            frm = tool[k] if what in ("change", "return") else -1
            to = j if what in ("change", "take") else -1
            if what == "take" and tool[k] >= 0 and not any(w == "return" for _, w, _ in stops):
                frm = tool[k]                          # a shared stop: return and take at once
                avail[frm].append(t1)
            plan.changes.append((k, t0, t1, x, frm, to))
        if kind != "zone" and need >= 0:
            tool[k] = need
        if kind == "zone":
            end = max([arrive[c] for c in movers], default=S)
            cleared[own_zone] = True
        if due > 0 and end > due + 1e-6:
            plan.feasible = False
            plan.why_not.add(kind if kind != "act" else "due")
        plan.steps.append(ExtStep(item, kind, -1 if k is None else k, S, pick, end, list(q), move, arrive, why))
        prevS = S
    plan.traj = traj
    plan.makespan = span
    return plan


def write_plan(path, inst, plan: ExtPlan) -> None:
    """The plan file of docs/extended-model.md."""
    N = inst.n
    out = [f"makespan {plan.makespan!r}"]
    for c, T in enumerate(plan.traj):
        out.append(f"traj {c} " + " ".join(f"{t!r} {x!r}" for t, x in T))
    for st in plan.steps:
        if st.kind == "act":
            out.append(f"act {st.item} {st.k} {st.pick!r} {st.end!r}")
        elif st.kind == "pause":
            out.append(f"pause {st.item - N} {st.k} {st.S!r} {st.pick!r} {st.end!r}")
    for c, t0, t1, x, frm, to in plan.changes:
        out.append(f"change {c} {t0!r} {t1!r} {x!r} {frm} {to}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
