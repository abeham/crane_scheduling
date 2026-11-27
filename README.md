# crane_scheduling

Scheduling gantry cranes that share one runway, modelled with the [Solventia](https://github.com/Solentia-GmbH/Solventia) engine (branch `release/lib`, tag `lib-0.1.0`), plus a parameterisable instance generator and a benchmark set.

The problem follows the Hexaly model `crane_scheduling_best4.lsp` (not in the repository): `C` cranes on a rail can't pass each other and must keep `SafetyDistance` between neighbours. Each activity carries one load from its pickup to its dropoff position, on one crane, no earlier than its ready time and by its due date. Precedences say which activities must be finished before another may start: typically the loads that block a bay must be relocated first. A crane that is in the way is pushed aside. Minimise the makespan.

| Path | What it holds |
|---|---|
| [src/model.cpp](src/model.cpp) | the Solventia model: decisions, the decoder (one scan), constraints, objectives |
| [src/data.cpp](src/data.cpp), [src/data.hpp](src/data.hpp) | the instance format and the data and plan types |
| [src/check.cpp](src/check.cpp) | an independent check of a plan in continuous time |
| [src/run.cpp](src/run.cpp) | the driver `crane_run` |
| [generator/cranegen.py](generator/cranegen.py), [generator/families.toml](generator/families.toml) | the instance generator and the benchmark families |
| [instances/](instances/) | the generated benchmark (78 instances, 8 families) and its `manifest.csv` |
| [bench/run_bench.py](bench/run_bench.py) | runs the model on the benchmark and writes `results/<tag>/` |
| [results/](results/) | results of the runs reported below |

## Build and run

Needs CMake ≥ 3.28 and a C++20 compiler (tested with MSVC 19.51, Visual Studio 2026). CMake fetches Solventia (its engine folder only) with FetchContent.

```powershell
cmake -S . -B build
cmake --build build --config Release --parallel 8
build\Release\crane_run.exe crane_scheduling_best4.dat 60 --threads 8 --seed 1 --out best4.plan
```

`-DSOLVENTIA_GIT=<path or URL>` and `-DSOLVENTIA_TAG=<tag, branch or commit>` choose where the engine comes from (default: the GitHub repository at `lib-0.1.0`). Build Release: the engine is slow in Debug.

`crane_run <instance> <seconds> [--threads n] [--seed s] [--work units] [--out plan.txt]` prints the plan's check and a last line `RESULT <makespan> <feasible 0|1> <seconds>`. Exit code 0 means the plan passed the independent check, 2 means it failed, 1 means bad input. `--work` sets a fixed work budget per thread (Solventia's `Hints::work`). The run is then reproducible for a given seed and thread count, and independent of machine load; `<seconds>` becomes a cap. The plan file has one line per step: the activity, the crane, the start, pick and end times, and every crane's position after the step.

## The model

**Decisions.** `order(m, activities, preds)` is the sequence in which activities start, and it keeps the precedences. `m.ints(N, lo_a, hi_a)` gives the crane of each activity.

**Decoder.** It is one `scan` along the sequence. Its state per crane is:

- position and free time;
- the stretch of rail swept in its last move;
- its last activity.

On top of that come the step's start, pick and end times, which gives 5 C + 3 parts. A step for activity *a* on crane *k*:

1. *k* goes to the pickup, then to the dropoff. Every other crane *c* is pushed just far enough to keep |c − k|·safety to *k*, as in the Hexaly model. The cranes that move form one block of neighbours around *k*.
2. The step starts at S, the maximum of:
   - the previous step's S;
   - the ready time minus *k*'s deadhead;
   - the free time of every crane that moves;
   - the free time of a standing neighbour of the moving block whose last swept stretch comes within the safety distance of that block's sweep;
   - the free time of every crane whose last activity is a predecessor of *a*.
3. All moving cranes start at S at the same speed. A pushed crane never travels further than the crane that pushes it, so it is out of the way in time.

*Why this is all the history the decoder needs.* S never decreases along the sequence, so every earlier move of a crane ended before its last move began. Only a crane's last move can still be under way at S. Cranes keep their order, so a crane beyond a standing neighbour is shielded by that neighbour.

**Ranges.** The push targets depend only on the crane, pickup and dropoff. So whether every crane stays within `[MinPos_c, MaxPos_c]` is known per activity and crane in advance. The crane domain of each activity is exactly the cranes for which it does, which is an interval. Nothing is penalised.

**Constraint:** end ≤ due date. **Objectives**, lexicographic: the makespan (when the last crane stops), then the sum of activity ends as a tie-breaker.

**Independent check** ([src/check.cpp](src/check.cpp)). It turns the plan into piecewise-linear trajectories:

- the assigned crane goes to the pickup at speed, serves there, then goes to the dropoff;
- a pushed crane moves at speed from the step's start.

It checks that no crane's moves overlap in time, and the ready times, predecessors and due dates. It also checks the safety distance and the ranges at every breakpoint of every trajectory, which is exact for piecewise-linear motion. It doesn't reuse the decoder's rules.

### Differences from the Hexaly model

The decoder is a safe restriction of the `.lsp` model, not a one-to-one port, so makespans are not directly comparable with Hexaly runs of the `.lsp`.

