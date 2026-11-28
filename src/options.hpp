// The options of the extended model (docs/extended-model.md): read from the JSON sidecar of an
// instance (<stem>.options.json), filled with defaults and checked against the instance. The
// same rules as bench/options_ext.py.
#pragma once
#include <limits>
#include <string>
#include <vector>

#include "data.hpp"

struct Pause {
    int crane = 0;
    double pos = 0, duration = 0, earliest = 0, latestEnd = std::numeric_limits<double>::infinity();
};

struct Zone {
    double lo = 0, hi = 0, from = 0, to = 0;
};

struct Station {
    double pos = 0;
    int copies = 1;
};

struct ExtOptions {
    double speedEmpty = 0;                  // default: the .dat speed
    std::vector<double> speedLoaded;        // per activity; default: speed.loaded, or empty
    bool pushLoaded = false;
    double maxExcessLoaded = -1;            // < 0: no bound
    double pickupShare = 1;                 // share of the service at the pickup, the rest at the dropoff
    // tools
    bool tools = false;
    bool stations = false;                  // mode: stations, else per_crane
    int types = 0;
    std::vector<int> required;              // per activity, -1: any
    std::vector<int> initial;               // per crane, -1: none
    double changeTime = 0;
    std::vector<std::vector<double>> perCrane;   // [crane][type]
    std::vector<Station> station;           // [type]
    std::vector<Pause> pauses;
    std::vector<Zone> zones;
};

// Reads `path` ("" or "-": no options) for instance `in`; false and `error` on bad input.
bool loadExtOptions(const std::string& path, const CraneData& in, ExtOptions& o, std::string& error);
// The sidecar of an instance file: <stem>.options.json next to it, or "" if there is none.
std::string findExtOptions(const std::string& datPath);
