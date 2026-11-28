"""The crane_run decoder in Python, plus an exact variant, for analysing where it loses time.

    from decode import decode
    plan = decode(inst, seq, asg, "entry")    # "strict", "entry" or "exact"

strict, entry  the rules of src/model.cpp, step by step (bench/vs_opt.py replays crane_run's
               plans with them and they must agree exactly).
track          the same moves as entry, but every crane's pending trajectory is kept as its last
               KNOTS breakpoints (time, position), and each moving crane m starts no earlier
               than the last start from which its path would still come within safety of its
               neighbour d's trajectory (exact, in closed form; src/model.cpp has the same rule).
               It never takes a window before the neighbour arrives, and a crane pushed while
               its kept knots would overflow waits until the oldest it needs has passed.
exact          the same moves (k to the pickup, service, to the dropoff; every other crane
               pushed just far enough, each pushed crane starting as soon as it is free), but
               the step starts at the earliest time from which the new moves are safe against
               every crane's whole trajectory so far, checked in continuous time. So it keeps
               the start order and the move pattern and drops only the compression of the
               history into a few state parts. Its start is searched on a grid of GRID s and
               refined, so it can miss a narrower window: its makespans are an upper bound on
               what that rule can do.

Each decoded step records why it starts when it does (`why`: order, ready, own, pred, zone,
safe), which bench/waits.py follows back from the makespan.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from cranedat import Inst

GRID = 1.0
EPS = 1e-6


@dataclass
class Step:
    a: int
    k: int
    S: float
    pick: float
    end: float
    pos: list[float]
    move: list[float]           # when each crane starts its move in this step (S if it doesn't move)
    arrive: list[float]         # when each crane ends its move in this step (its new free time if it moves)
    why: str                    # what bounds S
    src: int = -1               # the crane (own, zone, pred, push) the bound comes from
    off: float = 0.0            # S = (that crane's free time) - off
    setby: list[int] = field(default_factory=list)   # per crane, the step that set its free time before this step
    moved: list[bool] = field(default_factory=list)  # per crane, whether it moves in this step


@dataclass
class Plan:
    steps: list[Step] = field(default_factory=list)
    makespan: float = 0.0


def _targets(inst: Inst, k: int, P: float, D: float, pos: list[float]):
    s, C = inst.safety, inst.cranes
    mn, mx = min(P, D), max(P, D)
    q, nlo, nhi, mv = [], [], [], []
    for c in range(C):
        p = pos[c]
        if c == k:
            qc = D
            lo_, hi_ = min(p, mn), max(p, mx)
        else:
            qc = min(p, mn - (k - c) * s) if k > c else max(p, mx + (c - k) * s)
            lo_, hi_ = min(p, qc), max(p, qc)
        q.append(qc)
        nlo.append(lo_)
        nhi.append(hi_)
        mv.append(c == k or qc != p)
    return q, nlo, nhi, mv


def decode(inst: Inst, seq: list[int], asg: dict[int, int] | list[int], rule: str) -> Plan:
    C, s, v, svc = inst.cranes, inst.safety, inst.speed, inst.service
    r = inst.pick_share                # the share of the service at the pickup (src/model.cpp Sp)
    if r < 1 and rule not in ("track", "exact"):
        raise ValueError("a service split between pickup and dropoff needs the track or exact rule")
    pos = list(inst.init)
    free = [0.0] * C
    lo, hi = list(inst.init), list(inst.init)
    lead = [0.0] * C                  # follow: when the crane's last move enters its final straight leg
    last = [-1] * C
    setby = [-1] * C                  # the step that set free_c
    end_of: dict[int, float] = {}
    tr = [[(0.0, x)] for x in inst.init]   # exact: every crane's trajectory
    K = KNOTS + (1 if r < 1 else 0)   # as src/model.cpp rule 4: one more with the split service
    kn = [[(0.0, x)] * K for x in inst.init]   # track: each crane's last K breakpoints
    prevS = 0.0
    plan = Plan()
    for i, a in enumerate(seq):
        k = asg[a]
        P, D = inst.pickup[a], inst.dropoff[a]
        q, nlo, nhi, mv = _targets(inst, k, P, D, pos)
        dead = abs(P - pos[k]) / v
        flow = abs(D - P) / v
        cands = [(prevS, "order", -1, 0.0), (inst.ready[a] - dead, "ready", -1, 0.0)]
        if rule == "strict":
            for d in range(C):
                wait = mv[d] or (last[d] >= 0 and last[d] in inst.preds[a])
                why = "own" if d == k else ("pred" if not mv[d] else "push")
                if d + 1 < C and mv[d + 1] and nlo[d + 1] < hi[d] + s:
                    wait, why = True, (why if mv[d] else "zone")
                if d > 0 and mv[d - 1] and nhi[d - 1] > lo[d] - s:
                    wait, why = True, (why if mv[d] else "zone")
                if wait:
                    cands.append((free[d], why, d, 0.0))
        else:
            cands.append((free[k], "own", k, 0.0))
            for d in range(C):
                if last[d] >= 0 and last[d] in inst.preds[a]:
                    # track: the predecessor's own end (a later push of its crane doesn't count)
                    T = end_of[last[d]] if rule == "track" else free[d]
                    cands.append((T - dead, "pred", d, dead + free[d] - T))
        if rule in ("entry", "follow"):
            late = dead + svc
            for d in range(C):
                for m, toward in ((d - 1, +1), (d + 1, -1)):
                    if not (0 <= m < C) or not mv[m]:
                        continue
                    if toward > 0 and not (k <= m and nhi[m] > lo[d] - s):
                        continue
                    if toward < 0 and not (k >= m and nlo[m] < hi[d] + s):
                        continue
                    p = pos[m]
                    if toward > 0:
                        thr = lo[d] - s
                        tau = 0.0 if p >= thr else (late + (thr - P) / v if m == k and P < thr else (thr - p) / v)
                    else:
                        thr = hi[d] + s
                        tau = 0.0 if p <= thr else (late + (P - thr) / v if m == k and P > thr else (p - thr) / v)
                    # follow: a standing d is somewhere in its stretch only until its last leg starts
                    T = lead[d] if rule == "follow" and not mv[d] else free[d]
                    if free[m] + tau < T:
                        # as an offset from free_d, so that bench/waits.py can follow it back
                        cands.append((T - tau, "zone" if T == free[d] else "lead", d, tau + free[d] - T))
        if rule == "track":
            cands += _track_bounds(inst, kn, k, P, D, q, mv, dead, flow)
        # the largest bound; ties go to the first in the order own, pred, zone, push, order, ready
        rank = {"own": 0, "pred": 1, "zone": 2, "lead": 2, "track": 2, "knots": 3, "push": 3, "order": 4, "ready": 5}
        S, why, src, off = max(cands, key=lambda t: (t[0], -rank[t[1]]))
        if rule == "exact":
            S0 = S
            S = _earliest(inst, tr, S0, k, P, D, q, mv, free, dead, flow)
            if S > S0 + EPS:
                why, src, off = "safe", -1, 0.0
        pick = S + dead
        end = pick + svc + flow
        move, arrive = [S] * C, [free[c] for c in range(C)]
        for c in range(C):
            if c == k:
                arrive[c] = end
            elif mv[c]:
                st = S if rule == "strict" else max(S, free[c])
                move[c] = st
                arrive[c] = st + (nhi[c] - nlo[c]) / v
        step = Step(a, k, S, pick, end, list(q), move, arrive, why, src, off, list(setby), list(mv))
        plan.steps.append(step)
        # state update
        for c in range(C):
            if rule == "exact" and mv[c]:
                _extend(tr[c], *(_path_k(S, pos[k], P, D, dead, svc, flow, r) if c == k else _path_push(move[c], pos[c], q[c], v)))
            if rule == "track" and mv[c]:
                if c == k:
                    path = _path_k(S, pos[c], P, D, dead, svc, flow, r)
                    kn[c] = kn[c][len(path) - len(kn[c]):] + path
                else:
                    kn[c] = kn[c][2 - len(kn[c]):] + _path_push(move[c], pos[c], q[c], v)
            if c == k:
                free[c], lo[c], hi[c], last[c], setby[c] = end, nlo[c], nhi[c], a, i
                lead[c] = pick + svc
            elif mv[c]:
                if rule == "strict":
                    free[c] = max(free[c], S + (nhi[c] - nlo[c]) / v)
                    lo[c], hi[c] = nlo[c], nhi[c]
                else:
                    if free[c] > S:
                        lo[c], hi[c] = min(nlo[c], lo[c]), max(nhi[c], hi[c])
                    else:
                        lo[c], hi[c] = nlo[c], nhi[c]
                    free[c] = arrive[c]
                    lead[c] = move[c]
                setby[c] = i
            elif rule == "strict" and S > free[c]:
                free[c], setby[c] = S, i       # strict: a standing crane is not free before S
            pos[c] = q[c]
        end_of[a] = end
        prevS = S
    plan.makespan = max(free)
    return plan


KNOTS = 8
INF = 1e18


def _last_below(h, y, v):
    """The last time the piecewise-linear h (knots, constant after the last) is below y."""
    best = -INF
    for (t0, x0), (t1, x1) in zip(h, h[1:]):
        if x1 < y:
            best = max(best, t1)
        elif x0 < y:
            best = max(best, t0 + (y - x0) / v)
    assert h[-1][1] >= y - 1e-9, "a target within safety of the neighbour's final position"
    return best


def _first_above(f, y, v):
    """The first offset at which the path f (offsets, constant after the last) is above y."""
    best = INF
    for (u0, x0), (u1, x1) in zip(f, f[1:] + [f[-1]]):
        if x0 > y:
            best = min(best, u0)
        elif x1 > y:
            best = min(best, u0 + (y - x0) / v)
    return best


def _track_bounds(inst, kn, k, P, D, q, mv, dead, flow):
    """track: the bounds on S. For each neighbour pair, the crane nearer k (m) moves towards the
    other (d), or the pair doesn't move. In m's direction (sign g), m's new path f (offsets
    from its start) must stay at least safety behind d's trajectory h: g x_m(t) <= g x_d(t) - s.
    Its start must be later than every start t - u with f(u) > h(t); the latest one is at a
    knot of f or of h. If d is pushed too, its push starts at max(S, free_d), and from
    S >= free_d on it moves away at full speed, so the bound is at most free_d. A pushed m
    starts at max(S, free_m), so it bounds S only if it is later than free_m."""
    C, v, s, svc = inst.cranes, inst.speed, inst.safety, inst.service
    out = []
    for c in range(C):
        if c != k and mv[c]:          # pushed: the knots it keeps must start no later than S
            out.append((kn[c][2 - len(kn[c])][0], "knots", c, kn[c][-1][0] - kn[c][2 - len(kn[c])][0]))
    for c in range(C - 1):
        m, d, g = (c, c + 1, 1.0) if k <= c else (c + 1, c, -1.0)
        if not mv[m]:
            continue
        pm = kn[m][-1][1]
        if m == k:     # standing at D after the last knot (the dropoff service) is implied
            up = inst.pick_share * svc if inst.pick_share < 1 else svc
            f = [(0.0, pm), (dead, P), (dead + up, P), (dead + up + flow, D)]
        else:
            f = [(0.0, pm), (abs(q[m] - pm) / v, q[m])]
        f = [(u, g * x) for u, x in f]
        h = list(kn[d])
        fd = h[-1][0]
        if mv[d]:
            h = h + [(fd + abs(q[d] - h[-1][1]) / v, q[d])]
        h = [(t, g * x - s) for t, x in h]
        X = max([_last_below(h, y, v) - u for u, y in f] + [t - _first_above(f, y, v) for t, y in h])
        if mv[d]:
            X = min(X, fd)
        if kn[m][-1][0] < X:
            out.append((X, "track", d, fd - X))
    return out


def _path_k(S, p, P, D, dead, svc, flow, r=1.0):
    """k's path: to P, the pickup service (r of the service), the loaded move, and (r < 1) the
    rest of the service standing at D."""
    if r < 1:
        up = r * svc
        return [(S, p), (S + dead, P), (S + dead + up, P), (S + dead + up + flow, D), (S + dead + svc + flow, D)]
    return [(S, p), (S + dead, P), (S + dead + svc, P), (S + dead + svc + flow, D)]


def _path_push(st, p, q, v):
    return [(st, p), (st + abs(q - p) / v, q)]


def _extend(T, *pts):
    for t, x in pts:
        if t > T[-1][0] + 1e-12:
            T.append((t, x))
        else:
            T[-1] = (T[-1][0], x)


def _at(T, t):
    if t <= T[0][0]:
        return T[0][1]
    for (t0, x0), (t1, x1) in zip(T, T[1:]):
        if t <= t1:
            return x1 if t1 <= t0 else x0 + (x1 - x0) * (t - t0) / (t1 - t0)
    return T[-1][1]


def _safe(inst, tr, S, k, P, D, q, mv, free, dead, flow) -> bool:
    """Are the new moves from S safe against every trajectory (and each other)?"""
    C, v, s, svc = inst.cranes, inst.speed, inst.safety, inst.service
    new = []
    for c in range(C):
        T = list(tr[c])
        if mv[c]:
            pts = _path_k(S, T[-1][1], P, D, dead, svc, flow, inst.pick_share) if c == k else _path_push(max(S, free[c]), T[-1][1], q[c], v)
            _extend(T, *pts)
        new.append(T)
    times = sorted({t for T in new for t, _ in T if t >= S - EPS})
    for t in times:
        xs = [_at(T, t) for T in new]
        for c in range(C - 1):
            if (mv[c] or mv[c + 1]) and xs[c + 1] - xs[c] < s - EPS:
                return False
    return True


def _earliest(inst, tr, S0, k, P, D, q, mv, free, dead, flow) -> float:
    if _safe(inst, tr, S0, k, P, D, q, mv, free, dead, flow):
        return S0
    top = max([S0] + free)
    t = S0
    while t < top:
        t = min(top, t + GRID)
        if _safe(inst, tr, t, k, P, D, q, mv, free, dead, flow):
            lo_, hi_ = t - GRID, t          # refine down to 0.01 s, assuming one change in the cell
            while hi_ - lo_ > 0.01:
                mid = 0.5 * (lo_ + hi_)
                if _safe(inst, tr, mid, k, P, D, q, mv, free, dead, flow):
                    hi_ = mid
                else:
                    lo_ = mid
            return hi_
    return top


def plan_rows(inst: Inst, plan: Plan):
    """Trajectories of a decoded plan in bench/trajcheck.py's format: rows (t, positions) at
    every breakpoint of every crane, and (activity, crane, pick) per activity."""
    C, v, svc = inst.cranes, inst.speed, inst.service
    tr = [[(0.0, x)] for x in inst.init]
    pos = list(inst.init)
    for st in plan.steps:
        P, D = inst.pickup[st.a], inst.dropoff[st.a]
        for c in range(C):
            if c == st.k:
                _extend(tr[c], *_path_k(st.S, pos[c], P, D, st.pick - st.S, svc, abs(D - P) / v, inst.pick_share))
            elif st.pos[c] != pos[c]:
                _extend(tr[c], *_path_push(st.move[c], pos[c], st.pos[c], v))
            pos[c] = st.pos[c]
    times = sorted({t for T in tr for t, _ in T})
    rows = [(t, [_at(T, t) for T in tr]) for t in times]
    acts = [(st.a, st.k, st.pick) for st in plan.steps]
    return rows, acts
