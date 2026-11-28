// Driver of the extended model: reads an instance and its options, solves it with Solventia
// (src/model_ext.cpp) and writes the plan in the format of docs/extended-model.md.
//
//   crane_run_ext <instance.dat> <seconds> [--options file.json|-] [--threads n] [--seed s] [--work units] [--out plan.txt]
//
// Without --options it reads <stem>.options.json next to the instance if there is one. Prints
// `RESULT <makespan> <feasible 0|1> <seconds used>`. The plan is checked by bench/check_ext.py
// (independently of the decoder); exit code 0 when solved, 1 on bad input.
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>

#include "data.hpp"
#include "model_ext.hpp"
#include "options.hpp"

int main(int argc, char** argv) {
    if (argc < 3) {
        std::fprintf(stderr, "usage: crane_run_ext <instance.dat> <seconds> [--options file.json|-] [--threads n] [--seed s] [--work units] [--out plan.txt]\n");
        return 1;
    }
    int threads = 0;
    long long seed = -1, work = 0;
    std::string out, optPath;
    bool optGiven = false;
    for (int i = 3; i + 1 < argc; i += 2) {
        if (!std::strcmp(argv[i], "--threads")) threads = std::atoi(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--seed")) seed = std::atoll(argv[i + 1]);
        else if (!std::strcmp(argv[i], "--out")) out = argv[i + 1];
        else if (!std::strcmp(argv[i], "--work")) work = std::atoll(argv[i + 1]);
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

    const auto t0 = std::chrono::steady_clock::now();
    ExtPlan plan;
    try {
        plan = solveCranesExt(in, o, std::atof(argv[2]), threads, seed, work);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "solve failed: %s\n", e.what());
        return 1;
    }
    const double used = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

    if (!out.empty()) {
        std::ofstream f(out);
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
    std::printf("RESULT %.6f %d %.3f\n", plan.makespan, plan.feasible ? 1 : 0, used);
    return 0;
}
