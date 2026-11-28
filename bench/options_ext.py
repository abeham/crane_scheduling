"""Read and validate the options file of the extended crane model (docs/extended-model.md).

The options live in a JSON sidecar next to the base instance: `x.dat` -> `x.options.json`.
`load_options` fills every default of the specification and checks the options against the
instance; a broken file raises ValueError with the offending key in the message.

    python bench/options_ext.py <instance.dat> [<options.json> | -]    print the filled options

Filled form (every key present):

    pickup_share       float in [0, 1] (the share of the service at the pickup; default 1)
    speed              {"empty": float, "loaded": float, "loaded_by_activity": [float] * N}
    push_loaded        bool
    max_excess_loaded  float | None
    tools              None | {"types", "required" [N], "initial" [C], "change_time", "mode",
                               "per_crane" [C][T] | None, "stations" [T] (index = type) | None}
    pauses             [{"crane", "pos", "duration", "earliest", "latest_end"}]   (latest_end inf: none)
    zones              [{"lo", "hi", "from", "to"}]
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cranedat import Inst, read_dat  # noqa: E402

SUFFIX = ".options.json"
TOP_KEYS = {"pickup_share", "speed", "push_loaded", "max_excess_loaded", "tools", "pauses", "zones"}
SPEED_KEYS = {"empty", "loaded", "loaded_by_activity"}
TOOL_KEYS = {"types", "required", "initial", "change_time", "mode", "per_crane", "stations"}
STATION_KEYS = {"type", "pos", "copies"}
PAUSE_KEYS = {"crane", "pos", "duration", "earliest", "latest_end"}
ZONE_KEYS = {"lo", "hi", "from", "to"}
EPS = 1e-9


def find_options(dat_path: Path | str) -> Path | None:
    """The sidecar of an instance (same stem, `.options.json`) if it exists."""
    p = Path(dat_path)
    side = p.with_name(p.stem + SUFFIX)
    return side if side.is_file() else None


def _num(x, what: str, lo: float | None = None, positive: bool = False) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ValueError(f"{what}: expected a finite number, got {x!r}")
    if positive and x <= 0:
        raise ValueError(f"{what}: must be > 0, got {x!r}")
    if lo is not None and x < lo:
        raise ValueError(f"{what}: must be >= {lo:g}, got {x!r}")
    return float(x)


def _int(x, what: str, lo: int, hi: int) -> int:
    if isinstance(x, bool) or not isinstance(x, int):
        raise ValueError(f"{what}: expected an integer, got {x!r}")
    if not lo <= x <= hi:
        raise ValueError(f"{what}: must be in {lo}..{hi}, got {x}")
    return x


def _list(x, what: str, size: int | None = None) -> list:
    if not isinstance(x, list):
        raise ValueError(f"{what}: expected a list, got {type(x).__name__}")
    if size is not None and len(x) != size:
        raise ValueError(f"{what}: expected {size} entries, got {len(x)}")
    return x


def _dict(x, what: str, keys: set[str]) -> dict:
    if not isinstance(x, dict):
        raise ValueError(f"{what}: expected an object, got {type(x).__name__}")
    bad = set(x) - keys
    if bad:
        raise ValueError(f"{what}: unknown keys {sorted(bad)} (known: {sorted(keys)})")
    return x


def _need(d: dict, key: str, what: str):
    if key not in d:
        raise ValueError(f"{what}: missing key '{key}'")
    return d[key]


def _in_range(inst: Inst, c: int, x: float, what: str) -> None:
    if not inst.minpos[c] - EPS <= x <= inst.maxpos[c] + EPS:
        raise ValueError(f"{what}: position {x:g} outside crane {c}'s range [{inst.minpos[c]:g}, {inst.maxpos[c]:g}]")


def _on_rail(inst: Inst, x: float, what: str) -> None:
    if not -EPS <= x <= inst.length + EPS:
        raise ValueError(f"{what}: position {x:g} outside the rail [0, {inst.length:g}]")


def can_clear(inst: Inst, lo: float, hi: float) -> bool:
    """Is there a configuration (ranges, order, safety) with no crane strictly inside (lo, hi)?
    Cranes 0..k-1 left of lo, k..C-1 right of hi, packed as far left as their ranges allow."""
    C, s = inst.cranes, inst.safety
    for k in range(C + 1):
        x, ok = -math.inf, True
        for c in range(C):
            x = max(inst.minpos[c], x + s)
            if c == k:
                x = max(x, hi)
            if x > inst.maxpos[c] + EPS or (c < k and x > lo + EPS):
                ok = False
                break
        if ok:
            return True
    return False


def load_options(path: Path | str | None, inst: Inst | Path | str) -> dict:
    """The filled, validated options of `inst` (an Inst or a .dat path). `path` None or "-":
    no options file (base behaviour)."""
    if not isinstance(inst, Inst):
        inst = read_dat(inst)
    if path is None or str(path) == "-":
        raw, src = {}, "options"
    else:
        src = str(path)
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ValueError(f"{src}: not valid JSON: {e}") from e
    try:
        return _fill(raw, inst)
    except ValueError as e:
        raise ValueError(f"{src}: {e}") from None


def _fill(raw, inst: Inst) -> dict:
    N, C, v = inst.n, inst.cranes, inst.speed
    raw = {k: x for k, x in _dict(raw, "options", TOP_KEYS).items() if x is not None}   # null: absent
    out: dict = {}

    # C. speeds
    sp = _dict(raw.get("speed", {}), "speed", SPEED_KEYS)
    empty = _num(sp.get("empty", v), "speed.empty", positive=True)
    loaded = _num(sp.get("loaded", empty), "speed.loaded", positive=True)
    if loaded > empty + EPS:
        raise ValueError(f"speed.loaded {loaded:g} exceeds speed.empty {empty:g}")
    if "loaded_by_activity" in sp:
        by = [_num(x, f"speed.loaded_by_activity[{a}]", positive=True)
              for a, x in enumerate(_list(sp["loaded_by_activity"], "speed.loaded_by_activity", N))]
        for a, x in enumerate(by):
            if x > empty + EPS:
                raise ValueError(f"speed.loaded_by_activity[{a}] {x:g} exceeds speed.empty {empty:g}")
    else:
        by = [loaded] * N
    out["speed"] = {"empty": empty, "loaded": loaded, "loaded_by_activity": by}

    out["pickup_share"] = _num(raw.get("pickup_share", 1.0), "pickup_share", lo=0)
    if out["pickup_share"] > 1:
        raise ValueError("pickup_share: at most 1")

    # A, B
    push = raw.get("push_loaded", False)
    if not isinstance(push, bool):
        raise ValueError(f"push_loaded: expected true or false, got {push!r}")
    out["push_loaded"] = push
    mx = raw.get("max_excess_loaded")
    out["max_excess_loaded"] = None if mx is None else _num(mx, "max_excess_loaded", lo=0)

    # D. tools
    out["tools"] = _tools(raw["tools"], inst) if "tools" in raw else None

    # E. pauses
    pauses = []
    for i, pz in enumerate(_list(raw.get("pauses", []), "pauses")):
        w = f"pauses[{i}]"
        pz = _dict(pz, w, PAUSE_KEYS)
        c = _int(_need(pz, "crane", w), f"{w}.crane", 0, C - 1)
        pos = _num(_need(pz, "pos", w), f"{w}.pos")
        _on_rail(inst, pos, f"{w}.pos")
        _in_range(inst, c, pos, f"{w}.pos")
        dur = _num(_need(pz, "duration", w), f"{w}.duration", positive=True)
        e = _num(pz.get("earliest", 0), f"{w}.earliest", lo=0)
        le = pz.get("latest_end")
        le = math.inf if le is None else _num(le, f"{w}.latest_end")
        if le - e < dur - EPS:
            raise ValueError(f"{w}: window [{e:g}, {le:g}] is shorter than the duration {dur:g}")
        pauses.append({"crane": c, "pos": pos, "duration": dur, "earliest": e, "latest_end": le})
    out["pauses"] = pauses

    # F. zones
    zones = []
    for i, z in enumerate(_list(raw.get("zones", []), "zones")):
        w = f"zones[{i}]"
        z = _dict(z, w, ZONE_KEYS)
        lo, hi = _num(_need(z, "lo", w), f"{w}.lo"), _num(_need(z, "hi", w), f"{w}.hi")
        fr, to = _num(_need(z, "from", w), f"{w}.from", lo=0), _num(_need(z, "to", w), f"{w}.to")
        _on_rail(inst, lo, f"{w}.lo")
        _on_rail(inst, hi, f"{w}.hi")
        if not lo < hi:
            raise ValueError(f"{w}: lo {lo:g} must be < hi {hi:g}")
        if not fr < to:
            raise ValueError(f"{w}: from {fr:g} must be < to {to:g}")
        # a paused crane may stay inside, so only a zone that no pause can span must be clearable
        spanned = any(pz["duration"] >= to - fr and pz["earliest"] <= fr and to <= pz["latest_end"] for pz in pauses)
        if not spanned and not can_clear(inst, lo, hi):
            raise ValueError(f"{w}: no crane configuration keeps every crane out of ({lo:g}, {hi:g})")
        zones.append({"lo": lo, "hi": hi, "from": fr, "to": to})
    out["zones"] = zones
    return out


def _tools(t, inst: Inst) -> dict:
    N, C = inst.n, inst.cranes
    t = _dict(t, "tools", TOOL_KEYS)
    types = _list(_need(t, "types", "tools"), "tools.types")
    if not types:
        raise ValueError("tools.types: needs at least one type")
    for j, name in enumerate(types):
        if not isinstance(name, str):
            raise ValueError(f"tools.types[{j}]: expected a string, got {name!r}")
    if len(set(types)) != len(types):
        raise ValueError("tools.types: duplicate names")
    T = len(types)
    req = [_int(x, f"tools.required[{a}]", -1, T - 1)
           for a, x in enumerate(_list(t.get("required", [-1] * N), "tools.required", N))]
    init = [_int(x, f"tools.initial[{c}]", -1, T - 1)
            for c, x in enumerate(_list(t.get("initial", [-1] * C), "tools.initial", C))]
    ct = _num(t.get("change_time", 0), "tools.change_time", lo=0)
    mode = t.get("mode")
    if mode is None:   # not in the spec: infer it when only one of the two layouts is given
        given = [m for m in ("per_crane", "stations") if t.get(m) is not None]
        if len(given) != 1:
            raise ValueError("tools.mode: missing (and not inferable: give exactly one of per_crane, stations)")
        mode = given[0]
    if mode not in ("per_crane", "stations"):
        raise ValueError(f"tools.mode: per_crane | stations, got {mode!r}")
    out = {"types": list(types), "required": req, "initial": init, "change_time": ct, "mode": mode,
           "per_crane": None, "stations": None}
    if t.get("per_crane") is not None:   # validated whenever present, used in per_crane mode
        pc = []
        for c, row in enumerate(_list(t["per_crane"], "tools.per_crane", C)):
            row = [_num(x, f"tools.per_crane[{c}][{j}]") for j, x in enumerate(_list(row, f"tools.per_crane[{c}]", T))]
            for j, x in enumerate(row):
                _in_range(inst, c, x, f"tools.per_crane[{c}][{j}]")
            pc.append(row)
        out["per_crane"] = pc
    elif mode == "per_crane":
        raise ValueError("tools.per_crane: required in per_crane mode")
    if t.get("stations") is not None:
        st: list = [None] * T
        for i, s in enumerate(_list(t["stations"], "tools.stations", T)):
            w = f"tools.stations[{i}]"
            s = _dict(s, w, STATION_KEYS)
            j = _int(_need(s, "type", w), f"{w}.type", 0, T - 1)
            if st[j] is not None:
                raise ValueError(f"{w}: a second station for type {j} (one per type)")
            pos = _num(_need(s, "pos", w), f"{w}.pos")
            _on_rail(inst, pos, f"{w}.pos")
            if not any(inst.minpos[c] - EPS <= pos <= inst.maxpos[c] + EPS for c in range(C)):
                raise ValueError(f"{w}: position {pos:g} is in no crane's range")
            st[j] = {"type": j, "pos": pos, "copies": _int(s.get("copies", 1), f"{w}.copies", 0, 10**9)}
        out["stations"] = st
    elif mode == "stations":
        raise ValueError("tools.stations: required in stations mode")
    # every activity that needs a tool has an allowed crane that can get it (necessary condition)
    for a, j in enumerate(req):
        if j < 0:
            continue
        ks = range(inst.lo[a], inst.hi[a] + 1)
        if mode == "stations":
            ok = any(init[k] == j or inst.minpos[k] - EPS <= out["stations"][j]["pos"] <= inst.maxpos[k] + EPS for k in ks)
            if not ok:
                raise ValueError(f"tools.required[{a}] = {j}: no allowed crane of activity {a} starts with "
                                 f"that tool or reaches its station")
    if mode == "stations":
        for j in range(T):
            if out["stations"][j]["copies"] == 0 and j in req and j not in init:
                raise ValueError(f"tools.stations: type {j} is required but has no copy anywhere")
    return out


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 2):
        print(__doc__)
        return 1
    dat = Path(argv[0])
    side = argv[1] if len(argv) == 2 else find_options(dat)
    try:
        opts = load_options(side, read_dat(dat))
    except ValueError as e:
        print(f"invalid: {e}")
        return 2
    print(json.dumps(opts, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
