// Driver: reads an instance, solves it with Solventia (src/model.cpp), checks the plan
// independently (src/check.cpp) and writes it.
//
//   crane_run <instance.dat> <seconds> [--threads n] [--seed s] [--work units] [--decoder auto|strict|entry|follow|track] [--out plan.txt]
//
// Prints `RESULT <makespan> <feasible 0|1> <seconds used>`. Exit code 0 when the plan passes
// the check, 2 when it doesn't, 1 on bad input.
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>

#include "check.hpp"
#include "data.hpp"

int main(int argc, char** argv) {
    if (argc < 3) {
        std::fprintf(stderr, "usage: crane_run <instance.dat> <seconds> [--threads n] [--seed s] [--work units] [--decoder auto|strict|entry|follow|track] [--out plan.txt]\n");
        return 1;
    }
    int threads = 0;
    long long seed = -1, work = 0;
    std::string out;
    Decoder decoder = Decoder::Auto;
    for (int i = 3; i + 1 < argc; i += 2) {
        if (!std::strcmp(argv[i], "--threads")) threads = std::atoi(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--seed")) seed = std::atoll(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--out")) out = argv[i + 1];
        else if (!std::strcmp(argv[i], "--work")) work = std::atoll(argv[i + 1]);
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
    int precs = 0;
    for (const auto& p : in.pred) precs += static_cast<int>(p.size());
    std::printf("instance: %d activities, %d cranes, %d precedences, safety %g, speed %g, service %g\n",
                in.n, in.cranes, precs, in.safety, in.speed, in.service);

    const auto t0 = std::chrono::steady_clock::now();
    CranePlan plan;
    try {
        plan = solveCranes(in, std::atof(argv[2]), threads, seed, work, decoder);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "solve failed: %s\n", e.what());
        return 1;
    }
    const double used = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    const CheckResult chk = checkPlan(in, plan);
    for (const auto& e : chk.errors) std::printf("check: %s\n", e.c_str());
    std::printf("plan: makespan %.2f (solver %.2f), solver feasible %d, check %s, smallest crane gap %.2f\n",
                chk.makespan, plan.makespan, plan.feasible ? 1 : 0, chk.ok ? "ok" : "FAILED", chk.minGap);

    if (!out.empty()) {
        std::ofstream f(out);
        f.precision(12);
        f << "# makespan " << chk.makespan << " feasible " << (plan.feasible && chk.ok ? 1 : 0) << "\n";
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
    const bool feasible = plan.feasible && chk.ok;
    std::printf("RESULT %.6f %d %.3f\n", chk.makespan, feasible ? 1 : 0, used);
    return chk.ok ? 0 : 2;
}
