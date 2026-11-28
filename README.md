# crane_scheduling

Scheduling gantry cranes that share one runway, modelled with the [Solventia](https://github.com/Solentia-GmbH/Solventia) engine (branch `main` at `1f90646`; earlier results used tag `lib-0.1.0`), plus a parameterisable instance generator and a benchmark set.

The problem: `C` cranes on a rail can't pass each other and must keep `SafetyDistance` between neighbours. Each activity carries one load from its pickup to its dropoff position, on one crane, no earlier than its ready time and by its due date. Precedences say which activities must be finished before another may start: typically the loads that block a bay must be relocated first. A crane that is in the way is pushed aside. Minimise the makespan.

| Path | What it holds |
|---|---|
| [src/model.cpp](src/model.cpp) | the Solventia model: decisions, the decoder (one scan), constraints, objectives |
| [src/data.cpp](src/data.cpp), [src/data.hpp](src/data.hpp) | the instance format and the data and plan types |
| [src/check.cpp](src/check.cpp) | an independent check of a plan in continuous time |
| [src/run.cpp](src/run.cpp) | the driver `crane_run` |
| [generator/cranegen.py](generator/cranegen.py), [generator/families.toml](generator/families.toml) | the instance generator and the benchmark families |
| [instances/](instances/) | the generated benchmark (78 instances, 8 families) and its `manifest.csv` |
| [bench/run_bench.py](bench/run_bench.py) | runs the model on the benchmark and writes `results/<tag>/` |
| [bench/](bench/) (other scripts) | lower bounds, the CP-SAT models, the gap table, the comparison with proven optima ([How far from optimal?](#how-far-from-optimal)) and the decoder analysis ([Where the entry decoder loses](#where-the-entry-decoder-loses)) |
| [results/](results/) | results of the runs reported below |
| [ui/](ui/), [docs/ui-design.md](docs/ui-design.md) | the demo dashboard: a local server and page that load an instance, run the solver and draw the plan ([Demo UI](#demo-ui)) |
| [docs/extended-model.md](docs/extended-model.md) | the extended model's options A–F, plan format and checker: the specification |
| [src/model_ext.cpp](src/model_ext.cpp), [src/options.cpp](src/options.cpp), [src/run_ext.cpp](src/run_ext.cpp) | the extended model, its options reader and its driver `crane_run_ext` |
| [bench/check_ext.py](bench/check_ext.py), [bench/decode_ext.py](bench/decode_ext.py), [bench/replay_ext.py](bench/replay_ext.py), [bench/randcheck_ext.py](bench/randcheck_ext.py) | its independent checker (with tests), the decoder in Python, the replay and the random check |

## Build and run

Needs CMake ≥ 3.28 and a C++20 compiler (tested with MSVC 19.51, Visual Studio 2026). CMake fetches Solventia (its engine folder only) with FetchContent.

```powershell
cmake -S . -B build
cmake --build build --config Release --parallel 8
build\Release\crane_run.exe crane_scheduling_best4.dat 60 --threads 8 --seed 1 --out best4.plan
```

`-DSOLVENTIA_GIT=<path or URL>` and `-DSOLVENTIA_TAG=<tag, branch or commit>` choose where the engine comes from (default: the GitHub repository at `main`, commit `1f90646`). Build Release: the engine is slow in Debug.

The model needs `main` at `4386268` or later: a scan lambda of any size, up to 1 024 state parts, and `Int()`. No library tag has these yet; `lib-0.1.0` and `lib-0.2.0` still stop at 256 registers and 32 parts and no longer build this model. On `main` the strict, entry and follow decoders give the same plans as on `lib-0.1.0` (best4 seed 1: 5916.771, 5412.795 and 4660.988; dock_both_n50_c4_s1 and long_n100_c5_s1 with strict: 9532.0 and 7199.5), so the earlier results below still stand.

`crane_run <instance> <seconds> [--threads n] [--seed s] [--work units] [--decoder auto|strict|entry|follow|track] [--out plan.txt] [--slice s] [--stop-file f] [--pickup-share r]` prints the plan's check and a last line `RESULT <makespan> <feasible 0|1> <seconds>`. Exit code 0 means the plan passed the independent check, 2 means it failed, 1 means bad input. `--work` sets a fixed work budget per thread (Solventia's `Hints::work`). The run is then reproducible for a given seed and thread count, and independent of machine load; `<seconds>` becomes a cap. `--slice s` solves in slices of s seconds, each from the previous slice's plan, writes the plan after each, and stops early once the file `--stop-file` exists (for the [Demo UI](#demo-ui)). `--decoder` chooses the decoder's rule for a neighbour that is still moving ([The model](#the-model)). The default, `auto`, is `track` with every crane count. Every decoder works with 1 to 5 cranes. The plan file has one line per step:

- the activity and the crane;
- the start, pick and end times;
- every crane's position after the step;
- when each crane starts its move in this step.

## The model

**Decisions.** `order(m, activities, preds)` is the sequence in which activities start, and it keeps the precedences. `m.ints(N, lo_a, hi_a)` gives the crane of each activity.

**Decoder.** It is one `scan` along the sequence. Its state per crane is:

- position and free time;
- the stretch of rail swept in its last move;
- its last activity.

On top of that come the step's start, pick and end times, which gives 5 C + 3 parts. The track decoder keeps, instead of the swept stretch, each crane's last 8 breakpoints (time, position) and the end of its last activity: 18 C + 3 parts. A step for activity *a* on crane *k*:

1. *k* goes to the pickup, then to the dropoff. Every other crane *c* is pushed just far enough to keep |c − k|·safety to *k*. The cranes that move form one block of neighbours around *k*.
2. When the step starts, and when each crane starts moving in it, is decided by one of four rules (`--decoder`).

   **strict**, the original rule. The step starts at S, the maximum of:
   - the previous step's S;
   - the ready time minus *k*'s deadhead;
   - the free time of every crane that moves;
   - the free time of a standing neighbour of the moving block whose last swept stretch comes within the safety distance of that block's sweep;
   - the free time of every crane whose last activity is a predecessor of *a*.

   All moving cranes start at S at the same speed. A pushed crane never travels further than the crane that pushes it, so it is out of the way in time.

   **entry**. A neighbour is only waited for as long as it could actually be met:
   - *k* starts at S, and S is at least its own free time.
   - A pushed crane starts its move as soon as it is free, at max(S, its free time).
   - A moving crane *m* and its neighbour *d* on the side away from *k*: *m* must not come within the safety distance of *d*'s last swept stretch before *d* is free.
     - *m*'s path is known: a pushed crane moves straight, and *k* goes to the pickup, serves, then goes to the dropoff. So τ, the time from *m*'s start until it would come that close, is known too.
     - The rule is max(S, *m*'s free time) + τ ≥ *d*'s free time. That is a bound on S, unless *m* only starts late enough anyway.
     - Once *d* is free, a pushed *d* moves away at full speed, so *m*, which is never faster, can't catch up with it.
   - Predecessors only bound the pick: the pick is no earlier than the predecessor's crane is free.
   - A pushed crane that starts late keeps the stretch of its previous move in its swept stretch until it is free again.

   Entry is not a strict relaxation of strict: a pushed crane that starts late keeps its old stretch for longer, so in rare cases it can wait where strict would not. In the benchmark no entry run was longer than the strict run with the same seed.

   **follow**. As entry, but for a neighbour *d* that doesn't move in this step, the bound is when *d*'s last move entered its final straight leg (its loaded move, or its push), not when *d* is free.
   - Only before that can *d* be anywhere in its swept stretch.
   - From then on it moves at full speed, either away from *m*, which can then follow it, or towards its final position, which *m*'s targets keep clear of.
   - It needs one more state part per crane, the time that leg starts.

   **track**, the default. As entry, but the decoder knows every crane's trajectory from S on exactly, and waits only as long as a move would actually meet it.
   - Each crane keeps its last 8 breakpoints. S never decreases, so what came before S is never needed again; a crane that moves keeps the breakpoints of its unfinished move and appends its new ones.
   - For each pair of neighbours, the crane nearer *k*, *m*, moves towards the other, *d*, or neither moves. *m*'s new path is known as offsets from its start. It must stay at least the safety distance behind *d*'s trajectory at all times.
   - The bound is the last start from which *m* would still come too close. Both paths are piecewise linear (full speed or standing), so that start lies at a breakpoint of one of them: at a breakpoint of *m*'s path, the last time *d* is still in the way of that position; at a breakpoint of *d*'s, the first offset at which *m* would be past it. It is computed in closed form, with no search.
   - If *d* is pushed in the same step, it starts when it is free and then moves away at full speed, so the bound is at most *d*'s free time. A pushed *m* starts at max(S, its free time), so its bound limits S only beyond its free time.
   - A predecessor bounds the pick by its own end, not by when its crane is free.
   - A crane is not pushed before the oldest breakpoint it keeps; with 8 breakpoints this sets the start of 0.01 % of steps in random plans.
   - It never takes a window before a neighbour arrives: a start that would slip through ahead of *d* is not used.
   - On the 26 routings of [Where the entry decoder loses](#where-the-entry-decoder-loses) it gives the same makespans as the *exact* rule, which searches the whole history in continuous time. So the state no longer loses anything.
3. The pick is S plus the deadhead; the end adds the service and the loaded travel.

**Service at both ends** (`--pickup-share r`, default 1). The service time is the time to pick a load up and to set it down. With r = 1 the crane spends all of it at the pickup and leaves the dropoff on arrival. With r < 1 it spends r of it at the pickup and the rest at the dropoff, standing there until the activity's end: r = 0.5 is half at each end. The pick and the end keep their meaning (the end is still the pick plus the service and the loaded travel), so ready times, precedences and due dates are unchanged; what changes is where the crane stands meanwhile, and so how it interferes with its neighbours.
- **Only the track decoder** supports r < 1 (the others refuse it). Its path for k gets one more breakpoint, the arrival at the dropoff, so it keeps 9 instead of 8 (a separate instantiation of the scan, rule 4; with 8, the bound that keeps the breakpoints from overflowing set 1.1–1.3 % of the starts in random plans at r = 0.5, with 9 under 0.01 %). With r = 1 the lambda is exactly the one before.
- **The plan file** records the share in its first line (`# makespan … feasible 1 pickup_share 0.5`), which bench/replay.py and the UI read. The extended model takes it from the options file (`"pickup_share": 0.5`, [docs/extended-model.md](docs/extended-model.md)).
- **Checks:** src/check.cpp and bench/trajcheck.py check that the crane stands at the pickup through its share and at the dropoff through the rest. At r = 0.5, crane_run's plans on 2–5 cranes pass, bench/decode.py replays them exactly, and 1 560 random decodes pass trajcheck ([results/randcheck_track_split05.txt](results/randcheck_track_split05.txt)); a plan decoded at 0.5 fails the check at 1. The extended model: the 17 instances of seed 1 (with all their options) and 100 random decodes at 2–5 cranes pass bench/check_ext.py, the C++ plans replay exactly in Python, and the checker's tests have a case each way.
- **The CP-SAT model and the proven optima** (bench/cpsat.py) are for r = 1 only. The lower bounds hold for any r, since the work per activity is the same.
- **Effect** (100 000 moves, 2 threads, seed 1, against r = 1): best4 4709.7 against 4595.1, uniform_n50_c3_s1 3190.3 against 3338.3, dock_both_n50_c4_s1 4379.5 against 4496.0, long_n100_c5_s1 5229.0 against 5117.5. Standing at the dropoff blocks the neighbour there, but leaving the pickup earlier frees the stretch the next pickup needs, so it can go either way.

*Why this is all the history the decoder needs* (strict, entry and follow; track keeps the trajectories themselves). S never decreases along the sequence, and every crane finishes a move before it starts the next. So at S only a crane's last move can still be under way, and until the crane is free it stays inside its last swept stretch. Cranes keep their order, so a moving crane can only meet its neighbour; a crane further away is shielded by that neighbour.

**Ranges.** The push targets depend only on the crane, pickup and dropoff. So whether every crane stays within `[MinPos_c, MaxPos_c]` is known per activity and crane in advance. The crane domain of each activity is exactly the cranes for which it does, which is an interval. Nothing is penalised.

**Constraint:** end ≤ due date. **Objectives**, lexicographic: the makespan (when the last crane stops), then the sum of activity ends as a tie-breaker.

**Independent check** ([src/check.cpp](src/check.cpp)). It turns the plan into piecewise-linear trajectories:

- the assigned crane goes to the pickup at speed, serves there, then goes to the dropoff (and with `--pickup-share` below 1 serves the rest there);
- a pushed crane moves at speed from its move start, which is the step's start or later.

It checks that no crane's moves overlap in time, and the ready times, predecessors and due dates. It also checks the safety distance and the ranges at every breakpoint of every trajectory, which is exact for piecewise-linear motion. It doesn't reuse the decoder's rules.

### Modelling choices

- **Start order.** Steps start in sequence order, i.e. the sequence is the start-time order.
- **Deadhead sweep.** The empty run to the pickup counts for interference like any other move.
- **Allowed.** The optional `Allowed` block is detected by the number of values, must be contiguous per activity, and is intersected with the range-feasible cranes.

### Limits

- **At most 5 cranes,** the generator's limit (`kMaxCranes`). The engine no longer limits it: track takes 18 C + 3 state parts, 93 with 5 cranes, of the 1 024 a scan may have.
- **Positions are not decisions.** Pushes are the minimal ones, so a crane is never parked out of the way on purpose.
- **Moves are straight and start with their step.** An empty crane drives straight to its pickup at full speed, starting at S, and picks up on arrival. It doesn't go ahead and wait at the pickup, and it doesn't follow a neighbour part of the way. This is most of what is left to the proven optima ([The track decoder](#the-track-decoder)).

### Findings for Solventia development

This repository is a production-model user of Solventia: it tests the engine on a real industrial problem. What the model ran into with `lib-0.1.0` and on `main`, and what `main` has changed since. Items 6–9 are open on `1f90646`:

1. **Resolved on `main` (`4386268`): the lambda tape of 256 registers was too small for this problem.**
   - **The limit was** `prototypes/engine/include/solventia/ops/core.hpp:125` in `lib-0.1.0` (and still in `lib-0.2.0`): `prototype: lambda too large for the tape`.
   - **What it forced.** The first decoder failed at 3 cranes, and reaching 5 took hand-cutting: only adjacent pairs checked, range feasibility in the crane domain, shared terms once. Then the register limit, not the problem, decided the decoder: follow with 2 cranes, entry with 3, strict with 4 and 5.
   - **Measured cost** (a copy of the engine that printed each lambda's register count): strict 19 + 43·C registers, entry 89·C − 17, follow 175, 271 and 367 for 2 to 4 cranes. Every argument, constant and operation took a register.
   - **Now.** The tape is sized by the lambda (on the stack up to 256 registers, beyond in a buffer of the thread), equal constants share a register, and the error names the operator and the count. Every decoder runs with every crane count; track's larger lambda costs time per move (item 4).
2. **Resolved on `main` (`4386268`): a scan had at most 32 state parts** (`kMaxParts`). Follow needs 6 C + 3 and track 18 C + 3, 93 with 5 cranes; a scan now takes up to 1 024. The template spelling makes every part a lambda parameter, so MSVC's limit on parameters is the next one (it compiled 201).
3. **The decoder's interference rule cost most of the gap; with the larger tape it no longer does.**
   - **The evidence.** CP-SAT proved the optimum of 26 sub-instances with 4–12 activities ([How far from optimal?](#how-far-from-optimal)). With the benchmark budget (2 000 000 moves, 4 threads, best of seeds 1–3):

     | Decoder | 2 cranes (13) | 3 cranes (13) |
     |---|---|---|
     | strict | 27.5–60.6 % above the optimum, mean 43.5 % | 56.9–102.4 %, mean 84.9 % |
     | entry | 0.0–24.2 %, mean 15.0 % | 26.7–71.3 %, mean 51.1 % |
     | follow | 0.0–9.8 %, mean 4.8 % (3 at the optimum) | 0.0–36.7 %, mean 15.5 % (1) |
     | track | 0.0–8.1 %, mean 2.2 % (5 at the optimum) | 0.0–12.1 %, mean 4.3 % (2) |

     The 2-crane instances are prefixes of the three b4like_n25_c2 instances. The 3-crane ones are prefixes of uniform_n50_c3_s3 (4–12 activities), uniform_n50_c3_s1 and dock_left_n50_c3_s2 (4–10 activities each; [results/scale3/](results/scale3/)). Follow and track at 3 cranes ran on `main` (tape sized by the lambda); the rows above them on `lib-0.1.0`, which gives the same plans.

   - **The cause was the rule.** The strict rule waits until a neighbour's whole last move has ended whenever the step's stretch of rail comes within the safety distance of the neighbour's stretch. On the 4-activity uniform_n50_c3_s3_k4, its four steps run strictly in sequence (makespan 807), while the optimum runs them side by side (399). Entry and follow wait less, but each still treats part of a neighbour's move as occupied.
   - **What the register limit cost.** Entry needs no new state and follow one part per crane; both were held to 2 and 3 cranes by the tape alone (item 1). Track, which keeps every crane's trajectory, was out of reach.
   - **What track recovers.** It waits only as long as a move would actually meet a neighbour's trajectory. On the same routings it gives exactly the makespans of the *exact* rule, which checks the whole history in continuous time ([Where the entry decoder loses](#where-the-entry-decoder-loses)). So the compression of the history into the scan's state no longer costs anything.
   - **What is left is not the engine** ([The track decoder](#the-track-decoder)). On every sub-instance small enough to enumerate (k ≤ 6), crane_run's best is exactly the best makespan any sequence and crane assignment gives with track. On four of the larger ones, five times the budget gave the same makespans. The rest of the gap is the decoder's move model: straight moves that start with their step, the pick right on arrival, minimal pushes.
4. **A large lambda now runs, but each move costs more.** On long_n200_c5_s1 (5 cranes, 200 activities, 2 000 000 moves, 4 threads, alone in the machine-lock slot) the track decoder took 852 s and the strict one 115 s, 7.4 times as long, for a 39 % shorter makespan (7494.5 against 12258.5). Track's lambda for a neighbour pair evaluates d's 9 breakpoints against m's path in closed form, with many repeated selections (`iif` on the same condition) and repeated subexpressions; no register count was measured this time. Two engine-side changes would help: merging equal subexpressions in `compile` (planned as T1 in Solventia's wave 10 note), and evaluating only the pairs whose cranes move, which a straight-line tape can't do.
5. **Smaller notes:**
   - Resolved on `main`: the error now names the operator, the registers needed and the limit; `Int()` is the constant 0, so `std::array<Int, C>` works (track uses it).
   - Still open: the scan's arity is fixed by the lambda's signature. A model with a runtime number of resources needs a template per count and a dispatch; a generic variadic lambda (`[](auto... a)`) works for this. Here that is 5 crane counts times 4 rules, 20 instantiations of the scan. The run-time spelling planned as T1 in Solventia's wave 10 note would remove it.
6. **Open: the search doesn't start when a lambda reuses a value many times in a chain** (found with the extended model's zones, [The extended model](#the-extended-model)).
   - **Where.** `prototypes/engine/include/solventia/msearch.hpp:228`, `Form::lambda`, called for every constraint from the plugin's constructor (`:1091`). It hashes a lambda by recursing into `a`, `b` and `e` with no memo, so it walks the lambda's DAG as a tree. `Form::exact` next to it already memoises the ir nodes, and the tape's `compile` (`ops/core.hpp:103`) compiles a shared node once.
   - **What it costs.** A value that is used r times by the next value in a chain of depth d is walked r^d times. The extended model's first zone rule moved the start S forward in passes, each using the previous S about four times. On industrial_n30_c2_all_s1 with one zone and a budget of 10 moves, 0 passes took 0.2 s, 1 pass 3.5 s, and 2 passes didn't finish in 60 s. The closed-form rule now in the model reuses S only once per interval, and still takes 4 s with zones alone and 75 s with zones and tools; with push_loaded it doesn't finish in 90 s. The run is in the constructor, before the first move, and ignores the time limit.
   - **With a memo** (a copy of the engine, with `lambda` keeping its hash per node, as `exact` does), every combination starts in 0.1–0.3 s and gives the same makespans where the original finishes (8343.024 and 8516.855). The extended model's results come from that copy.
   - **The fix used:** in `struct Form`, make `lambda` a member with `std::map<const lam::Node*, std::uint64_t> lmemo;`, return the stored hash on a hit, and store it before returning. Nothing else changes: the hash of a node is still a function of the node alone.
   - **To reproduce:** build this repository against `1f90646`, then run `build\Release\crane_run_ext.exe instances\industrial\industrial_n30_c2_all_s1.dat 30 --threads 1 --seed 1 --work 10`. It doesn't return; with the memo it prints `RESULT` in under a second.
7. **The search with several threads depends on how the lambda is written,** not just on what it computes. The extended model with every option off computes exactly the base track rule, and with 1 thread it gives the same plans. With 2 threads it gives the same plans on best4, dock_both_n50_c4_s1 and long_n100_c5_s1, but not on uniform_n50_c3_s1 (3338.3 against 3370.8), on every repetition. So something in the threaded search reads the tape's shape (its length, or the order of its operations), not only its values.
8. **Configuration of a lambda goes through a global.** A scan lambda may capture nothing (a static_assert), so the extended model's options, which decide what the lambda traces, are in a global `Cfg` read during tracing. That is safe here because tracing happens once, before the search, but it rules out two models with different options in one process at the same time. And the number of state parts must be a compile-time constant (the template spelling), so the extended model carries parts for 8 zones and 4 tool types whether an instance has them or not.
9. **A solve can't be stopped from outside, and its incumbent can't be read while it runs.** `Model::solve(limit, hints)` returns only at the limit or the work budget, and `SOLVENTIA_LOG=1` prints each improvement's value but not the plan. The demo UI ([ui/](ui/)) needs both: a Stop button that keeps the best plan, and the plan drawn while it improves. So the drivers solve in slices (`--slice s`), each warm-started from the previous slice's plan (`Hints::start`), and check a stop file between slices. The restarts lose the search's state: on uniform_n100_c3_s1, 20 s with 2 threads gave 6018.7 in one solve and 6045.8–6259.1 in slices of 2, 5 and 10 s (best4: 4575.3 every way; timed runs, one each). A stop token (`std::stop_token` in `Hints`) and an incumbent callback, or a polled `Solution` snapshot, would remove the slicing.

## Demo UI

A local dashboard: load an instance, show a stored plan or run the solver, and watch the plan and its makespan improve. [docs/ui-design.md](docs/ui-design.md) is its design.

```powershell
python ui/server.py
```

Then open http://localhost:8765. It needs Python 3.10 or later and the built `crane_run` and `crane_run_ext`; nothing is installed and the page makes no outside requests.

- **Space-time diagram:** time to the right, rail position up, one line per crane. Empty moves, service, loaded moves, holds, pushes, tool changes and pauses each have their own mark; zones, pause windows and tool stations are drawn when the plan used the options. Wheel to zoom the time axis, drag to pan, double-click or `R` to fit; the minimap below shows where you are. `?` lists the keys.
- **Per-crane lanes** under the diagram, as a Gantt chart of the same time axis.
- **Job list:** ready time, pick, end, due date and slack per job; sort, filter (`17`, `12-20`, `c1`, `late`, `tight`, `pred:9`). A click selects the job and moves the diagram to it, and a click in the diagram selects the row. A selected job shows its ready and due marks and arrows to its predecessors and successors.
- **KPIs:** makespan, the gap to the instance's lower bound (the trivial bound where no better one is known, and labelled so), feasibility, time per crane by activity, loaded share of travel, slack, pushes, delay and the options' counts.
- **Solve:** model (base or extended), seconds, threads, seed, decoder, a fixed work budget, and the pickup share of the service (0.5 by default: half at each end; 1: all at the pickup, as the stored results). Run starts the solver; the quality curve shows the best makespan over time, and the diagram switches to each new best plan. Stop ends the run at the end of the current slice and keeps the best plan.

How runs work: the drivers solve in slices of 5 s (`--slice`), each started from the previous slice's plan, and write the plan after each; the server streams the engine's improvement log (`SOLVENTIA_LOG=1`) and each plan as server-sent events. The engine has no stop or incumbent callback ([finding 9](#findings-for-solventia-development)), so a stop takes effect at the slice's end, and a run with a work budget is one solve whose plan comes at the end. Extended-model instances with zones and push_loaded don't get past start-up on the pinned engine ([finding 6](#findings-for-solventia-development)): Stop kills them. To run them, start the server with a crane_run_ext built against a fixed engine: `python ui/server.py --exe-ext <path>`.

## The extended model

`crane_run_ext` is a second model with six industrial options. The base model `crane_run` is unchanged and stays the simple one; the extended model is a separate file so the options don't complicate it. [docs/extended-model.md](docs/extended-model.md) is the specification: the options file, the plan format and the rules the checker applies.

> **Zones need an engine fix.** On the pinned engine (`main` at `1f90646`), the search's start-up with blocked zones (option F) is slow: 1–4 s with zones alone, 75 s with zones and tools, and with zones and push_loaded (so every `all` instance) it doesn't finish ([finding 6](#findings-for-solventia-development)). Every other option runs on the pinned engine. The results below come from a copy of the engine with that fix (one memo in `msearch.hpp`); build against a fixed engine with `-DSOLVENTIA_GIT` / `-DSOLVENTIA_TAG`.

```powershell
build\Release\crane_run_ext.exe instances\industrial\industrial_n30_c2_all_s1.dat 60 --threads 2 --seed 1 --out all.plan
python bench/check_ext.py instances/industrial/industrial_n30_c2_all_s1.dat instances/industrial/industrial_n30_c2_all_s1.options.json all.plan
```

`crane_run_ext <instance> <seconds> [--options file.json|-] [--threads n] [--seed s] [--work units] [--out plan.txt]` reads `<stem>.options.json` next to the instance when there is no `--options`; `-` switches every option off.

**The options and how the decoder handles them.** The decoder is the track decoder of the base model; each option adds to a step:

| Option | What it is | In the decoder |
|---|---|---|
| A `push_loaded` | a loaded crane may be pushed (default: never) | k may wait at the pickup with the load (a hold), so a loaded leg that would meet a neighbour starts later instead of the whole step. A loaded crane is never displaced partway along its leg: one forward scan can't revise a move it has placed. |
| B `max_excess_loaded` | the loaded leg's time beyond its direct time, waiting included, is at most this | the hold is at most this; if more would be needed, the step starts later |
| C `speed` | an empty speed, a loaded one, or one per activity (at most the empty speed) | the loaded leg at its own speed; pushes at the empty speed |
| D `tools` | each activity may need a tool type; a crane changes it at its own change position (`per_crane`) or at a shared station with N copies (`stations`: return the old, take the new) | the empty run goes by way of up to two stops of `change_time`; a take needs a copy at the station, a return gives one back |
| E `pauses` | per crane, a pause of a given duration at a given position, inside a time window | a pause is an item of the sequence, a step of its crane; it doesn't count towards the makespan |
| F `zones` | a stretch (lo, hi) of the rail that no active crane may be in during [from, to) | a zone is an item too: its step pushes the cranes inside it out. Every move either leaves a zone before it is blocked or enters only after; the step starts at the earliest time at which all its moves do |

With every option off, the extended model gives exactly the base model's plans (best4 and dock_both_n50_c4_s1 at 2 threads, uniform_n50_c3_s1 at 1 thread; see [finding 7](#findings-for-solventia-development) for 2 threads there).

**Checks.**
- **Independent check:** [bench/check_ext.py](bench/check_ext.py) checks a plan against the specification only, in continuous time; its 24 tests ([bench/test_check_ext.py](bench/test_check_ext.py)) include a negative case per rule.
- **Python decoder:** [bench/decode_ext.py](bench/decode_ext.py) has the same rules; [bench/replay_ext.py](bench/replay_ext.py) decodes crane_run_ext's sequence and cranes again and compares every step, trajectory and makespan.
- **Random plans:** [bench/randcheck_ext.py](bench/randcheck_ext.py) decodes random sequences, cranes and options at 2–5 cranes and checks each plan; all pass.

**The industrial family** ([instances/industrial/](instances/industrial/), from `[family.industrial]` in [generator/families.toml](generator/families.toml)): 42 instances, 30 activities with 2 cranes and 60 with 3, three seeds each, with one option group each (speed, pause, zone, toolcrane, toolstation, push) or all of them together. Each `.dat` is a plain instance whose due dates leave room for its options; the options are in the `.options.json` next to it.

**Results** ([results/industrial/](results/industrial/), engine with the fix): 100 000 moves per thread, 2 threads, seed 1. All 42 plans are feasible, pass the independent check and replay exactly in Python. The cost of an option is the makespan against the same instance with `--options -`, same budget:

| Options | Instances | Cost: mean | Min | Max | Run time |
|---|---|---|---|---|---|
| speed (loaded 0.55–0.8 of empty) | n30 c2 | +25.9 % | +21.1 % | +30.1 % | 3.0 s |
| | n60 c3 | +22.3 % | +16.0 % | +25.8 % | 11.1 s |
| pause (600 s per crane) | n30 c2 | +27.2 % | +24.9 % | +31.6 % | 1.9 s |
| | n60 c3 | +16.6 % | +16.5 % | +16.9 % | 6.3 s |
| zone (2 zones) | n30 c2 | +2.5 % | −0.3 % | +6.6 % | 4.9 s |
| | n60 c3 | +4.5 % | −0.3 % | +7.5 % | 16.8 s |
| toolcrane (2 types, per crane) | n30 c2 | +11.7 % | +9.4 % | +14.0 % | 5.4 s |
| | n60 c3 | +7.0 % | +4.5 % | +10.3 % | 20.3 s |
| toolstation (2 types, 1 copy each) | n30 c2 | +21.4 % | +14.1 % | +25.2 % | 5.5 s |
| | n60 c3 | +24.6 % | +16.0 % | +33.4 % | 20.5 s |
| push (allowed, at most 60 s) | n30 c2 | 0.0 % | 0.0 % | 0.0 % | 3.0 s |
| | n60 c3 | −1.5 % | −3.5 % | −0.1 % | 10.8 s |
| all | n30 c2 | +81.0 % | +70.1 % | +90.8 % | 14.2 s |
| | n60 c3 | +72.5 % | +65.5 % | +81.8 % | 44.0 s |

How to read it:
- **Speeds and pauses cost most;** a pause takes a crane out for 600 s, and slower loaded moves lengthen every activity.
- **Stations cost about twice what per-crane changes cost:** a change there is two stops, a return and a take, and the copy may be with the other crane. Put the stations of different types at one position to make a change one stop.
- **Allowing loaded pushes gains little,** up to 3.5 % with 3 cranes. That agrees with CP-SAT on three proven 4-activity sub-instances, whose optima didn't change when the loaded leg was allowed any length (`bench/cpsat.py --excess -1`).
- A negative cost of a zone (−0.3 %) is search noise: the two runs take different paths.

**Limits of the extended model.**
- **Zones need the engine fix** (above).
- **A loaded crane is pushed only by waiting at its pickup,** never displaced along its leg (option A).
- **A paused crane in a zone:** allowed by the specification, but the decoder doesn't use it.
- **Sizes:** at most 5 cranes, 8 zones and 4 tool types, since the scan's state parts are fixed at compile time ([finding 8](#findings-for-solventia-development)).

## Instance format

This is the format of `crane_scheduling_best4.dat`: whitespace-separated numbers, with the optional `Allowed` block that the generator writes.

```
N C L SafetyDistance Speed ServiceTime
Pickup[N] Dropoff[N] ReadyTime[N] DueDate[N]
InitPos[C] MinPos[C] MaxPos[C]
[Allowed[N][C]]          0/1, optional
Precedences[N][N]        Precedences[suc][pre] = 1: pre must be done before suc starts
```

## Generator and benchmark

`python generator/cranegen.py families` regenerates `instances/` from [generator/families.toml](generator/families.toml) with fixed seeds. `python generator/cranegen.py single --n 60 --cranes 3 --docks both --seed 7 -o x.dat` makes one instance (every parameter of `Params` is an option).

**Warehouse model.** Crane *c* travels in `[c·gap, L − (C−1−c)·gap]`, with gap ≥ safety. Activities are of four kinds:

- *store*: dock → bay;
- *retrieve*: bay → dock;
- *relocate*: bay → bay;
- *uniform*: random positions, in the `uniform` layout.

A blocked retrieval or relocation needs the loads at neighbouring bays (±1, ±2) relocated first. Those relocations are its predecessors and can themselves be blocked. The main parameters are:

| Parameter | Controls |
|---|---|
| `length`, `cranes`, `safety`, `gap`, `speed`, `service` | the runway and the cranes |
| `docks`, `n_docks` | dock layout (left, right, both, middle or spread) |
| `store`, `retrieve` | the activity mix |
| `locality` | how close bays are to their dock |
| `blocked`, `max_blockers`, `chain` | precedence density |
| `arrivals`, `load` | static or Poisson releases, and the offered load |
| `due`, `slack`, `horizon` | due dates |

**Feasible by construction:**

- every activity has a crane whose range covers its pickup and dropoff, and the other cranes can always evade;
- precedences are acyclic;
- due dates are met by doing one activity at a time in topological order.

The manifest records each instance's parameters, seed, number of precedences and a trivial lower bound. That bound is the maximum of the work spread over the cranes and the longest ready-plus-work chain, ignoring deadheads and interference.

| Family | Instances | Layout | What it stresses |
|---|---|---|---|
| b4like | n 25/50/100, C 2 | like best4: 400 long, docks spread, many blocked retrievals | the original setting at three sizes |
| uniform | n 50/100, C 2/3 | uniform pickups and dropoffs, no precedences | interference without structure |
| dock_left | n 50/100, C 2/3 | all docks at the left end, bays near the docks | one-sided I/O: the left crane is the bottleneck |
| dock_both | n 50/100, C 3/4 | docks at both ends, 800 long | long transports across the runway |
| cross_dock | n 80, C 2/3/4 | docks in the middle | competition for the centre |
| dynamic | n 80, C 3 | Poisson releases, due-date windows, load 0.6/1.0 | online-like release dates and deadlines |
| long | n 100/200, C 4/5 | 1200 long, 12 docks | size and many cranes |
| blocking | n 50/100, C 2 | 90 % of retrievals blocked, chains | heavy precedences |

Each entry has three seeds. Instances that differ only in the number of cranes share a seed and so have nearly the same activities.

## Results

### crane_scheduling_best4.dat

50 activities, 2 cranes, 30 precedences, 60 s with 8 threads, with the strict decoder (before the entry decoder existed; with the entry decoder see [The entry decoder](#the-entry-decoder)):

| Seed | Makespan |
|---|---|
| 1 | 5919.13 |
| 2 | 5913.42 |
| 3 | 5861.81 |

Every plan passes the independent check. The trivial lower bound is 3111.7 (work / 2).

### Benchmark

[results/work2M/](results/work2M/), from `lib-0.1.0`, with the strict decoder on every instance (`--decoder strict` reproduces it: best4 with seed 1 gives 5916.771 again):

- **Budget:** a fixed 2 000 000 moves per thread, with 4 threads and seeds 1–3.
- **How it was run:** two runs at a time in one 8-thread slot of Solventia's machine lock:

  ```powershell
  python bench/run_bench.py --work 2000000 --seconds 600 --threads 4 --jobs 2 --seeds 1 2 3 --decoder strict --extra crane_scheduling_best4.dat --out results/work2M
  ```

- **Reproducible:** under a budget a run is deterministic for its seed and thread count; best4 run twice with seed 1 gave the same makespan both times.
- **Run times:** from 9 s to 121 s, 39 s on average. The 237 runs took about 80 minutes.

All 237 plans are feasible and pass the independent check.

| Family | Runs | Mean makespan | Mean gap to LB | Min gap | Max gap |
|---|---|---|---|---|---|
| b4like | 27 | 5850.4 | 52.5 % | 33.4 % | 81.5 % |
| uniform | 36 | 7713.1 | 84.8 % | 38.1 % | 155.9 % |
| dock_left | 36 | 10133.0 | 114.2 % | 61.8 % | 170.0 % |
| dock_both | 36 | 13706.1 | 169.6 % | 124.1 % | 220.2 % |
| cross_dock | 27 | 10609.9 | 148.3 % | 57.0 % | 263.4 % |
| dynamic | 18 | 11695.4 | 66.0 % | 28.7 % | 114.5 % |
| long | 36 | 8357.1 | 84.8 % | 41.0 % | 144.6 % |
| blocking | 18 | 7807.8 | 55.0 % | 43.1 % | 68.0 % |
| best4 (.dat) | 3 | 5946.1 | – | – | – |

The gap is to the trivial bound, which ignores deadheads and interference, so it is an upper bound on the true optimality gap, not an estimate of it. Read it as follows:

- **It grows with the number of cranes,** mostly because the bound spreads the work evenly over all cranes. In this layout the cranes block each other, and the bound doesn't see that. The mean gap is 58 % with 2 cranes, 122 % with 3, 155 % with 4 and 104 % with 5; the 5-crane instances are all in the 1200-long `long` family, where interference is lower.
- **Where the docks are matters most:**
  - The widest gaps are where every crane needs the same stretch of rail: docks at both ends with long transports across the runway (dock_both), and docks in the middle (cross_dock).
  - The blocking families are closest to the bound, because their precedence chains make the bound tight.
- **Seed noise is small:** makespans of the three seeds of an instance differ by 1.6 % on average and by 6.7 % at most.

Per-instance results are in [results/work2M/summary.md](results/work2M/summary.md) and [results.csv](results/work2M/results.csv).

### The entry decoder

[results/work2M_entry/](results/work2M_entry/) repeats the benchmark with the entry decoder.

- **Instances:** the 57 instances with at most 3 cranes plus best4. 4 and 5 cranes keep the strict decoder, so their results in work2M stand: dock_both_n50_c4_s1 and long_n100_c5_s1 with seed 1 give the same makespans again (9532.0 and 7199.5).
- **Budget:** the same as work2M, run the same way:

  ```powershell
  python bench/run_bench.py --work 2000000 --seconds 600 --threads 4 --jobs 2 --seeds 1 2 3 --max-cranes 3 --decoder entry --extra crane_scheduling_best4.dat --out results/work2M_entry
  ```

- **Check:** all 174 runs are feasible and pass the independent check.
- **Never worse:** no run is longer than the strict decoder's run with the same seed.
- **Run time:** 41 s per run on average, against 28 s for the same runs with the strict decoder, because the lambda is longer.

| Family | Runs | Change against strict, same seed: mean | Min | Max |
|---|---|---|---|---|
| b4like | 27 | −13.2 % | −19.1 % | −6.1 % |
| uniform | 36 | −19.0 % | −29.5 % | −7.8 % |
| dock_left | 36 | −15.4 % | −19.7 % | −11.2 % |
| dock_both (3 cranes) | 18 | −17.3 % | −21.0 % | −14.7 % |
| cross_dock (2 and 3 cranes) | 18 | −28.8 % | −34.7 % | −22.5 % |
| dynamic | 18 | −13.4 % | −19.4 % | −8.2 % |
| blocking | 18 | −13.0 % | −19.5 % | −8.8 % |
| best4 | 3 | −8.3 % (best 5450.8) | −8.7 % | −7.7 % |

By crane count the change is −14.7 % with 2 cranes and −19.3 % with 3.

Against the 300 s CP-SAT schedules, which started from strict plans, the entry decoder's best is shorter on 16 of the 25 instances, all of them with n = 50.

### The follow decoder

[results/work2M_follow/](results/work2M_follow/) repeats the benchmark with the follow decoder.

- **Instances:** the 30 instances with 2 cranes plus best4.
- **Budget:** the same as work2M, run the same way:

  ```powershell
  python bench/run_bench.py --work 2000000 --seconds 600 --threads 4 --jobs 2 --seeds 1 2 3 --max-cranes 2 --decoder follow --extra crane_scheduling_best4.dat --out results/work2M_follow
  ```

- **Check:** all 93 runs are feasible and pass the independent check.
- **Run time:** 37 s per run on average, against 31 s with entry.
- **Against entry:** one run is longer than the entry run with the same seed, b4like_n25_c2_s3 with seed 2, by 0.25 %. With the same state, follow's bound on a step is never later than entry's, but the states drift apart over the sequence, and the search takes different paths.

| Family (2 cranes) | Runs | Change against entry, same seed: mean | Min | Max |
|---|---|---|---|---|
| b4like | 27 | −8.4 % | −16.2 % | +0.3 % |
| uniform | 18 | −10.5 % | −15.0 % | −3.7 % |
| dock_left | 18 | −13.9 % | −19.4 % | −7.1 % |
| cross_dock | 9 | −6.5 % | −11.0 % | −1.6 % |
| blocking | 18 | −8.0 % | −11.5 % | −4.8 % |
| best4 | 3 | −13.9 % (best 4639.3) | −15.5 % | −12.4 % |

**best4 by decoder:** 5916.8 (strict), 5450.8 (entry) and 4639.3 (follow), the best of seeds 1–3. Its best lower bound is 4365.7, so the best plan is at most 6.3 % above the optimum.

**Gaps with every decoder at its best:** [results/gaps_follow.md](results/gaps_follow.md) uses follow with 2 cranes, entry with 3, and strict with 4 and 5 (`python bench/gaps.py --results results/work2M results/work2M_entry results/work2M_follow --out results/gaps_follow.md`).

| Family | Gap to best LB | Note |
|---|---|---|
| b4like | 7.4 % | 2 cranes, follow |
| blocking | 8.4 % | 2 cranes, follow |
| best4 | 7.5 % | follow |
| uniform | 30.8 % | 2 cranes follow, 3 entry |
| dock_left | 34.8 % | 2 cranes follow, 3 entry |
| cross_dock | 93.7 % | 2 follow, 3 entry, 4 strict |
| dynamic | 40.8 % | 3 cranes, entry |
| dock_both | 123.1 % | 3 entry, 4 strict |
| long | 70.5 % | 4–5 cranes, strict |

The 2-crane families are now within 7–8 % of the lower bound, the mean makespan over seeds. Where there are 3 or more cranes, the decoder is still the main loss.

### The track decoder

Track is the default (`--decoder auto`) for every crane count. It needs Solventia `main` ([Build and run](#build-and-run)).

**Checks.**
- **Independent check:** every crane_run plan below passes it.
- **Python replay:** [bench/decode.py](bench/decode.py) has the same rule. It replays crane_run's track plans exactly, at 2 to 5 cranes (best4, uniform_n50_c3_s1, dock_both_n50_c4_s1, cross_dock_n80_c4_s2, long_n100_c5_s1; largest difference 5e-9).
- **Random decodes:** [bench/randcheck.py](bench/randcheck.py) decodes random sequences and crane assignments and checks them with bench/trajcheck.py in continuous time. All 6 240 pass: 40 per instance on all 78 instances, plus 40 per instance of their first 12 activities ([results/randcheck_track.txt](results/randcheck_track.txt), [results/randcheck_track_prefix12.txt](results/randcheck_track_prefix12.txt)). The same check fails every decode when track's bounds are switched off.
- **Knot overflow:** in those random plans, the bound that keeps a crane's 8 breakpoints from overflowing sets 0.01 % of starts. With 6 breakpoints it set 1.6 %, and on cross_dock_n80_c4_s2 it made a plan 0.8 % longer, so the model keeps 8.

**Against proven optima** ([results/scale/vs_opt_track.csv](results/scale/vs_opt_track.csv), [results/scale3/vs_opt_track.csv](results/scale3/vs_opt_track.csv), [results/scale45/vs_opt.csv](results/scale45/vs_opt.csv)): crane_run, benchmark budget (2 000 000 moves, 4 threads), best of seeds 1–3. The 4- and 5-crane optima are new. [bench/scale.py](bench/scale.py) cut the first 4, 6 and 8 activities of dock_both_n50_c4_s1, cross_dock_n80_c4_s1, long_n100_c5_s1 and long_n100_c5_s2, and CP-SAT proved each in under a minute ([results/scale45/](results/scale45/)).

| Cranes | Instances | strict | follow | track | track at the optimum |
|---|---|---|---|---|---|
| 2 | 13 | 43.5 % | 4.8 % | 2.2 % (0–8.1 %) | 5 |
| 3 | 13 | 84.9 % | 15.5 % | 4.3 % (0–12.1 %) | 2 |
| 4 | 6 | 82.8 % | 17.0 % | 6.4 % (0–14.0 %) | 1 |
| 5 | 6 | 46.9 % | 6.1 % | 3.4 % (0–15.7 %) | 4 |

"At the optimum" means within CP-SAT's rounding (0.1 %).

**Where the rest comes from.** Three tests split what is left between search and the decoder's move model:

- **The floor** ([bench/floor.py](bench/floor.py)) is the best makespan track can express at all. It decodes every sequence that keeps the precedences with every crane assignment. That is feasible for the 16 sub-instances with up to 6 activities (4 with 4 or 5 cranes).
  - crane_run's best equals the floor on all 16. So on these, the search finds everything the decoder can express.
  - The floor itself is at the optimum on 10 of the 16. It is above on 6: by 1.1 % (2 cranes), 1.0 %, 6.0 %, 8.0 % and 12.1 % (3 cranes), and 14.0 % (dock_both_n50_c4_s1_k4).
- **Five times the budget** (10 000 000 moves, seed 1) on the four larger sub-instances with the largest losses: b4like_n25_c2_s1_k8 (8.1 %), b4like_n25_c2_s3_k10, uniform_n50_c3_s1_k8 (11.7 %) and uniform_n50_c3_s3_k12. All four gave exactly the makespans of the 2 000 000-move runs.
- **The optimum's own cranes** ([bench/optroute.py](bench/optroute.py)): with them fixed, a Python sequence search reaches 3.3 % above the optimum with 2 cranes, 6.1 % with 3, 17.2 % with 4 and 8.8 % with 5. That is an upper bound, since the search is not exhaustive; crane_run's own search, which may change the cranes too, does better everywhere.

So the remaining gap, 2–6 % on average, is the move model, not the search or the engine:

- **Moves start with their step and go straight.** An empty crane leaves for its pickup at S and picks up on arrival. Since S follows the sequence, a crane can't go ahead to its pickup and wait there, and it can't move part of the way and wait behind a neighbour. On uniform_n50_c3_s3_k4, in the optimum (398.6), crane 0 is at its pickup by about t = 37 and waits there until 200.5. Crane 2 heads for its pickup early, follows crane 1 and is pushed back by crane 1's loaded move. The best track can express is 430.6 (8.0 %).
- **Pushes are minimal.** A crane is never parked out of the way on purpose.
- **No slipping through ahead.** Track never starts a move that would pass before a neighbour arrives. On the 26 routings of the next section this costs nothing (track equals *exact*, which does allow it).

Closing that needs a different move model, for example a deadhead that may end before the pick (a wait at the pickup), with its own safety argument. That is a change to the decoder, not to the engine.

**Run time.** Track costs more per move than the other rules:
- best4, 2 cranes: 54 s alone, against follow's 20 s and strict's 13 s;
- long_n200_c5_s1: 852 s against strict's 115 s ([finding 4](#findings-for-solventia-development)).

Set-up isn't the cost: long_n200_c5_s1 with 10 moves takes 0.8 s.

**The benchmark with track** ([results/work2M_track/](results/work2M_track/)):

- **Instances and budget:** all 78 instances plus best4, at seed 1 only. 2 000 000 moves per thread, 4 threads, two runs at a time in one 8-thread slot, with a cap of 3000 s:

  ```powershell
  python bench/run_bench.py --work 2000000 --seconds 3000 --threads 4 --jobs 2 --seeds 1 --decoder track --extra crane_scheduling_best4.dat --out results/work2M_track
  ```

- **Check:** all 79 plans are feasible and pass the independent check, and bench/decode.py replays every one of them exactly (`python bench/replay.py --rule track results/work2M_track/plans/*.plan`).
- **best4:** 4575.3 with seed 1, in 89.7 s, two runs at a time. Its best lower bound is 4365.7, so the plan is at most 4.8 % above the optimum.
- **Run time:** 284 s per run on average: 119 s with 2 cranes, 237 s with 3, 479 s with 4 and 863 s with 5. The 79 runs took 3.1 hours.

| Family | Runs | Change against strict, seed 1: mean | Min | Max | Against the best earlier decoder, seed 1: mean | Max |
|---|---|---|---|---|---|---|
| b4like | 9 | −20.3 % | −30.5 % | −12.3 % | −0.6 % | +4.0 % |
| uniform | 12 | −34.6 % | −49.5 % | −17.1 % | −14.3 % | −0.8 % |
| dock_left | 12 | −33.9 % | −42.0 % | −20.3 % | −15.3 % | +0.5 % |
| dock_both | 12 | −52.1 % | −59.1 % | −45.0 % | −46.8 % | −33.7 % |
| cross_dock | 9 | −46.1 % | −60.6 % | −27.9 % | −28.4 % | +0.7 % |
| dynamic | 6 | −27.4 % | −38.6 % | −16.6 % | −16.7 % | −9.1 % |
| long | 12 | −26.5 % | −38.9 % | −13.3 % | −26.5 % | −13.3 % |
| blocking | 6 | −20.5 % | −25.6 % | −17.1 % | −0.3 % | +1.8 % |
| best4 | 1 | −22.7 % | | | −1.8 % | |

"The best earlier decoder" is the best of strict, entry and follow with the same seed. By crane count, the change against strict is −23.9 % with 2 cranes, −41.1 % with 3, −42.4 % with 4 and −31.3 % with 5.

**Not always better.** On 8 of the 30 two-crane instances, follow's or entry's seed-1 plan is shorter, by up to 4.0 % (b4like_n100_c2_s3: 7704.1 against follow's 7410.3). Track's bound on a step is never later than follow's from the same state, but the searches take different paths. More seeds would show whether that is noise.

**Gaps:** [results/gaps_track.md](results/gaps_track.md) (`python bench/gaps.py --results results/work2M results/work2M_track --out results/gaps_track.md`). Its "lost" column is 0 because gaps.py sees only the track plans, not the 8 shorter ones above, so read the gap to the best LB only.

| Family | Gap to best LB, track (seed 1) | Before: every decoder at its best (mean of seeds 1–3) |
|---|---|---|
| b4like | 6.6 % | 7.4 % |
| blocking | 7.4 % | 8.4 % |
| best4 | 4.8 % | 7.5 % |
| uniform | 9.1 % | 30.8 % |
| dock_left | 11.2 % | 34.8 % |
| dock_both | 14.6 % | 123.1 % |
| dynamic | 16.3 % | 40.8 % |
| cross_dock | 19.1 % | 93.7 % |
| long | 23.7 % | 70.5 % |

Every family is now within 25 % of the best lower bound. On the sub-instances with a proven optimum, track is 2–6 % above it ([Against proven optima](#the-track-decoder)), so most of what is left on the larger instances is likely the lower bound's weakness, not the plans'.

### Where the entry decoder loses

This splits the entry decoder's loss to the proven optima ([finding 3](#findings-for-solventia-development)) into its causes, on the 26 sub-instances with a proven optimum.

- **Python decoders:** [bench/decode.py](bench/decode.py) has the decoder in Python with both rules. [bench/replay.py](bench/replay.py) checks that they reproduce crane_run's plans step by step; all 52 best plans agree.
- **The exact decoder:** a third rule, *exact*. It makes the same moves as entry, and each pushed crane starts as soon as it is free. But it keeps every crane's whole trajectory, and starts each step at the earliest time from which the new moves are safe against all of them, in continuous time. So it keeps the start order and the move pattern, and drops only the compression of the history into a few state parts.
  - Its start is searched on a 1 s grid and refined, so its makespans are an upper bound on what the rule can do.
  - 15 600 random decodes of the entry and exact rules all pass bench/trajcheck.py.
- **The anchor R:** `bench/cpsat.py --route` ([bench/run_route.py](bench/run_route.py)) fixes the entry plan's routing, each activity's crane and each crane's order. It leaves times and positions free and solves for the best timing. All 26 runs were solved to optimality, and their schedules pass the trajectory check.
- **Search:** [bench/split.py](bench/split.py) also searches both Python decoders from the entry plan, with the same budget (20 000 evaluations, simulated annealing). The Python search never improved on crane_run's entry plans, so crane_run's search has converged for entry.

| Cranes | Entry above the optimum | Compression (entry → exact, same routing) | Rules exact keeps (exact → R) | Routing (R → optimum) | Exact with search, above the optimum |
|---|---|---|---|---|---|
| 2 (13) | 15.0 % | 2.1 % | 3.6 % | 8.9 % | 3.8 % (0–12.5 %, 3 at the optimum) |
| 3 (13) | 51.1 % | 20.0 % | 4.7 % | 21.9 % | 12.3 % (0–32.5 %, 2 at the optimum) |

How to read the table:

- **The routing share is mostly caused by the decoder.** The search picks routings that suit the decoder. Given the full history, the same search finds routings that bring the loss down to 3.8 % and 12.3 %.
- **So the compression of the history costs most of the loss.** That is about three quarters of it with 2 cranes and three quarters with 3.
- **The rest comes from the rules exact keeps:** the start order, starting every move as early as possible, and minimal pushes. They cost 4–12 %.

**The critical chain:** [bench/waits.py](bench/waits.py) follows each plan's critical chain back from the move that ends last, through whatever bounds each start. Its pieces add up to the makespan exactly.

| Plans | Share of the makespan on pieces reached through the neighbour's zone | through the same crane | through a pushed crane starting late |
|---|---|---|---|
| entry, 2 cranes | 26.8 % | 47.0 % | 9.2 % |
| entry, 3 cranes | 63.8 % | 23.9 % | 2.9 % |

With 3 cranes, almost two thirds of the makespan is spent on other cranes' moves that the next move waited for because of the zone rule.

**An example**, uniform_n50_c3_s1_k6, with entry's best routing:

- **Entry, 694.** Activity 2 on crane 2 (pickup 118) pushes crane 1 down to 108. That is within the safety distance of the stretch crane 0 swept, 15–162. So the step waits until crane 0 is free at 207.8.
- **What crane 0 actually did.** It served at 162 until 119 s and then moved down at full speed, so it was long gone from that part of the rail.
- **Exact, 405.** It sees this and starts the step at 145.7, when crane 2 is free. That is the optimum.

**What closes it:** knowing when a neighbour is past the part of its last move that can be anywhere in its stretch. The follow decoder keeps when the neighbour's last straight leg started, one more state part per crane.

| Cranes | Entry | Follow, same routing | Track, same routing | Exact, same routing | Follow with search (Python) | Follow, crane_run | Track, crane_run | Exact with search (Python) |
|---|---|---|---|---|---|---|---|---|
| 2 (13) | 15.0 % | 12.9 % | 12.7 % | 12.7 % | 8.3 % | 4.8 % | 2.2 % | 3.8 % |
| 3 (13) | 51.1 % | 32.6 % | 27.5 % | 27.5 % | 20.8 % | 15.5 % | 4.3 % | 12.3 % |

The follow rule passes the trajectory check on 7 800 random decodes, with 2 and 3 cranes. crane_run's search does better than the Python one, so the Python columns understate what a rule reaches. Track gives exactly exact's makespan on each of the 26 routings, in closed form instead of exact's search over start times; [The track decoder](#the-track-decoder) has the rest.

### How far from optimal?

The trivial bound says little, so two tools narrow the true gap from both sides. Both need Python with `scipy` and `ortools` (9.8 was used).

**Tighter lower bounds:** [bench/bounds.py](bench/bounds.py) writes [instances/bounds.csv](instances/bounds.csv) in a few seconds. Every bound is valid for the problem itself:

- *chain*: the longest ready-plus-work chain, plus the empty run to its first pickup;
- *crane set*: for each run of neighbouring cranes, the work of the activities that only those cranes can do, plus the least empty runs between them (an assignment problem), spread over the cranes and starting no earlier than the earliest ready time;
- *rail*: at most ⌊w/s⌋+1 cranes fit in a stretch of width w.

The crane-set bound is the best almost everywhere. For best4 it raises the bound from 3115 to 4366.

**Better schedules:** [bench/cpsat.py](bench/cpsat.py) is an exact event model in OR-Tools CP-SAT, for small instances:

- **Events:** every activity has three events (pick, end of service, end), and the model has every crane's position at each one.
- **Constraints:** speed between every two events, plus the safety gap and the ranges at the events.
- **Why that is enough:** straight lines between events then make a feasible trajectory.

Times and positions are rounded to 1/100, with slack, so the model is a slight relaxation. [bench/trajcheck.py](bench/trajcheck.py) checks every schedule it finds, independently of the model. With `--hint plan --verify` it accepts crane_run's plans.

**The CP-SAT run:** [bench/run_cpsat.py](bench/run_cpsat.py) ran CP-SAT on the 24 instances with n ≤ 50 and C ≤ 3, plus best4:

- **Setup:** 300 s each with 4 workers. Each run starts from the best crane_run plan as a hint, with its makespan as the cap.
- **How it was run:** two at a time in one 8-thread slot:

  ```powershell
  python bench/run_cpsat.py --results results/work2M --max-n 50 --max-cranes 3 --seconds 300 --workers 4 --jobs 2 --extra crane_scheduling_best4.dat --out results/cpsat
  ```

- **Results:** all 25 schedules pass the trajectory check. Each is better than the strict decoder's best, by 3.7 % to 25.6 % and 11.8 % on average.
- **Limit:** CP-SAT's own bound never rose above the analytic one. Its schedules are still 42 % above the bound on average, so the bound, not the schedules, is now the weak side.

**A bound without interference:** [bench/relax.py](bench/relax.py) drops the safety distance, so cranes may pass each other. What is left is an assignment and sequencing problem with empty runs between activities, a circuit per crane in CP-SAT. Its bound is valid for the real problem.

- **Setup:** 20 s per instance with 8 workers, results in [results/relax/relax.csv](results/relax/relax.csv).
- **Result:** it raises the bound on 19 of the 79 instances, by up to 9.6 %, mostly in dock_left and dock_both.
- **Limit:** on the b4like instances its own solutions are within 0.6–1.5 % of the analytic bound, so not even its optimum could raise the bound further. What the bounds miss is interference itself.

**Proving the optimum:** [bench/scale.py](bench/scale.py) measures how long CP-SAT needs for a proof as the instance grows.

- **Sub-instances:** it cuts an instance down to its first k activities in topological order, so each kept activity keeps its predecessors.
- **Each run:** CP-SAT with 2 workers and a 30-minute cap, hinted with a short crane_run plan. Larger sizes are skipped once a size hits the cap.
- **Instances:** the three b4like_n25_c2 seeds and uniform_n50_c3_s3, four at a time in one 8-thread slot.
- **Check:** every schedule passed the trajectory check.
- **Output:** results are in [results/scale/scale.csv](results/scale/scale.csv), and both decoders' runs on the solved sub-instances in [vs_opt.csv](results/scale/vs_opt.csv) (the strict decoder's earlier runs are in [crane_run_2M.csv](results/scale/crane_run_2M.csv)).

| Activities | Proven optimal | Time to prove | Strict decoder above the optimum (best of 3 seeds) |
|---|---|---|---|
| 4 | 4 of 4 | 1.4–3.8 s | 29–102 %, mean 51 % |
| 6 | 4 of 4 | 3.2–5.9 s | 41–68 %, mean 50 % |
| 8 | 4 of 4 | 16–42 s | 41–77 %, mean 57 % |
| 10 | 4 of 4 | 96–328 s | 41–80 %, mean 58 % |
| 12 | 2 of 4 | 1003 s, 1265 s; two not in 30 min | 27 % and 85 % |
| 15 | 0 of 2 | not in 30 min | – |

- **Growth:** the proof time grows about 6–7× for every two more activities, roughly 2.5× per activity.
- **Extrapolation:** from about 30 minutes at 12 activities, the n = 25 instances would need on the order of years with this model. Even at 2× per activity it would be about half a year.
- **Practical limit:** about 12 activities in half an hour.
- **What would change that:** a much stronger model rather than more time, for example one with a bound that sees interference.

[bench/gaps.py](bench/gaps.py) combines the bounds, the relaxation and CP-SAT into [results/gaps.md](results/gaps.md). *Gap* is the mean crane_run makespan over the best lower bound. *Lost* is the mean crane_run makespan over the best known schedule. The true gap of a run lies between the two:

| Family | Gap to trivial LB | Gap to best LB | Instances with CP-SAT | Lost to best known there | Gap to best LB there |
|---|---|---|---|---|---|
| b4like | 52.5 % | 35.6 % | 6 of 9 | 16.1 % | 37.1 % |
| uniform | 84.8 % | 71.6 % | 6 of 12 | 13.6 % | 70.9 % |
| dock_left | 114.2 % | 70.6 % | 6 of 12 | 18.2 % | 68.8 % |
| dock_both | 169.6 % | 141.8 % | 3 of 12 | 20.4 % | 116.0 % |
| cross_dock | 148.3 % | 134.3 % | – | – | – |
| dynamic | 66.0 % | 64.0 % | – | – | – |
| long | 84.8 % | 70.5 % | – | – | – |
| blocking | 55.0 % | 35.6 % | 3 of 6 | 6.1 % | 34.7 % |
| best4 | 91.1 % | 36.2 % | 1 of 1 | 10.6 % | 36.2 % |

These numbers are for the strict decoder. On the small instances it loses at least 6–20 % against the best known schedule, and at most 35–116 % against the bounds. The sub-instances suggest that the true loss is nearer the upper end: where the optimum is proven, the strict decoder is 27–102 % above it.

**With the entry decoder:** [results/gaps_entry.md](results/gaps_entry.md) has the same table, with work2M_entry for the instances with at most 3 cranes and work2M for the rest (`python bench/gaps.py --results results/work2M results/work2M_entry --out results/gaps_entry.md`).

| Family | Gap to trivial LB | Gap to best LB | Lost to best known (instances with CP-SAT) |
|---|---|---|---|
| b4like | 32.1 % | 17.5 % | 2.8 % |
| uniform | 47.7 % | 37.2 % | 1.9 % |
| dock_left | 80.6 % | 43.9 % | 2.6 % |
| dock_both (3 entry, 4 strict) | 149.3 % | 123.1 % | 4.2 % |
| cross_dock (2–3 entry, 4 strict) | 107.8 % | 96.2 % | – |
| dynamic | 42.6 % | 40.8 % | – |
| long (strict) | 84.8 % | 70.5 % | – |
| blocking | 34.7 % | 17.8 % | 1.7 % |
| best4 | 75.2 % | 24.9 % | 1.4 % |

*Lost* is now small because the best known schedule is mostly the entry decoder's own best run, so it says little. The proven optima are the better measure: the entry decoder is 15 % above them with 2 cranes and 47 % with 3 ([finding 3](#findings-for-solventia-development)).

**Against proven optima:** [bench/vs_opt.py](bench/vs_opt.py) runs both decoders with the benchmark budget on every sub-instance that CP-SAT solved to optimality. It writes [results/scale/vs_opt.csv](results/scale/vs_opt.csv); the results are in finding 3.
