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
| [bench/](bench/) (other scripts) | lower bounds, the CP-SAT models, the gap table, the comparison with proven optima ([How far from optimal?](#how-far-from-optimal)) and the decoder analysis ([Where the entry decoder loses](#where-the-entry-decoder-loses)) |
| [results/](results/) | results of the runs reported below |

## Build and run

Needs CMake ≥ 3.28 and a C++20 compiler (tested with MSVC 19.51, Visual Studio 2026). CMake fetches Solventia (its engine folder only) with FetchContent.

```powershell
cmake -S . -B build
cmake --build build --config Release --parallel 8
build\Release\crane_run.exe crane_scheduling_best4.dat 60 --threads 8 --seed 1 --out best4.plan
```

`-DSOLVENTIA_GIT=<path or URL>` and `-DSOLVENTIA_TAG=<tag, branch or commit>` choose where the engine comes from (default: the GitHub repository at `lib-0.1.0`). Build Release: the engine is slow in Debug.

`crane_run <instance> <seconds> [--threads n] [--seed s] [--work units] [--decoder auto|strict|entry|follow] [--out plan.txt]` prints the plan's check and a last line `RESULT <makespan> <feasible 0|1> <seconds>`. Exit code 0 means the plan passed the independent check, 2 means it failed, 1 means bad input. `--work` sets a fixed work budget per thread (Solventia's `Hints::work`). The run is then reproducible for a given seed and thread count, and independent of machine load; `<seconds>` becomes a cap. `--decoder` chooses the decoder's rule for a neighbour that is still moving ([The model](#the-model)). The default, `auto`, is `follow` with 2 cranes, `entry` with 3, and `strict` with 4 and 5. The plan file has one line per step:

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

On top of that come the step's start, pick and end times, which gives 5 C + 3 parts. A step for activity *a* on crane *k*:

1. *k* goes to the pickup, then to the dropoff. Every other crane *c* is pushed just far enough to keep |c − k|·safety to *k*, as in the Hexaly model. The cranes that move form one block of neighbours around *k*.
2. When the step starts, and when each crane starts moving in it, is decided by one of three rules (`--decoder`).

   **strict**, the original rule. The step starts at S, the maximum of:
   - the previous step's S;
   - the ready time minus *k*'s deadhead;
   - the free time of every crane that moves;
   - the free time of a standing neighbour of the moving block whose last swept stretch comes within the safety distance of that block's sweep;
   - the free time of every crane whose last activity is a predecessor of *a*.

   All moving cranes start at S at the same speed. A pushed crane never travels further than the crane that pushes it, so it is out of the way in time.

   **entry**, used up to 3 cranes. A neighbour is only waited for as long as it could actually be met:
   - *k* starts at S, and S is at least its own free time.
   - A pushed crane starts its move as soon as it is free, at max(S, its free time).
   - A moving crane *m* and its neighbour *d* on the side away from *k*: *m* must not come within the safety distance of *d*'s last swept stretch before *d* is free.
     - *m*'s path is known: a pushed crane moves straight, and *k* goes to the pickup, serves, then goes to the dropoff. So τ, the time from *m*'s start until it would come that close, is known too.
     - The rule is max(S, *m*'s free time) + τ ≥ *d*'s free time. That is a bound on S, unless *m* only starts late enough anyway.
     - Once *d* is free, a pushed *d* moves away at full speed, so *m*, which is never faster, can't catch up with it.
   - Predecessors only bound the pick: the pick is no earlier than the predecessor's crane is free.
   - A pushed crane that starts late keeps the stretch of its previous move in its swept stretch until it is free again.

   Entry is not a strict relaxation of strict: a pushed crane that starts late keeps its old stretch for longer, so in rare cases it can wait where strict would not. In the benchmark no entry run was longer than the strict run with the same seed.

   **follow**, used with 2 cranes. As entry, but for a neighbour *d* that doesn't move in this step, the bound is when *d*'s last move entered its final straight leg (its loaded move, or its push), not when *d* is free.
   - Only before that can *d* be anywhere in its swept stretch.
   - From then on it moves at full speed, either away from *m*, which can then follow it, or towards its final position, which *m*'s targets keep clear of.
   - It needs one more state part per crane, the time that leg starts.
3. The pick is S plus the deadhead; the end adds the service and the loaded travel.

*Why this is all the history the decoder needs.* S never decreases along the sequence, and every crane finishes a move before it starts the next. So at S only a crane's last move can still be under way, and until the crane is free it stays inside its last swept stretch. Cranes keep their order, so a moving crane can only meet its neighbour; a crane further away is shielded by that neighbour.

**Ranges.** The push targets depend only on the crane, pickup and dropoff. So whether every crane stays within `[MinPos_c, MaxPos_c]` is known per activity and crane in advance. The crane domain of each activity is exactly the cranes for which it does, which is an interval. Nothing is penalised.

**Constraint:** end ≤ due date. **Objectives**, lexicographic: the makespan (when the last crane stops), then the sum of activity ends as a tie-breaker.

**Independent check** ([src/check.cpp](src/check.cpp)). It turns the plan into piecewise-linear trajectories:

- the assigned crane goes to the pickup at speed, serves there, then goes to the dropoff;
- a pushed crane moves at speed from its move start, which is the step's start or later.

It checks that no crane's moves overlap in time, and the ready times, predecessors and due dates. It also checks the safety distance and the ranges at every breakpoint of every trajectory, which is exact for piecewise-linear motion. It doesn't reuse the decoder's rules.

### Differences from the Hexaly model

The decoder is a safe restriction of the `.lsp` model, not a one-to-one port, so makespans are not directly comparable with Hexaly runs of the `.lsp`.

- **Following.** When a crane follows a neighbour that moves away in the same direction, the `.lsp` lets it wait only until the neighbour's pickup.
  - The **strict** decoder waits until the neighbour's whole move has ended. This is the main source of its conservatism.
  - The **entry** decoder only waits until the crane would come within the safety distance of the stretch the neighbour swept. That is far less, but it still treats the whole stretch as occupied until the neighbour is free.
  - The **follow** decoder waits only until the neighbour has entered its last straight leg. That is close to the `.lsp`'s rule, which waits only until the neighbour's pickup, and safer. It needs one more state part per crane and fits Solventia's tape only with 2 cranes.
- **Deadhead sweep.** The `.lsp` doesn't count the sweep of the empty run to the pickup for interference; here it counts.
- **Start order.** Steps start in sequence order, i.e. the sequence is the start-time order.
- **Allowed.** The `.lsp` reads an `Allowed` block that `crane_scheduling_best4.dat` doesn't contain; it also tests it with a decision index (`AllowedOne[act][c]` with `c` undefined). Here `Allowed` is optional (detected by the number of values), must be contiguous per activity, and is intersected with the range-feasible cranes.

### Limits

- **At most 5 cranes.** A Solventia scan has at most 32 state parts, and its lambda must fit the engine's tape of 256 registers. Five cranes use 28 parts and fit the tape. More cranes would need a custom decoder operator.
- **The entry decoder only up to 3 cranes.** It needs no more state parts, but more registers: 89·C − 17, so 250 for 3 cranes and 339 for 4. The 4- and 5-crane instances use the strict decoder.
- **The follow decoder only with 2 cranes.** It needs one more state part per crane and 175 registers for 2 cranes. With 3 it would need 271.
- **Positions are not decisions.** Pushes are the minimal ones, so a crane is never parked out of the way on purpose.

### Findings for Solventia development

This repository is a production-model user of Solventia: it tests the engine on a real industrial problem. What the model ran into with `lib-0.1.0`:

1. **The lambda tape of 256 registers is too small for this problem.**
   - **The limit.** It is `prototypes/engine/include/solventia/ops/core.hpp:125`, and it fails with `prototype: lambda too large for the tape`.
   - **What it forces.** The first, straightforward decoder failed at 3 cranes. To reach 5, the lambda had to be cut down by hand:
     - only adjacent crane pairs are checked;
     - range feasibility moved into the crane domain;
     - shared terms are computed once.
   - **What it blocks.** The entry decoder ([The model](#the-model)) needs no more state, only more registers, and it fits only up to 3 cranes. The follow decoder needs one more state part per crane and fits only with 2 cranes. So the register limit, not the problem, decides the decoder: follow with 2 cranes, entry with 3, and the strict, conservative restriction with 4 and 5.
   - **Measured cost.** Measured on a copy of the engine that prints the register count of each compiled lambda:
     - The strict decoder takes 19 + 43·C registers: 105, 148, 191 and 234 for 2 to 5 cranes. Each crane costs 5 arguments (its state parts), 1 constant and about 37 operations.
     - The entry decoder takes 89·C − 17: 161, 250 and 339 for 2 to 4 cranes. That leaves 6 to spare at 3 cranes and is 83 over at 4.
     - The follow decoder takes 175, 271 and 367 for 2 to 4 cranes, 7 more per crane than entry. With 3 cranes it is 15 over.
   - **With a tape of 512 registers:**

     | Decoder | 2 | 3 | 4 | 5 cranes |
     |---|---|---|---|---|
     | strict | 105 | 148 | 191 | 234 |
     | entry | 161 | 250 | 339 | ≈ 428 |
     | follow | 175 | 271 | 367 | ≈ 463, but 33 state parts |

     The values for 5 cranes are extrapolated: 89 and 96 registers more per crane. So follow would fit up to 4 cranes and entry up to 5. Follow with 5 cranes also needs more than 32 state parts (`kMaxParts`, item 2). On the proven optima, follow would bring the 3-crane loss from 51 % (entry) to about 21 % (Python decoder, same search).
   - **What is left for a follow rule.** A rule that follows a neighbour's actual position needs about 3 more state parts per crane, and registers for them and for its logic.
     - On top of the strict decoder, that would leave about 72 operations per crane with 2 cranes, 33 with 3 and 13 with 4.
     - The follow decoder needs only one of those parts per crane (see [The model](#the-model)). It fits with 2 cranes and is 15 registers over with 3.
   - **What it costs.** With 3 cranes the follow rule would bring the loss to the proven optima from 51.1 % to 20.8 % (Python decoder, the same search). The lambda would have to fit 271 registers into 256. The obvious savings are on the engine's side: merging identical constants and repeated comparisons.
   - **Contributing factors.** Every argument, every constant node and every operation takes a register. Identical constants are not merged, and C++ code that unrolls per crane grows the tape linearly in C.
2. **A scan has at most 32 state parts** (`kMaxParts`). The follow decoder has 6 C + 3 parts, so even with a larger tape it could go to at most 4 cranes. Following a neighbour's exact position (its start time, start and via point, about 8 C + 3 parts) would allow at most 3.
3. **The decoder's interference rule costs most of the gap, and more search doesn't recover it.**
   - **The evidence.** CP-SAT proved the optimum of 18 sub-instances with 4–12 activities ([How far from optimal?](#how-far-from-optimal)). With the benchmark budget (2 000 000 moves, 4 threads, best of seeds 1–3):

     | Decoder | 2 cranes (13) | 3 cranes (13) |
     |---|---|---|
     | strict | 27.5–60.6 % above the optimum, mean 43.5 % | 56.9–102.4 %, mean 84.9 % |
     | entry | 0.0–24.2 %, mean 15.0 % | 26.7–71.3 %, mean 51.1 % |
     | follow | 0.0–9.8 %, mean 4.8 % | – (doesn't fit) |

     The 2-crane instances are prefixes of the three b4like_n25_c2 instances. The 3-crane ones are prefixes of uniform_n50_c3_s3 (4–12 activities), uniform_n50_c3_s1 and dock_left_n50_c3_s2 (4–10 activities each; [results/scale3/](results/scale3/)).

   - **Not the search.** On instances this small the search sees everything the decoder can express. On the full b4like_n25_c2_s1, ten times the budget improved the strict decoder's makespan by only 0.5 %.
   - **The cause.** The strict rule waits until a neighbour's whole last move has ended whenever the step's stretch of rail comes within the safety distance of the neighbour's stretch. Where cranes share the rail, this runs almost every move one after another. On the 4-activity uniform_n50_c3_s3_k4, the strict decoder's four steps run strictly in sequence (makespan 807), while the optimum runs them side by side (399).
   - **What the entry decoder recovers.** It waits only until a crane would come within the safety distance, and it starts each pushed crane as soon as it is free. That needs no new state, only registers, so it fits only up to 3 cranes (item 1). It recovers about two thirds of the loss with 2 cranes and almost half with 3.
   - **Where the rest goes** ([Where the entry decoder loses](#where-the-entry-decoder-loses)). With the full history of every crane, the same moves and the same search, the decoder would be 3.8 % above the optimum with 2 cranes and 12.3 % with 3. So most of what is left is the compression of the history into the scan's state.
   - **What the follow decoder recovers** (2 cranes): it bounds a waiting step by when the neighbour entered its last straight leg, not by when the neighbour is free. That brings the loss to the proven optima down to 4.8 % (0–9.8 %), with crane_run's own search and the benchmark budget.
   - **What is still missing.**
     - With 3 cranes, the follow rule doesn't fit the tape (item 1), so the 3-crane instances keep entry's 51 %.
     - Every move starts as early as possible, and pushes are minimal. With the full history the loss would still be 3.8 % with 2 cranes and 12.3 % with 3 ([Where the entry decoder loses](#where-the-entry-decoder-loses)).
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

| Cranes | Entry | Follow, same routing | Follow with search (Python) | Follow, crane_run | Exact with search |
|---|---|---|---|---|---|
| 2 (13) | 15.0 % | 12.9 % | 8.3 % | 4.8 % | 3.8 % |
| 3 (13) | 51.1 % | 32.6 % | 20.8 % | – (271 registers) | 12.3 % |

The follow rule passes the trajectory check on 7 800 random decodes, with 2 and 3 cranes. crane_run's search does better than the Python one (4.8 % against 8.3 %), so the Python column understates what crane_run would reach with 3 cranes if the rule fit.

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
