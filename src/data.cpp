// Reads the instance format of crane_scheduling_best4.dat (whitespace separated numbers):
//
//   N C L SafetyDistance Speed ServiceTime
//   Pickup[N] Dropoff[N] ReadyTime[N] DueDate[N]
//   InitPos[C] MinPos[C] MaxPos[C]
//   [Allowed[N][C]]          optional 0/1 per activity and crane; absent means every crane
//   Precedences[N][N]        Precedences[suc][pre] = 1: pre must be done before suc starts
//
// The Allowed block is recognised by the number of values. The allowed cranes of an activity
// must be contiguous (cranes can't pass each other, so any sensible zoning is an interval).
#include <cmath>
#include <fstream>
#include <sstream>

#include "data.hpp"

bool loadCraneData(const std::string& file, CraneData& in, std::string& error) {
    std::ifstream f(file);
    if (!f) { error = "cannot open " + file; return false; }
    std::vector<double> v;
    std::string tok;
    while (f >> tok) {
        try { v.push_back(std::stod(tok)); } catch (...) { error = "not a number: " + tok; return false; }
    }
    if (v.size() < 6) { error = "header incomplete"; return false; }
    const int N = static_cast<int>(v[0]), C = static_cast<int>(v[1]);
    if (N < 1 || C < 1) { error = "need N >= 1 and C >= 1"; return false; }
    const size_t base = 6 + 4 * static_cast<size_t>(N) + 3 * static_cast<size_t>(C) + static_cast<size_t>(N) * N;
    const bool withAllowed = v.size() == base + static_cast<size_t>(N) * C;
    if (!withAllowed && v.size() != base) {
        std::ostringstream m;
        m << "expected " << base << " values (or " << base + static_cast<size_t>(N) * C << " with Allowed), found " << v.size();
        error = m.str();
        return false;
    }
    in = CraneData{};
    in.n = N; in.cranes = C;
    in.length = v[2]; in.safety = v[3]; in.speed = v[4]; in.service = v[5];
    size_t k = 6;
    auto take = [&](std::vector<double>& out, int count) { out.assign(v.begin() + static_cast<long>(k), v.begin() + static_cast<long>(k + count)); k += static_cast<size_t>(count); };
    take(in.pickup, N); take(in.dropoff, N); take(in.ready, N); take(in.due, N);
    take(in.initPos, C); take(in.minPos, C); take(in.maxPos, C);
    in.craneLo.assign(static_cast<size_t>(N), 0);
    in.craneHi.assign(static_cast<size_t>(N), C - 1);
    if (withAllowed) {
        for (int a = 0; a < N; ++a) {
            int lo = -1, hi = -1, count = 0;
            for (int c = 0; c < C; ++c) {
                if (v[k + static_cast<size_t>(c)] != 0) { if (lo < 0) lo = c; hi = c; ++count; }
            }
            if (count == 0) { error = "activity " + std::to_string(a) + " has no allowed crane"; return false; }
            if (count != hi - lo + 1) { error = "the allowed cranes of activity " + std::to_string(a) + " are not contiguous"; return false; }
            in.craneLo[static_cast<size_t>(a)] = lo;
            in.craneHi[static_cast<size_t>(a)] = hi;
            k += static_cast<size_t>(C);
        }
    }
    in.pred.assign(static_cast<size_t>(N), {});
    for (int suc = 0; suc < N; ++suc)
        for (int pre = 0; pre < N; ++pre, ++k)
            if (v[k] != 0 && suc != pre) in.pred[static_cast<size_t>(suc)].push_back(pre);
    for (int c = 0; c + 1 < C; ++c)
        if (in.initPos[static_cast<size_t>(c + 1)] - in.initPos[static_cast<size_t>(c)] < in.safety) {
            error = "initial positions of cranes " + std::to_string(c) + " and " + std::to_string(c + 1) + " are closer than the safety distance";
            return false;
        }
    return true;
}
