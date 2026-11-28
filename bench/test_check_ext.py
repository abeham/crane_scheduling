"""Tests of bench/check_ext.py on tiny hand-made instances and plans.

    python bench/test_check_ext.py

Every negative case is one change to a plan that passes, and asserts the tag of the violation
it should cause ([speed], [zone], ...), so a plan that fails for an incidental reason is noticed.

The base instance: two cranes, safety 10, speed 1, service 2. Crane 0 starts at 10 in [0, 90],
crane 1 at 90 in [10, 100]. Activity 0: 20 -> 30, activity 1: 70 -> 60. The base plan: crane 0
reaches 20 at 10, serves to 12, carries to 30 by 22; crane 1 reaches 70 at 20, serves to 22,
carries to 60 by 32. Makespan 32.
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_ext import check, read_instance, read_plan  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="check_ext_"))
_count = 0


def dat(P, D, ready=None, due=None, init=(10, 90), mn=(0, 10), mx=(90, 100), allowed=None, prec=None,
        L=100, s=10, v=1, svc=2) -> Path:
    """Write an instance in the base .dat format (README "Instance format")."""
    global _count
    _count += 1
    n, C = len(P), len(init)
    ready = ready or [0] * n
    due = due or [0] * n
    prec = prec or [[0] * n for _ in range(n)]
    rows = [[n, C, L, s, v, svc], P, D, ready, due, init, mn, mx]
    if allowed is not None:
        rows += allowed
    rows += prec
    path = TMP / f"inst{_count}.dat"
    path.write_text("\n".join(" ".join(str(x) for x in r) for r in rows) + "\n")
    return path


def run(inst: Path, opts: dict, *lines: str):
    """(sorted tags, errors, makespan, plain) of a plan given as lines."""
    global _count
    _count += 1
    path = TMP / f"plan{_count}.txt"
    path.write_text("# test plan\n" + "\n".join(lines) + "\n")
    err, ms, plain = check(read_instance(inst), opts, read_plan(path))
    return sorted({e.split("]")[0] + "]" for e in err}), err, ms, plain


def ok(inst, opts, *lines, ms=None, plain=None):
    tags, err, m, p = run(inst, opts, *lines)
    assert err == [], err
    if ms is not None:
        assert abs(m - ms) < 1e-9, (m, ms)
    if plain is not None:
        assert abs(p - plain) < 1e-9, (p, plain)
    return m, p


def bad(inst, opts, want: str, *lines, only=True):
    """The plan fails with tag `want` (and, if `only`, with no other tag)."""
    tags, err, _, _ = run(inst, opts, *lines)
    assert want in tags, (want, err)
    if only:
        assert tags == [want], (want, err)


def bad_opts(inst, opts):
    try:
        check(read_instance(inst), opts, read_plan(_empty_plan()))
    except ValueError:
        return
    raise AssertionError(f"options accepted: {opts}")


def _empty_plan() -> Path:
    path = TMP / "empty.txt"
    path.write_text("makespan 0\n")
    return path


BASE = dat([20, 70], [30, 60])
T0 = "traj 0 0 10 10 20 12 20 22 30"
T1 = "traj 1 0 90 20 70 22 70 32 60"
A0 = "act 0 0 10 22"
A1 = "act 1 1 20 32"
M = "makespan 32"
PLAN = [M, T0, T1, A0, A1]

TESTS = []


def test(f):
    TESTS.append(f)
    return f


# ---- base rules

@test
def base_valid():
    ok(BASE, {}, *PLAN, ms=32, plain=32)


@test
def base_makespan():
    bad(BASE, {}, "[makespan]", "makespan 31", T0, T1, A0, A1)
    bad(BASE, {}, "[makespan]", T0, T1, A0, A1)            # no makespan line


@test
def base_safety():
    # crane 1 comes down to 35 by 57 while crane 0 stands at 30
    bad(BASE, {}, "[safety]", "makespan 57", T0, T1 + " 57 35", A0, A1)
    ok(BASE, {}, "makespan 62", T0, T1 + " 62 40", A0, A1)  # down to exactly 10 apart


# ---- the pickup share of the service: BASE's service is 2, half at each end with 0.5
T0S = "traj 0 0 10 10 20 11 20 21 30"     # at 20 over [10, 11], to 30 by 21, there over [21, 22]
T1S = "traj 1 0 90 20 70 21 70 31 60"
SPLIT = {"pickup_share": 0.5}


@test
def split_valid():
    ok(BASE, SPLIT, M, T0S, T1S, A0, A1, ms=32, plain=32)


@test
def split_negative():
    # a plan with the whole service at the pickup is not one with half of it at the dropoff ...
    bad(BASE, SPLIT, "[service]", *PLAN, only=False)
    # ... and the reverse
    bad(BASE, {}, "[service]", M, T0S, T1S, A0, A1, only=False)
    # leaving the dropoff before the drop
    bad(BASE, SPLIT, "[service]", M, "traj 0 0 10 10 20 11 20 21 30 22 29", T1S, A0, A1, only=False)


@test
def split_options():
    bad_opts(BASE, {"pickup_share": 1.5})
    bad_opts(BASE, {"pickup_share": -0.1})
    ok(BASE, {"pickup_share": 1}, *PLAN)


@test
def base_speed():
    bad(BASE, {}, "[speed]", M, "traj 0 0 10 5 20 12 20 22 30", T1, A0, A1)       # 10 in 5 s
    ok(BASE, {}, M, "traj 0 0 10 5 15 10 20 12 20 22 30", T1, A0, A1)              # 1 per s
    bad(BASE, {}, "[speed]", M, "traj 0 0 10 10 20 12 20 22 30 22 31", T1, A0, A1)  # a jump


@test
def base_range_and_start():
    bad(BASE, {}, "[range]", "makespan 44", "traj 0 0 10 11 -1 32 20 34 20 44 30", T1, "act 0 0 32 44", A1)
    bad(BASE, {}, "[traj]", M, "traj 0 0 11 10 20 12 20 22 30", T1, A0, A1)


@test
def base_service():
    # crane 0 wanders off the pickup during the service
    bad(BASE, {}, "[service]", M, "traj 0 0 10 10 20 11 21 12 20 22 30", T1, A0, A1)
    # the loaded leg doesn't reach the dropoff at drop
    bad(BASE, {}, "[loaded]", M, "traj 0 0 10 10 20 12 20 22 29", T1, A0, A1)


@test
def base_activities():
    bad(BASE, {}, "[act]", M, T0, T1, A0)                             # activity 1 missing
    bad(BASE, {}, "[act]", M, T0, T1, A0, A1, A1)                     # twice
    only1 = dat([20, 70], [30, 60], allowed=[[0, 1], [0, 1]])         # activity 0: crane 1 only
    bad(only1, {}, "[act]", *PLAN)
    ok(dat([20, 70], [30, 60], allowed=[[1, 0], [0, 1]]), {}, *PLAN)


@test
def base_allowed_hole():
    # three cranes; activity 0 allowed on cranes 0 and 2 only, so crane 1 is not allowed
    inst = dat([50], [55], init=(10, 30, 90), mn=(0, 10, 20), mx=(80, 90, 100), allowed=[[1, 0, 1]])
    plan = ["makespan 27", "traj 0 0 10", "traj 2 0 90", "act 0 1 20 27"]
    bad(inst, {}, "[act]", *plan[:3], "traj 1 0 30 20 50 22 50 27 55", plan[3])
    ok(inst, {}, "makespan 47", "traj 0 0 10", "traj 1 0 30", "traj 2 0 90 40 50 42 50 47 55", "act 0 2 40 47")


@test
def base_ready_due():
    ok(dat([20, 70], [30, 60], ready=[10, 20]), {}, *PLAN)
    bad(dat([20, 70], [30, 60], ready=[0, 21]), {}, "[ready]", *PLAN)
    ok(dat([20, 70], [30, 60], due=[22, 0]), {}, *PLAN)
    bad(dat([20, 70], [30, 60], due=[21, 0]), {}, "[due]", *PLAN)


@test
def base_precedence():
    inst = dat([20, 70], [30, 60], prec=[[0, 0], [1, 0]])             # 1 after 0
    bad(inst, {}, "[prec]", *PLAN)
    ok(inst, {}, "makespan 34", T0, "traj 1 0 90 20 70 24 70 34 60", A0, "act 1 1 22 34")


@test
def base_overlap():
    # crane 0 does both activities: 1 is picked before 0 is dropped
    inst = dat([20, 40], [30, 50], init=(10, 90))
    ok(inst, {}, "makespan 44", "traj 0 0 10 10 20 12 20 22 30 32 40 34 40 44 50", "traj 1 0 90",
       "act 0 0 10 22", "act 1 0 32 44")
    bad(inst, {}, "[overlap]", "makespan 44", "traj 0 0 10 10 20 12 20 22 30 32 40 34 40 44 50", "traj 1 0 90",
        "act 0 0 10 22", "act 1 0 21 44", only=False)


# ---- C. speeds

LOW0 = {"speed": {"loaded_by_activity": [0.5, 1]}}


@test
def speed_loaded():
    slow = "traj 0 0 10 10 20 12 20 32 30"
    ok(BASE, LOW0, M, slow, T1, "act 0 0 10 32", A1)
    # at full empty speed while loaded: drop not at the loaded speed's time, and too fast
    bad(BASE, LOW0, "[loaded]", *PLAN, only=False)
    bad(BASE, {**LOW0, "push_loaded": True}, "[speed]", *PLAN)
    ok(BASE, {"speed": {"empty": 2, "loaded": 1}}, *PLAN)


@test
def speed_breakpoints_off_the_events():
    # one segment through pick + service and drop: 20 at 12 to 35 at 42; at 32 it is at 30
    opts = {**LOW0, "push_loaded": True}
    ok(BASE, opts, "makespan 42", "traj 0 0 10 10 20 12 20 42 35", T1, "act 0 0 10 32", A1)
    # the same at speed 1: the loaded part (12 to 22) is too fast
    bad(BASE, opts, "[speed]", "makespan 37", "traj 0 0 10 10 20 12 20 37 45", T1, "act 0 0 10 22", A1)
    # a segment through drop at 0.8: its loaded part is too fast, though its empty part is not
    bad(BASE, opts, "[speed]", "makespan 37", "traj 0 0 10 10 20 12 20 37 40", T1, "act 0 0 10 24.5", A1)


@test
def speed_validation():
    bad_opts(BASE, {"speed": {"empty": 1, "loaded": 1.5}})
    bad_opts(BASE, {"speed": {"loaded_by_activity": [0.5]}})
    bad_opts(BASE, {"speed": {"loaded_by_activity": [0.5, 2]}})
    bad_opts(BASE, {"speed": {"empty": 0}})
    bad_opts(BASE, {"sped": {}})


# ---- A. push_loaded, B. max_excess_loaded

WAIT = ["makespan 32", "traj 0 0 10 10 20 12 20 17 25 20 25 25 30", T1, "act 0 0 10 25", A1]  # waits 3 s loaded
BACK = ["makespan 32", "traj 0 0 10 10 20 12 20 14 18 26 30", T1, "act 0 0 10 26", A1]        # moves back loaded


@test
def push_loaded():
    ok(BASE, {"push_loaded": True}, *WAIT)
    ok(BASE, {"push_loaded": True}, *BACK)
    bad(BASE, {}, "[loaded]", *WAIT)
    bad(BASE, {"push_loaded": False}, "[loaded]", *BACK)
    # straight, but the drop time is not the one of full speed (and so too fast)
    bad(BASE, {}, "[loaded]", M, "traj 0 0 10 10 20 12 20 24 30", T1, "act 0 0 10 24", A1)
    bad_opts(BASE, {"push_loaded": 1})


@test
def max_excess():
    ok(BASE, {"push_loaded": True, "max_excess_loaded": 3}, *WAIT)
    bad(BASE, {"push_loaded": True, "max_excess_loaded": 2}, "[excess]", *WAIT)
    bad(BASE, {"push_loaded": True, "max_excess_loaded": 3}, "[excess]", *BACK)   # excess 4
    ok(BASE, {"max_excess_loaded": 0}, *PLAN)
    bad_opts(BASE, {"max_excess_loaded": -1})


# ---- D. tools

PC = {"tools": {"types": ["m", "p"], "required": [0, -1], "initial": [1, 1], "change_time": 3,
                "mode": "per_crane", "per_crane": [[15, 15], [85, 85]]}}
TC0 = "traj 0 0 10 5 15 8 15 13 20 15 20 25 30"
PC_PLAN = ["makespan 32", TC0, T1, "act 0 0 13 25", A1, "change 0 5 8 15 1 0"]


@test
def tools_per_crane():
    ok(BASE, PC, *PC_PLAN)
    bad(BASE, PC, "[tool]", "makespan 32", TC0, T1, "act 0 0 13 25", A1)                       # no change
    bad(BASE, PC, "[tool]", *PC_PLAN[:-1], "change 0 5 8 15 1 1")                            # wrong tool
    bad(BASE, PC, "[tool]", *PC_PLAN[:-1], "change 0 5 8 15 0 0")                            # from 0, carries 1
    bad(BASE, PC, "[change]", *PC_PLAN[:-1], "change 0 5 7 15 1 0")                          # too short
    moved = {"tools": {**PC["tools"], "per_crane": [[16, 16], [85, 85]]}}
    bad(BASE, moved, "[change]", *PC_PLAN)                                                    # wrong position
    bad(BASE, PC, "[still]", "makespan 32", "traj 0 0 10 5 15 6 16 7 15 8 15 13 20 15 20 25 30", T1,
        "act 0 0 13 25", A1, "change 0 5 8 15 1 0")                                          # moves while changing
    # the change after the pick: wrong tool during the activity, and the change overlaps it
    bad(BASE, PC, "[tool]", *PC_PLAN[:-1], "change 0 14 17 15 1 0", only=False)
    bad(BASE, {}, "[change]", *PC_PLAN)                                                       # no tools option
    # change_time 0: a change at the pick instant counts for the activity
    zero = {"tools": {**PC["tools"], "change_time": 0, "per_crane": [[20, 20], [85, 85]]}}
    ok(BASE, zero, *PLAN, "change 0 10 10 20 1 0")
    bad(BASE, zero, "[tool]", *PLAN, "change 0 12 12 20 1 0", only=False)      # after the pick
    bad(BASE, PC, "[change]", "makespan 32", "traj 0 0 10 10 20 12 20 22 30", T1, A0, A1,
        "change 0 -3 0 10 1 0", only=False)                                    # before time 0


@test
def tools_validation():
    t = PC["tools"]
    bad_opts(BASE, {"tools": {**t, "required": [0]}})
    bad_opts(BASE, {"tools": {**t, "required": [0, 2]}})
    bad_opts(BASE, {"tools": {**t, "initial": [0, 1, 1]}})
    bad_opts(BASE, {"tools": {**t, "per_crane": [[15], [85]]}})
    bad_opts(BASE, {"tools": {**t, "mode": "both"}})
    bad_opts(BASE, {"tools": {**t, "change_time": -1}})


# Stations: crane 0 takes type 0 at 30 (20 to 23), backs off to 10 by 43; crane 1 follows 20
# behind, takes type 0 at 30 (43 to 46), then does activity 0: 60 -> 70.
ST_INST = dat([60], [70], init=(10, 50))


def st_opts(copies0, pos1=30.0):
    return {"tools": {"types": ["a", "b"], "required": [0], "initial": [-1, -1], "change_time": 3,
                      "mode": "stations", "stations": [{"type": 0, "pos": 30, "copies": copies0},
                                                       {"type": 1, "pos": pos1, "copies": 1}]}}


ST_C0 = "traj 0 0 10 20 30 23 30 43 10"
ST_C1 = "traj 1 0 50 23 50 43 30 46 30 76 60 78 60 88 70"
ST_PLAN = ["makespan 88", ST_C0, ST_C1, "act 0 1 76 88", "change 0 20 23 30 -1 0", "change 1 43 46 30 -1 0"]


@test
def tools_stations():
    ok(ST_INST, st_opts(2), *ST_PLAN)
    bad(ST_INST, st_opts(1), "[copies]", *ST_PLAN)                       # the second take finds none
    apart = st_opts(2, pos1=31)
    apart["tools"]["initial"] = [-1, 1]
    bad(ST_INST, apart, "[station]", *ST_PLAN[:-1], "change 1 43 46 30 1 0")  # shared stop, stations apart
    bad(ST_INST, st_opts(2), "[tool]", *ST_PLAN[:-1], "change 1 43 46 30 -1 1", only=False)  # takes b, needs a
    # the second crane "stops" at the station while the first is there (its trajectory isn't)
    bad(ST_INST, st_opts(2), "[station]", *ST_PLAN[:-1], "change 1 21 24 30 -1 0", only=False)
    # a return then a take of the same copy at a shared stop
    one = dat([60], [70], init=(10, 50), mn=(0, 10), mx=(90, 100))
    opts = st_opts(1)
    opts["tools"]["initial"] = [-1, 0]
    ok(one, opts, "makespan 88", "traj 0 0 10", ST_C1, "act 0 1 76 88",
       "change 1 43 46 30 0 0")
    # crane 0 returns its copy at 30 (ends at 23); crane 1's take at 43 finds it
    opts = st_opts(0)
    opts["tools"]["initial"] = [0, -1]
    ok(ST_INST, opts, "makespan 88", ST_C0, ST_C1, "act 0 1 76 88", "change 0 20 23 30 0 -1", "change 1 43 46 30 -1 0")
    bad(ST_INST, st_opts(0), "[copies]", *ST_PLAN, only=False)


# ---- E. pauses

P0 = {"pauses": [{"crane": 0, "pos": 30, "duration": 5, "earliest": 25, "latest_end": 40}]}
P1 = {"pauses": [{"crane": 1, "pos": 80, "duration": 10, "earliest": 0, "latest_end": 100}]}
T1P = T1 + " 52 80 62 80"


@test
def pauses():
    ok(BASE, P0, *PLAN, "pause 0 0 22 25 30")
    bad(BASE, P0, "[pause]", *PLAN)                                          # not taken
    bad(BASE, P0, "[pause]", *PLAN, "pause 0 0 22 25 29")                    # too short
    bad(BASE, P0, "[pause]", *PLAN, "pause 0 0 22 23 28")                    # before its window
    bad(BASE, P0, "[pause]", *PLAN, "pause 0 1 22 25 30", only=False)        # wrong crane
    bad(BASE, P0, "[pause]", *PLAN, "pause 0 0 26 25 30")                    # trip starts after the pause
    bad(BASE, P0, "[pause]", *PLAN, "pause 0 0 20 25 30")                    # trip during activity 0
    bad(BASE, P0, "[still]", "makespan 32", T0 + " 26 30 28 31", T1, A0, A1, "pause 0 0 22 25 30")  # moves
    late = {"pauses": [{**P1["pauses"][0], "latest_end": 55}]}
    bad(BASE, late, "[pause]", M, T0, T1P, A0, A1, "pause 0 1 32 52 62")     # ends after latest_end
    bad_opts(BASE, {"pauses": [{"crane": 0, "pos": 30, "duration": 20, "earliest": 25, "latest_end": 40}]})
    bad_opts(BASE, {"pauses": [{"crane": 2, "pos": 30, "duration": 5}]})


@test
def pause_after_last_activity():
    # crane 1 drives to 80 after its last drop and pauses there: makespan 32, plain 62
    m, p = ok(BASE, P1, M, T0, T1P, A0, A1, "pause 0 1 32 52 62", ms=32, plain=62)
    assert p > m
    bad(BASE, P1, "[makespan]", "makespan 62", T0, T1P, A0, A1, "pause 0 1 32 52 62")
    # a move after the pause counts
    ok(BASE, P1, "makespan 72", T0, T1P + " 72 70", A0, A1, "pause 0 1 32 52 62", ms=72, plain=72)
    # a give-way move (to 65 by 37) after the drop and before the trip starts counts
    ok(BASE, P1, "makespan 37", T0, T1 + " 37 65 52 80 62 80", A0, A1, "pause 0 1 37 52 62", ms=37)
    # ... and every breakpoint does, also one where the crane only stands: trip from 40
    ok(BASE, P1, "makespan 40", T0, T1 + " 37 65 40 65 55 80 65 80", A0, A1, "pause 0 1 40 55 65", ms=40)
    # the plan chooses trip_start: declared from 32, the give-way move is part of the trip
    ok(BASE, P1, "makespan 32", T0, T1 + " 37 65 52 80 62 80", A0, A1, "pause 0 1 32 52 62", ms=32)
    # a neighbour pushed by a pause trip counts: crane 0 drives to 55 by 47 and pauses to 52;
    # crane 1 (done at 32, at 60) gives way to 65 between 42 and 47
    push = {"pauses": [{"crane": 0, "pos": 55, "duration": 5}]}
    ok(BASE, push, "makespan 47", T0 + " 47 55 52 55", T1 + " 42 60 47 65", A0, A1, "pause 0 0 22 47 52",
       ms=47, plain=52)


# ---- F. zones

def zone(lo, hi, fr, to):
    return {"zones": [{"lo": lo, "hi": hi, "from": fr, "to": to}]}


@test
def zones():
    ok(BASE, zone(40, 50, 0, 100), *PLAN)
    # crane 1 crosses (79, 81) in [5, 15]: 85 at 5, 75 at 15, no breakpoint in the window
    bad(BASE, zone(79, 81, 5, 15), "[zone]", *PLAN)
    # the same segment crosses before the window [20, 30): fine
    ok(BASE, zone(79, 81, 20, 30), *PLAN)
    # a breakpoint inside the zone during the window
    bad(BASE, zone(65, 75, 15, 16), "[zone]", *PLAN)
    # standing exactly at lo is allowed: crane 0 stops at 30
    ok(BASE, zone(30, 40, 22, 100), *PLAN)
    # the window is half-open: crane 1 is inside (55, 75) from 15 but the window ends at 15
    ok(BASE, zone(55, 75, 0, 15), *PLAN)
    bad_opts(BASE, zone(50, 40, 0, 1))


@test
def zones_and_pauses():
    # crane 0 pauses at 30 in [25, 30]; zone (25, 35) blocked in [25, 30): allowed
    ok(BASE, {**P0, **zone(25, 35, 25, 30)}, *PLAN, "pause 0 0 22 25 30")
    # blocked from 24: crane 0 is at 30 before its pause starts
    bad(BASE, {**P0, **zone(25, 35, 24, 30)}, "[zone]", *PLAN, "pause 0 0 22 25 30")
    # blocked to 31: crane 0 is still at 30 after its pause ends
    bad(BASE, {**P0, **zone(25, 35, 25, 31)}, "[zone]", *PLAN, "pause 0 0 22 25 30")


# ---- the command line

@test
def command_line():
    script = Path(__file__).resolve().parent / "check_ext.py"
    plan = TMP / "cli_plan.txt"
    plan.write_text("\n".join(PLAN) + "\n")
    wrong = TMP / "cli_wrong.txt"
    wrong.write_text("\n".join(["makespan 30"] + PLAN[1:]) + "\n")
    badopts = TMP / "cli_bad.json"
    badopts.write_text('{"speed": {"loaded": 5}}')
    goodopts = TMP / "cli_good.json"
    goodopts.write_text('{"push_loaded": true}')

    def cli(*args):
        r = subprocess.run([sys.executable, str(script), *map(str, args)], capture_output=True, text=True)
        return r.returncode, r.stdout.strip().splitlines()

    code, out = cli(BASE, "-", plan)
    assert code == 0 and out[-1] == "CHECK ok makespan 32 plain 32", (code, out)
    code, out = cli(BASE, goodopts, plan)
    assert code == 0, (code, out)
    code, out = cli(BASE, "-", wrong)
    assert code == 2 and re.fullmatch(r"CHECK FAILED makespan 32 plain 32", out[-1]) and out[0].startswith("[makespan]"), out
    code, _ = cli(BASE, badopts, plan)
    assert code == 1
    code, _ = cli(BASE, "-", TMP / "missing.txt")
    assert code == 1
    garbled = TMP / "cli_garbled.txt"
    garbled.write_text("traj 0 0 10 x\n")
    code, _ = cli(BASE, "-", garbled)
    assert code == 1


if __name__ == "__main__":
    failed = 0
    for f in TESTS:
        try:
            f()
            print(f"ok      {f.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAILED  {f.__name__}: {e}")
    print(f"{len(TESTS) - failed} of {len(TESTS)} passed")
    sys.exit(1 if failed else 0)
