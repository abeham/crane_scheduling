// The extended crane model (docs/extended-model.md): solveCranesExt in model_ext.cpp.
#pragma once
#include <tuple>
#include <utility>
#include <vector>

#include "data.hpp"
#include "options.hpp"

struct ExtStep {
    int item = -1;          // activity a, or N + pause index, or N + pauses + zone index
    int kind = 0;           // 0 activity, 1 pause, 2 zone
    int crane = -1;         // -1 for a zone
    double start = 0;       // the step's start (a pause: the start of the trip to it)
    double pick = 0;        // an activity's pick; a pause's start
    double end = 0;         // an activity's drop; a pause's end; a zone: when it is cleared
};

struct ExtChange {
    int crane;
    double start, end, pos;
    int from, to;           // tool types, -1: none (a return has to = -1, a take from = -1)
};

struct ExtPlan {
    std::vector<int> seq, crane;
    std::vector<ExtStep> steps;
    std::vector<std::vector<std::pair<double, double>>> traj;   // per crane: breakpoints (t, x)
    std::vector<ExtChange> changes;
    double makespan = 0;
    bool feasible = false;
};

// warm: a start (seq and crane over all items, as ExtPlan has them), e.g. the previous slice's plan
ExtPlan solveCranesExt(const CraneData& in, const ExtOptions& o, double seconds, int threads, long long seed, long long work,
                       const WarmStart* warm = nullptr);
