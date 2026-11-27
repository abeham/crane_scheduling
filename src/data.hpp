// Crane scheduling on one runway: the data and the plan (problem side only, no Solventia types).
//
// Several gantry cranes share one rail and can't pass each other; between two cranes there is
// always at least `safety` length units. Each activity moves one load from its pickup to its
// dropoff position and is done by one crane. A crane that is in the way is pushed aside (it
// evades). Minimise the makespan.
#pragma once
#include <string>
#include <vector>

struct CraneData {
    int n = 0;                      // activities
    int cranes = 0;
    double length = 0;              // runway length (informational; the crane ranges bind)
    double safety = 0;              // minimum distance between two neighbouring cranes
    double speed = 0;               // length units per time unit, loaded or empty
    double service = 0;             // time to pick up and set down a load, spent at the pickup
    std::vector<double> pickup, dropoff, ready, due;      // per activity
    std::vector<double> initPos, minPos, maxPos;          // per crane, left to right
    std::vector<int> craneLo, craneHi;                    // per activity: allowed cranes [lo, hi]
    std::vector<std::vector<int>> pred;                   // pred[a]: activities that must be done before a starts
};

// One step of the plan: the activity at that position of the sequence and when it runs.
struct CraneStep {
    int activity = -1;
    int crane = -1;
    double start = 0;     // every crane that moves in this step starts moving here
    double pick = 0;      // the assigned crane is at the pickup (service starts)
    double end = 0;       // the load is at the dropoff
    std::vector<double> pos;   // every crane's position after the step (left to right)
    std::vector<double> move;  // when each crane that changes position starts moving (empty: start)
};

struct CranePlan {
    std::vector<CraneStep> steps;
    double makespan = 0;
    bool feasible = false;     // as the solver reports it
};

bool loadCraneData(const std::string& file, CraneData& in, std::string& error);  // data.cpp
// work > 0: a fixed work budget per thread (reproducible, independent of machine load); seconds is then a cap
// The decoder's rule for a standing neighbour still in its last move (README "The model"):
// Strict waits until that move has ended, Entry only until the mover would come within safety
// of the stretch it swept, Follow only until the neighbour's last straight leg starts. Auto:
// the most permissive one that fits Solventia's tape (maxFollowCranes(), maxEntryCranes()).
enum class Decoder { Auto, Strict, Entry, Follow };
CranePlan solveCranes(const CraneData& in, double seconds, int threads, long long seed, long long work = 0,
                      Decoder decoder = Decoder::Auto); // model.cpp
int maxEntryCranes();                                   // model.cpp
int maxFollowCranes();                                  // model.cpp
