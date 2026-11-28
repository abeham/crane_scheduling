"""The demo UI's local server: serves ui/ and a small JSON API over the instances, stored plans
and solver runs. Standard library only.

    python ui/server.py [--port 8765] [--exe build/Release/crane_run.exe] [--exe-ext build/Release/crane_run_ext.exe]

then open http://localhost:8765. docs/ui-design.md designs the page; the API:

  GET  /api/instances                  [{name, family, n, cranes, has_options, lower_bound, lb_kind}]
  GET  /api/instance?name=X            the instance and its options (null without a sidecar)
  GET  /api/plans?name=X               stored plans of X under results/ [{source, label, model}]
  GET  /api/plan?name=X&source=S       one stored plan (the plan object below)
  POST /api/run {name, model, seconds, threads, seed, decoder, slice, work, options_off, pickup_share}
                                       -> {run_id}
  POST /api/stop {run_id, kill?}       stop at the end of the slice (kill: now, without a plan)
  GET  /api/runs                       [{run_id, name, model, state}]
  GET  /api/events?run_id=R            server-sent events with ids (Last-Event-ID replays):
                                       progress {t, best, viol}, plan {t, ...plan},
                                       status {state: starting|running|stopping|done|error, message}

A run is crane_run (model "base") or crane_run_ext ("ext") with --slice: it writes its plan
after every slice and stops at the next slice end once the stop file exists (src/run.cpp says
why). SOLVENTIA_LOG=1 makes the engine print each improvement: the progress curve. `best` is
the search's level-0 value (the makespan) of its incumbent, which is the best by (violation,
makespan) across the threads; it never gets worse within one solve. Each slice is a new solve
started from the last plan, so its first line repeats that plan's value.

The plan object:
  {model, options_applied, pickup_share, makespan, makespan_plain, feasible, check{ok, messages[]},
   steps[{activity, crane, start, pick, end}], traj[[[t, x]...] per crane],
   segments[[{t0, t1, x0, x1, kind, activity}] per crane],
   changes[{crane, start, end, pos, from, to, activity}], pauses[{index, crane, trip_start, start, end}],
   holds[{activity, crane, start, end}], lower_bound, lb_kind}
A segment's kind is the first that holds (docs/ui-design.md section 4): pause, pause_trip,
change, service, loaded or hold, empty (moving between the step's start and the pick) or
blocked (standing there), pushed (moving otherwise), idle. Segments are clipped at the makespan
for nothing: the KPIs clip them.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
sys.path.insert(0, str(ROOT / "bench"))
from cranedat import plan_share, read_dat, read_plan as read_base_plan, trajectories  # noqa: E402
import check_ext  # noqa: E402
from decode_ext import decode_ext  # noqa: E402
from options_ext import load_options  # noqa: E402

EXE = {"base": ROOT / "build/Release/crane_run.exe", "ext": ROOT / "build/Release/crane_run_ext.exe"}
EPS = 1e-9


# ------------------------------------------------------------------ instances

def _instances() -> dict[str, dict]:
    """name -> {path, family, n, cranes, has_options, lower_bound, lb_kind}"""
    best = {}
    with open(ROOT / "instances/bounds.csv", newline="") as f:
        for r in csv.DictReader(f):
            best[r["name"]] = float(r["best"])
    out = {}
    with open(ROOT / "instances/manifest.csv", newline="") as f:
        for r in csv.DictReader(f):
            p = ROOT / "instances" / r["file"]
            lb = best.get(r["name"])
            out[r["name"]] = {"path": p, "family": r["family"], "n": int(r["n"]), "cranes": int(r["cranes"]),
                              "lower_bound": lb if lb is not None else float(r["lower_bound"]),
                              "lb_kind": "best" if lb is not None else "trivial"}
    for p in sorted(ROOT.glob("*.dat")):
        inst = read_dat(p)
        lb = best.get(p.stem)
        out[p.stem] = {"path": p, "family": "extra", "n": inst.n, "cranes": inst.cranes,
                       "lower_bound": lb, "lb_kind": "best" if lb is not None else None}
    for v in out.values():
        v["has_options"] = v["path"].with_suffix(".options.json").exists()
    return out


INSTANCES = _instances()


def _inst(name: str):
    if name not in INSTANCES:
        raise KeyError(f"no instance {name}")
    return INSTANCES[name], read_dat(INSTANCES[name]["path"])


def _raw_options(meta) -> dict | None:
    p = meta["path"].with_suffix(".options.json")
    return json.loads(p.read_text()) if p.exists() else None


def instance_json(name: str) -> dict:
    meta, inst = _inst(name)
    lo = inst.lo or [0] * inst.n
    hi = inst.hi or [inst.cranes - 1] * inst.n
    return {"name": name, "family": meta["family"], "n": inst.n, "cranes": inst.cranes, "length": inst.length,
            "safety": inst.safety, "speed": inst.speed, "service": inst.service,
            "pickup": inst.pickup, "dropoff": inst.dropoff, "ready": inst.ready, "due": inst.due,
            "allowed": [[a, b] for a, b in zip(lo, hi)], "preds": inst.preds, "init": inst.init,
            "minpos": inst.minpos, "maxpos": inst.maxpos, "lower_bound": meta["lower_bound"],
            "lb_kind": meta["lb_kind"], "options": _raw_options(meta)}


# ------------------------------------------------------------------ plans

def _segments(tr, windows):
    """Split a trajectory into segments and label each by the first window that holds its middle:
    windows = [(t0, t1, kind, activity)] in priority order, else pushed (moving) or idle."""
    out = []
    for (t0, x0), (t1, x1) in zip(tr, tr[1:]):
        if t1 - t0 <= EPS:
            continue
        mid, moving = 0.5 * (t0 + t1), abs(x1 - x0) > EPS
        kind, act = ("pushed" if moving else "idle"), None
        for w0, w1, k, a in windows:
            if w0 - EPS <= mid <= w1 + EPS:
                kind, act = k, a
                break
        if kind == "empty" and not moving:
            kind = "blocked"            # assigned, standing before the pick
        elif kind == "loaded" and not moving:
            kind = "hold"
        out.append({"t0": t0, "t1": t1, "x0": x0, "x1": x1, "kind": kind, "activity": act})
    return out


def _windows(steps, svc, changes=(), pauses=(), r=1.0):
    """Per crane, the labelled windows in priority order. r: the pickup share of the service
    (the rest is served at the dropoff, at the end of the activity)."""
    win: dict[int, list] = {}
    for pa in pauses:
        win.setdefault(pa["crane"], []).append((pa["start"], pa["end"], "pause", None))
    for pa in pauses:
        win.setdefault(pa["crane"], []).append((pa["trip_start"], pa["start"], "pause_trip", None))
    for ch in changes:
        win.setdefault(ch["crane"], []).append((ch["start"], ch["end"], "change", ch.get("activity")))
    for st in steps:
        win.setdefault(st["crane"], []).append((st["pick"], st["pick"] + r * svc, "service", st["activity"]))
        if r < 1:
            win[st["crane"]].append((st["end"] - (1 - r) * svc, st["end"], "service", st["activity"]))
    for st in steps:
        win.setdefault(st["crane"], []).append((st["pick"] + r * svc, st["end"] - (1 - r) * svc, "loaded", st["activity"]))
    for st in steps:
        win.setdefault(st["crane"], []).append((st["start"], st["pick"], "empty", st["activity"]))
    return win


def base_plan(name: str, path: Path) -> dict:
    meta, inst = _inst(name)
    inst.pick_share = plan_share(path)
    rows = read_base_plan(path)
    tr = trajectories(inst, rows)
    steps = [{"activity": a, "crane": k, "start": S, "pick": p, "end": e} for a, k, S, p, e, _, _ in rows]
    ms = max([s["end"] for s in steps] + [t for c in tr for t, _ in c], default=0.0)
    head = path.read_text().splitlines()[0].split()
    # crane_run checked the plan (src/check.cpp); its verdict is in the header
    feasible = head[3:5] == ["feasible", "1"] if head[:2] == ["#", "makespan"] else True
    win = _windows(steps, inst.service, r=inst.pick_share)
    return {"model": "base", "options_applied": False, "pickup_share": inst.pick_share, "makespan": ms, "makespan_plain": ms,
            "feasible": feasible, "check": {"ok": feasible, "messages": [] if feasible else ["the plan failed crane_run's check"]},
            "steps": steps, "traj": [[[t, x] for t, x in c] for c in tr],
            "segments": [_segments(tr[c], win.get(c, [])) for c in range(inst.cranes)],
            "changes": [], "pauses": [], "holds": [],
            "lower_bound": meta["lower_bound"], "lb_kind": meta["lb_kind"]}


def _load_opts(raw: dict, inst):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(raw, f)
    try:
        return load_options(f.name, inst)
    finally:
        os.unlink(f.name)


def ext_plan(name: str, path: Path, options_off: bool = False, raw: dict | None = None) -> dict:
    """raw: the options the plan was made with (a run's), else the sidecar's (none if options_off)."""
    meta, inst = _inst(name)
    if raw is None:
        raw = {} if options_off else (_raw_options(meta) or {})
    p = check_ext.read_plan(path)
    errs, ms, plain = check_ext.check(check_ext.read_instance(meta["path"]), raw, p)
    opts = _load_opts(raw, inst) if raw else load_options(None, inst)
    seq = crane = None
    for line in path.read_text().splitlines():
        t = line.split()
        if t[:2] == ["#", "seq"]:
            seq = [int(x) for x in t[2:]]
        elif t[:2] == ["#", "crane"]:
            crane = [int(x) for x in t[2:]]
    starts = {}
    if seq is not None and crane is not None:   # the step starts: the Python decoder replays the plan exactly
        dec = decode_ext(inst, opts, seq, {i: k for i, k in enumerate(crane)})
        starts = {s.item: s.S for s in dec.steps if s.kind == "act"}
    ve = opts["speed"]["empty"]
    vl = opts["speed"].get("loaded_by_activity") or [opts["speed"].get("loaded", ve)] * inst.n
    svc = inst.service
    steps, holds = [], []
    r = opts.get("pickup_share", 1.0)
    for a, k, pick, drop in sorted(p.acts, key=lambda q: q[2]):
        hold = max(0.0, drop - pick - svc - abs(inst.dropoff[a] - inst.pickup[a]) / vl[a])
        steps.append({"activity": a, "crane": k, "start": starts.get(a, pick), "pick": pick, "end": drop})
        if hold > 1e-6:    # at the pickup, loaded, before the loaded move
            holds.append({"activity": a, "crane": k, "start": pick + r * svc, "end": pick + r * svc + hold})
    traj = [[] for _ in range(inst.cranes)]
    for c, kn in p.traj:
        traj[c] = kn
    changes = []
    for c, s, e, x, f, t in p.changes:   # a change serves the crane's next activity
        nxt = min((st for st in steps if st["crane"] == c and st["pick"] >= e - EPS), key=lambda st: st["pick"], default=None)
        changes.append({"crane": c, "start": s, "end": e, "pos": x, "from": f, "to": t,
                        "activity": nxt["activity"] if nxt else None})
    pauses = [{"index": i, "crane": c, "trip_start": ts, "start": s, "end": e} for i, c, ts, s, e in p.pauses]
    win = _windows(steps, svc, changes, pauses, r)
    applied = bool({k: v for k, v in raw.items() if k != "pickup_share"})
    return {"model": "ext", "options_applied": applied, "pickup_share": r, "makespan": ms, "makespan_plain": plain,
            "feasible": not errs, "check": {"ok": not errs, "messages": errs[:50]},
            "steps": steps, "traj": [[[t, x] for t, x in c] for c in traj],
            "segments": [_segments(traj[c], win.get(c, [])) for c in range(inst.cranes)],
            "changes": changes, "pauses": pauses, "holds": holds,
            "lower_bound": meta["lower_bound"], "lb_kind": meta["lb_kind"]}


def any_plan(name: str, path: Path, options_off: bool = False, raw: dict | None = None) -> dict:
    if any(line.startswith("traj ") for line in path.read_text().splitlines()):
        return ext_plan(name, path, options_off, raw)
    return base_plan(name, path)


def stored_plans(name: str) -> list[dict]:
    out = []
    for p in sorted((ROOT / "results").rglob(f"{name}*.plan")):
        rest = p.stem[len(name):]
        if rest and not rest.startswith("_"):
            continue                     # another instance whose name starts with this one
        rest = rest.lstrip("_")
        if rest and not (rest.startswith("seed") or rest in ("strict", "entry", "follow", "track", "exact")):
            continue
        rel = p.relative_to(ROOT).as_posix()
        out.append({"source": rel, "label": rel.split("/")[1] + (f" ({rest})" if rest else ""),
                    "model": "ext" if "industrial" in rel else "base"})
    return out


# ------------------------------------------------------------------ runs

class Run:
    def __init__(self, name: str, body: dict):
        self.id = uuid.uuid4().hex[:12]
        self.name = name
        self.model = body.get("model", "base")
        self.options_off = bool(body.get("options_off"))
        self.share = float(body.get("pickup_share", 1) if body.get("pickup_share") not in (None, "") else 1)
        if not 0 <= self.share <= 1:
            raise ValueError("pickup_share: between 0 and 1")
        self.raw = None             # ext: the options the run uses (None: the sidecar's or none)
        self.events: list[tuple[str, dict]] = []
        self.cv = threading.Condition()
        self.state = "starting"
        self.dir = Path(tempfile.mkdtemp(prefix="craneui_"))
        self.plan_path, self.stop_path = self.dir / "plan.txt", self.dir / "stop"
        meta, _ = _inst(name)
        seconds, work = float(body.get("seconds", 30)), int(body.get("work") or 0)
        slice_ = float(body.get("slice", 5))
        cmd = [str(EXE[self.model]), str(meta["path"]), str(seconds), "--threads", str(int(body.get("threads", 4))),
               "--seed", str(int(body.get("seed", 1))), "--out", str(self.plan_path)]
        if work > 0:
            cmd += ["--work", str(work)]                       # one reproducible solve: no slices
        else:
            cmd += ["--slice", str(slice_), "--stop-file", str(self.stop_path)]
        if self.model == "base" and body.get("decoder", "auto") != "auto":
            cmd += ["--decoder", body["decoder"]]
        if self.model == "base" and self.share != 1:
            cmd += ["--pickup-share", repr(self.share)]
        if self.model == "ext" and self.share != 1:      # the options with the share, in a file of the run
            self.raw = {} if self.options_off else (_raw_options(meta) or {})
            self.raw["pickup_share"] = self.share
            (self.dir / "options.json").write_text(json.dumps(self.raw))
            cmd += ["--options", str(self.dir / "options.json")]
        elif self.model == "ext" and (self.options_off or not meta["has_options"]):
            cmd += ["--options", "-"]
        env = dict(os.environ, SOLVENTIA_LOG="1")
        env.pop("SOLVENTIA_REPORT", None)
        self.t0 = time.time()
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=ROOT)
        self.emit("status", {"state": "starting", "message": f"{Path(cmd[0]).name} {name}",
                             "seconds": seconds, "slice": 0 if work else slice_, "work": work})
        self.err_reader = threading.Thread(target=self._stderr, daemon=True)
        self.err_reader.start()
        threading.Thread(target=self._stdout, daemon=True).start()

    def emit(self, kind: str, data: dict) -> None:
        with self.cv:
            if kind == "status":
                self.state = data["state"]
            self.events.append((kind, data))
            self.cv.notify_all()

    def _stderr(self) -> None:
        offset = 0.0
        for line in self.proc.stderr:
            t = line.split()
            try:
                if t[:1] == ["SLICE"]:
                    offset = float(t[1])
                elif len(t) >= 5 and t[0].endswith("s") and t[1] == "best" and t[3] == "viol":
                    if self.state == "starting":
                        self.emit("status", {"state": "running", "message": "searching"})
                    self.emit("progress", {"t": offset + float(t[0][:-1]), "best": float(t[2]), "viol": float(t[4])})
                elif t[:1] == ["PLAN"]:
                    self.emit("plan", {"t": float(t[1]), **any_plan(self.name, self.plan_path, self.options_off, self.raw)})
                elif t[:1] == ["search:"]:
                    self.emit("status", {"state": self.state, "message": line.strip()})
                elif "failed" in line or "error" in line.lower():
                    self.emit("status", {"state": self.state, "message": line.strip()})
            except Exception as e:  # a line of another shape
                self.emit("status", {"state": self.state, "message": f"server: {type(e).__name__}: {e}"})

    def _stdout(self) -> None:
        out = self.proc.stdout.read()
        code = self.proc.wait()
        self.err_reader.join()                 # its last PLAN line comes before "done"
        result = next((ln for ln in out.splitlines() if ln.startswith("RESULT")), "")
        if result and self.plan_path.exists() and not any(k == "plan" for k, _ in self.events):
            try:                               # a run without slices writes its plan only at the end
                self.emit("plan", {"t": time.time() - self.t0, **any_plan(self.name, self.plan_path, self.options_off, self.raw)})
            except Exception as e:
                self.emit("status", {"state": self.state, "message": f"server: {e}"})
        killed = self.state == "stopping" and code not in (0, 2)
        self.emit("status", {"state": "done" if result else "error",
                             "message": result or ("stopped (killed)" if killed else out.strip()[-400:] or f"exit {code}"),
                             "elapsed": time.time() - self.t0})

    def stop(self, kill: bool = False) -> None:
        self.stop_path.touch()
        # without a plan yet (the search's start-up, a run without slices) only a kill ends it
        if kill or not any(k == "plan" for k, _ in self.events) and self.state == "starting":
            self.emit("status", {"state": "stopping", "message": "killing the solver"})
            self.proc.kill()
        else:
            self.emit("status", {"state": "stopping", "message": "stopping at the end of this slice"})


RUNS: dict[str, Run] = {}


# ------------------------------------------------------------------ HTTP

class Handler(SimpleHTTPRequestHandler):
    # Windows reads MIME types from the registry; browsers refuse module scripts as text/plain
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".mjs": "text/javascript",
                      ".css": "text/css", ".html": "text/html", ".json": "application/json", ".svg": "image/svg+xml"}

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(UI), **kw)

    def log_message(self, fmt, *args):  # quiet
        pass

    def end_headers(self):
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/instances":
                return self._json([{"name": k, **{kk: vv for kk, vv in v.items() if kk != "path"}} for k, v in INSTANCES.items()])
            if u.path == "/api/instance":
                return self._json(instance_json(q["name"]))
            if u.path == "/api/plans":
                return self._json(stored_plans(q["name"]))
            if u.path == "/api/plan":
                src = (ROOT / q["source"]).resolve()
                if ROOT / "results" not in src.parents:
                    return self._json({"error": "not a stored plan"}, 400)
                return self._json(any_plan(q["name"], src))
            if u.path == "/api/runs":
                return self._json([{"run_id": r.id, "name": r.name, "model": r.model, "state": r.state} for r in RUNS.values()])
            if u.path == "/api/events":
                return self._events(q["run_id"], int(self.headers.get("Last-Event-ID") or q.get("from", -1)) + 1)
        except Exception as e:
            return self._json({"error": f"{type(e).__name__}: {e}"}, 400)
        return super().do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        try:
            if u.path == "/api/run":
                model = body.get("model", "base")
                if model not in EXE or not EXE[model].exists():
                    return self._json({"error": f"no solver for model {model}: build it first ({EXE.get(model)})"}, 400)
                r = Run(body["name"], body)
                RUNS[r.id] = r
                return self._json({"run_id": r.id})
            if u.path == "/api/stop":
                RUNS[body["run_id"]].stop(bool(body.get("kill")))
                return self._json({"ok": True})
        except Exception as e:
            return self._json({"error": f"{type(e).__name__}: {e}"}, 400)
        self._json({"error": "not found"}, 404)

    def _events(self, run_id: str, i: int) -> None:
        r = RUNS[run_id]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            while True:
                with r.cv:
                    if i >= len(r.events):
                        r.cv.wait(timeout=15)
                    batch = list(enumerate(r.events[i:], start=i))
                i += len(batch)
                if not batch:
                    self.wfile.write(b": keep-alive\n\n")
                for k, (kind, data) in batch:
                    self.wfile.write(f"id: {k}\nevent: {kind}\ndata: {json.dumps(data)}\n\n".encode())
                self.wfile.flush()
                if batch and batch[-1][1][0] == "status" and batch[-1][1][1]["state"] in ("done", "error"):
                    return
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return


def main() -> int:
    ap = argparse.ArgumentParser(description="the crane scheduling demo UI")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--exe", type=Path, default=EXE["base"], help="crane_run")
    ap.add_argument("--exe-ext", type=Path, default=EXE["ext"],
                    help="crane_run_ext (zones with push_loaded need a fixed engine: README finding 6)")
    a = ap.parse_args()
    EXE["base"], EXE["ext"] = a.exe.resolve(), a.exe_ext.resolve()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    srv.daemon_threads = True
    print(f"crane UI on http://localhost:{a.port}  ({len(INSTANCES)} instances)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    for r in RUNS.values():
        if r.proc.poll() is None:
            r.proc.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())
