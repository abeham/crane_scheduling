// Driver: reads an instance, solves it with Solventia (src/model.cpp), checks the plan
// independently (src/check.cpp) and writes it.
//
//   crane_run <instance.dat> <seconds> [--threads n] [--seed s] [--work units] [--decoder auto|strict|entry|follow|track] [--out plan.txt]
//             [--slice s] [--stop-file f] [--pickup-share r]
//
// Prints `RESULT <makespan> <feasible 0|1> <seconds used>`. Exit code 0 when the plan passes
// the check, 2 when it doesn't, 1 on bad input.
//
// --slice s solves in slices of s seconds, each started from the previous slice's plan (with
// seed + slice number), and writes the plan (--out) after every slice; it stops early once the
// file --stop-file exists. The engine has no way to stop a solve from outside or to report its
// incumbent, so this is how the demo UI (ui/server.py) shows the plan while it improves and
// stops a run. On stderr each slice starts with `SLICE <seconds since the run started>` (the
// times of the engine's SOLVENTIA_LOG lines are per solve) and ends with
// `PLAN <seconds> <makespan> <feasible 0|1>`. Not with --work, which is reproducible as one solve.
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>

#include "check.hpp"
#include "data.hpp"

int main(int argc, char** argv) {
    if (argc < 3) {
        std::fprintf(stderr, "usage: crane_run <instance.dat> <seconds> [--threads n] [--seed s] [--work units] [--decoder auto|strict|entry|follow|track] [--out plan.txt] [--slice s] [--stop-file f]\n");
        return 1;
    }
    int threads = 0;
    long long seed = -1, work = 0;
    double slice = 0, pickShare = 1;
    std::string out, stopFile;
    Decoder decoder = Decoder::Auto;
    for (int i = 3; i + 1 < argc; i += 2) {
        if (!std::strcmp(argv[i], "--threads")) threads = std::atoi(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--seed")) seed = std::atoll(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--out")) out = argv[i + 1];
        else if (!std::strcmp(argv[i], "--work")) work = std::atoll(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--slice")) slice = std::atof(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--stop-file")) stopFile = argv[i + 1];
        else if (!std::strcmp(argv[i], "--pickup-share")) pickShare = std::atof(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--decoder")) {
            if (!std::strcmp(argv[i + 1], "strict")) decoder = Decoder::Strict;
            else if (!std::strcmp(argv[i + 1], "entry")) decoder = Decoder::Entry;
            else if (!std::strcmp(argv[i + 1], "follow")) decoder = Decoder::Follow;
            else if (!std::strcmp(argv[i + 1], "track")) decoder = Decoder::Track;
            else if (!std::strcmp(argv[i + 1], "auto")) decoder = Decoder::Auto;
            else { std::fprintf(stderr, "--decoder: auto, strict, entry, follow or track\n"); return 1; }
        }
        else { std::fprintf(stderr, "unknown option %s\n", argv[i]); return 1; }
    }
    CraneData in;
    std::string err;
    if (!loadCraneData(argv[1], in, err)) { std::fprintf(stderr, "%s: %s\n", argv[1], err.c_str()); return 1; }
    in.pickShare = pickShare;
    int precs = 0;
    for (const auto& p : in.pred) precs += static_cast<int>(p.size());
    std::printf("instance: %d activities, %d cranes, %d precedences, safety %g, speed %g, service %g\n",
                in.n, in.cranes, precs, in.safety, in.speed, in.service);

    // the plan file; written to a temporary name first, so that a reader never sees half of it
    auto write = [&](const CranePlan& plan, const CheckResult& chk) {
        if (out.empty()) return;
        const std::string tmp = out + ".tmp";
        {
            std::ofstream f(tmp);
            f.precision(12);
            f << "# makespan " << chk.makespan << " feasible " << (plan.feasible && chk.ok ? 1 : 0);
            if (in.pickShare != 1) f << " pickup_share " << in.pickShare;      // read by bench/cranedat.py plan_share
            f << "\n";
            f << "# step activity crane start pick end";
            for (int c = 0; c < in.cranes; ++c) f << " pos" << c;
            for (int c = 0; c < in.cranes; ++c) f << " move" << c;
            f << "\n";
            for (size_t i = 0; i < plan.steps.size(); ++i) {
                const CraneStep& s = plan.steps[i];
                f << i << ' ' << s.activity << ' ' << s.crane << ' ' << s.start << ' ' << s.pick << ' ' << s.end;
                for (double x : s.pos) f << ' ' << x;
                for (double x : s.move) f << ' ' << x;
                f << '\n';
            }
        }
        std::error_code ec;
        std::filesystem::rename(tmp, out, ec);
        if (ec) {
            std::filesystem::remove(out, ec);
            std::filesystem::rename(tmp, out, ec);
        }
    };
    const auto t0 = std::chrono::steady_clock::now();
    auto since = [&] { return std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count(); };

    const double total = std::atof(argv[2]);
    CranePlan plan;
    try {
        if (slice <= 0 || work > 0) {
            plan = solveCranes(in, total, threads, seed, work, decoder);
        } else {
            WarmStart warm;
            bool have = false;
            for (long long k = 0;; ++k) {
                const double left = total - since();
                if (left <= 0.05) break;
                std::fprintf(stderr, "SLICE %.3f\n", since());
                std::fflush(stderr);
                CranePlan p = solveCranes(in, std::min(slice, left), threads, seed < 0 ? -1 : seed + k, 0, decoder,
                                          have ? &warm : nullptr);
                // a slice started from the plan is never worse by the search's score; keep the
                // better one by makespan all the same
                if (!have || (p.feasible && (!plan.feasible || p.makespan <= plan.makespan))) plan = std::move(p);
                have = true;
                warm.seq.clear();
                warm.crane.assign(static_cast<size_t>(in.n), 0);
                for (const CraneStep& s : plan.steps) {
                    warm.seq.push_back(s.activity);
                    warm.crane[static_cast<size_t>(s.activity)] = s.crane;
                }
                const CheckResult chk = checkPlan(in, plan);
                write(plan, chk);
                std::fprintf(stderr, "PLAN %.3f %.6f %d\n", since(), chk.makespan, plan.feasible && chk.ok ? 1 : 0);
                std::fflush(stderr);
                if (!stopFile.empty() && std::filesystem::exists(stopFile)) break;
            }
        }
    } catch (const std::exception& e) {
        std::fprintf(stderr, "solve failed: %s\n", e.what());
        return 1;
    }
    const double used = since();
    const CheckResult chk = checkPlan(in, plan);
    for (const auto& e : chk.errors) std::printf("check: %s\n", e.c_str());
    std::printf("plan: makespan %.2f (solver %.2f), solver feasible %d, check %s, smallest crane gap %.2f\n",
                chk.makespan, plan.makespan, plan.feasible ? 1 : 0, chk.ok ? "ok" : "FAILED", chk.minGap);
    write(plan, chk);
    const bool feasible = plan.feasible && chk.ok;
    std::printf("RESULT %.6f %d %.3f\n", chk.makespan, feasible ? 1 : 0, used);
    return chk.ok ? 0 : 2;
}