- **Following.** When a crane follows a neighbour that moves away in the same direction, the `.lsp` lets it wait only until the neighbour's pickup. Here it waits until the neighbour's whole move has ended. This is the main source of conservatism. Doing better needs the neighbour's start time and via point in the state (about three more parts per crane), which the scan's limits don't allow beyond 3 cranes.
- **Deadhead sweep.** The `.lsp` doesn't count the sweep of the empty run to the pickup for interference; here it counts.
- **Start order.** Steps start in sequence order, i.e. the sequence is the start-time order.
- **Allowed.** The `.lsp` reads an `Allowed` block that `crane_scheduling_best4.dat` doesn't contain; it also tests it with a decision index (`AllowedOne[act][c]` with `c` undefined). Here `Allowed` is optional (detected by the number of values), must be contiguous per activity, and is intersected with the range-feasible cranes.

### Limits

- **At most 5 cranes.** A Solventia scan has at most 32 state parts, and its lambda must fit the engine's tape of 256 registers. Five cranes use 28 parts and fit the tape. More cranes would need a custom decoder operator.
- **Positions are not decisions.** Pushes are the minimal ones, so a crane is never parked out of the way on purpose.

### Findings for Solventia development

This repository is a production-model user of Solventia: it tests the engine on a real industrial problem. What the model ran into with `lib-0.1.0`:

1. **The lambda tape of 256 registers is too small for this problem.**
   - **The limit.** It is `prototypes/engine/include/solventia/ops/core.hpp:125`, and it fails with `prototype: lambda too large for the tape`.
   - **What it forces.** The first, straightforward decoder failed at 3 cranes. To reach 5, the lambda had to be cut down by hand:
     - only adjacent crane pairs are checked;
     - range feasibility moved into the crane domain;
     - shared terms are computed once.
   - **What it blocks.** The follow rule that would make the model equivalent to the `.lsp` (see [Following](#differences-from-the-hexaly-model)) doesn't fit for 5 cranes. So the 5-crane model is a conservative restriction because of the register limit, not because of the problem.
   - **Measured cost.** The decoder's lambda takes 19 + 43·C registers: 105, 148, 191 and 234 for 2 to 5 cranes. Each crane costs 5 arguments (its state parts), 1 constant and about 37 operations. This was measured on a copy of the engine that prints the register count of each compiled lambda.
   - **What is left for the follow rule.** With 3 more state parts per crane, the spare registers per crane, minus those 3 arguments, leave this many operations for the rule:
     - 2 cranes: about 72;
     - 3 cranes: about 33;
     - 4 cranes: about 13, which is too few.
   - **Contributing factors.** Every argument, every constant node and every operation takes a register. Identical constants are not merged, and C++ code that unrolls per crane grows the tape linearly in C.
2. **A scan has at most 32 state parts** (`kMaxParts`). With the follow rule the state would be about 8 C + 3 parts, so at most 3 cranes, even with a larger tape.
3. **The conservative decoder loses 27–102 % against the proven optimum, and more search doesn't recover it.**
   - **The evidence.** CP-SAT proved the optimum of 18 sub-instances with 4–12 activities ([How far from optimal?](#how-far-from-optimal)). crane_run with the benchmark budget (2 000 000 moves, 4 threads, seeds 1–3) stays 27–102 % above it, 54 % on average, and the loss doesn't shrink with size. On the full instances with n ≤ 50, CP-SAT's schedules were 3.7–25.6 % shorter than crane_run's best.
   - **Not the search.** On instances this small the search sees everything the decoder can express. On the full b4like_n25_c2_s1, ten times the budget improved the makespan by only 0.5 %.
   - **The cause.** It is the decoder's interference rule. When a step's stretch of rail comes within the safety distance of the stretch a standing neighbour swept in its last move, the step waits until that move has ended. Where cranes share the rail, this runs almost every move one after another. On the 4-activity uniform_n50_c3_s3_k4, crane_run's four steps run strictly in sequence (makespan 807), while the optimum runs them side by side (399).
   - **What it would take.** Letting a crane follow a moving neighbour needs that neighbour's trajectory in the state: at least its start time and via point, about three more parts per crane. That needs a larger tape and more state parts (items 1 and 2).
4. **Smaller notes:**
   - The error names neither the lambda nor its register count, so finding the margin takes trial and error.
   - The scan's arity is fixed by the lambda's signature. A model with a runtime number of resources needs a template per count and a dispatch. A generic variadic lambda (`[](auto... a)`) works for this.
   - `Int` has no default constructor, so `std::array<Int, C>` needs care.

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

50 activities, 2 cranes, 30 precedences, 60 s with 8 threads:

| Seed | Makespan |
|---|---|
| 1 | 5919.13 |
| 2 | 5913.42 |
| 3 | 5861.81 |

Every plan passes the independent check. The trivial lower bound is 3111.7 (work / 2).

### Benchmark

[results/work2M/](results/work2M/), from `lib-0.1.0`:

- **Budget:** a fixed 2 000 000 moves per thread, with 4 threads and seeds 1–3.
- **How it was run:** two runs at a time in one 8-thread slot of Solventia's machine lock:

  ```powershell
  python bench/run_bench.py --work 2000000 --seconds 600 --threads 4 --jobs 2 --seeds 1 2 3 --extra crane_scheduling_best4.dat --out results/work2M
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

- **Results:** all 25 schedules pass the trajectory check. Each is better than crane_run's best, by 3.7 % to 25.6 % and 11.8 % on average.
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
- **Output:** results are in [results/scale/scale.csv](results/scale/scale.csv), and crane_run's runs on the solved sub-instances in [crane_run_2M.csv](results/scale/crane_run_2M.csv).

| Activities | Proven optimal | Time to prove | crane_run above the optimum (best of 3 seeds) |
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

So on the small instances crane_run loses at least 6–20 % against the best known schedule, and at most 35–116 % against the bounds. The sub-instances suggest that the true loss is nearer the upper end: where the optimum is proven, crane_run is 27–102 % above it.
