#pragma once
#include <string>
#include <vector>

#include "data.hpp"

struct CheckResult {
    bool ok = true;
    double makespan = 0;   // when the last crane stops, from the trajectories
    double minGap = 0;     // smallest distance of two neighbouring cranes over the whole plan
    std::vector<std::string> errors;
};

CheckResult checkPlan(const CraneData& in, const CranePlan& plan);   // check.cpp
