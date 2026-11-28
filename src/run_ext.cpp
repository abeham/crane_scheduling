// Driver of the extended model: reads an instance and its options, solves it with Solventia
// (src/model_ext.cpp) and writes the plan in the format of docs/extended-model.md.
//
//   crane_run_ext <instance.dat> <seconds> [--options file.json|-] [--threads n] [--seed s] [--work units] [--out plan.txt]
//                 [--slice s] [--stop-file f]
//
// Without --options it reads <stem>.options.json next to the instance if there is one. Prints
// `RESULT <makespan> <feasible 0|1> <seconds used>`. The plan is checked by bench/check_ext.py
// (independently of the decoder); exit code 0 when solved, 1 on bad input.
//
// --slice and --stop-file as in crane_run (src/run.cpp): solve in slices, each from the previous
// slice's plan, write the plan after each, stop once the stop file exists; `SLICE` and `PLAN`
// lines on stderr.
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>

#include "data.hpp"
#include "model_ext.hpp"
#include "options.hpp"

int main(int argc, char** argv) {
    if (argc < 3) {
        std::fprintf(stderr, "usage: crane_run_ext <instance.dat> <seconds> [--options file.json|-] [--threads n] [--seed s] [--work units] [--out plan.txt] [--slice s] [--stop-file f]\n");
        return 1;
    }
    int threads = 0;
    long long seed = -1, work = 0;
    double slice = 0;
    std::string out, optPath, stopFile;
    bool optGiven = false;
    for (int i = 3; i + 1 < argc; i += 2) {
        if (!std::strcmp(argv[i], "--threads")) threads = std::atoi(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--seed")) seed = std::atoll(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--out")) out = argv[i + 1];
        else if (!std::strcmp(argv[i], "--work")) work = std::atoll(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--slice")) slice = std::atof(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--stop-file")) stopFile = argv[i + 1];
        else if (!std::strcmp(argv[i], "--options")) { optPath = argv[i + 1]; optGiven = true; }
        else { std::fprintf(stderr, "unknown option %s\n", argv[i]); return 1; }
    }
    CraneData in;
    std::string err;
    if (!loadCraneData(argv[1], in, err)) { std::fprintf(stderr, "%s: %s\n", argv[1], err.c_str()); return 1; }
    if (!optGiven) optPath = findExtOptions(argv[1]);
    ExtOptions o;
    if (!loadExtOptions(optPath, in, o, err)) { std::fprintf(stderr, "%s\n", err.c_str()); return 1; }
    std::printf("instance: %d activities, %d cranes; options %s: %zu pauses, %zu zones, tools %s, push_loaded %d\n",
                in.n, in.cranes, optPath.empty() ? "none" : optPath.c_str(), o.pauses.size(), o.zones.size(),
                !o.tools ? "off" : o.stations ? "stations" : "per_crane", o.pushLoaded ? 1 : 0);

    auto write = [&](const ExtPlan& plan) {
        if (out.empty()) return;
        const std::string tmp = out + ".tmp";
        {
            std::ofstream f(tmp);
            f.precision(17);
            f << "# crane_run_ext plan; check: python bench/check_ext.py <instance> <options> <plan>\n";
            f << "makespan " << plan.makespan << "\n";
            for (size_t c = 0; c < plan.traj.size(); ++c) {
                f << "traj " << c;
                for (const auto& [t, x] : plan.traj[c]) f << ' ' << t << ' ' << x;
                f << '\n';
            }
            for (const ExtStep& s : plan.steps) {
                if (s.kind == 0) f << "act " << s.item << ' ' << s.crane << ' ' << s.pick << ' ' << s.end << '\n';
                else if (s.kind == 1) f << "pause " << s.item - in.n << ' ' << s.crane << ' ' << s.start << ' ' << s.pick << ' ' << s.end << '\n';
            }
            for (const ExtChange& c : plan.changes)
                f << "change " << c.crane << ' ' << c.start << ' ' << c.end << ' ' << c.pos << ' ' << c.from << ' ' << c.to << '\n';
            f << "# seq";
            for (int it : plan.seq) f << ' ' << it;
            f << "\n# crane";
            for (int k : plan.crane) f << ' ' << k;
            f << '\n';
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
    ExtPlan plan;
    try {
        if (slice <= 0 || work > 0) {
            plan = solveCranesExt(in, o, total, threads, seed, work);
        } else {
            WarmStart warm;
            bool have = false;
            for (long long k = 0;; ++k) {
                const double left = total - since();
                if (left <= 0.05) break;
                std::fprintf(stderr, "SLICE %.3f\n", since());
                std::fflush(stderr);
                ExtPlan p = solveCranesExt(in, o, std::min(slice, left), threads, seed < 0 ? -1 : seed + k, 0, have ? &warm : nullptr);
                if (!have || (p.feasible && (!plan.feasible || p.makespan <= plan.makespan))) plan = std::move(p);
                have = true;
                warm.seq = plan.seq;
                warm.crane = plan.crane;
                write(plan);
                std::fprintf(stderr, "PLAN %.3f %.6f %d\n", since(), plan.makespan, plan.feasible ? 1 : 0);
                std::fflush(stderr);
                if (!stopFile.empty() && std::filesystem::exists(stopFile)) break;
            }
        }
    } catch (const std::exception& e) {
        std::fprintf(stderr, "solve failed: %s\n", e.what());
        return 1;
    }
    const double used = since();
    write(plan);
    std::printf("RESULT %.6f %d %.3f\n", plan.makespan, plan.feasible ? 1 : 0, used);
    return 0;
}
