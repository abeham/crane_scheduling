// An independent check of a crane plan. It doesn't use the decoder's rules (pushing,
// swept stretches, waiting): it turns the plan into a trajectory per crane and checks the
// physics and the problem's rules on it.
//
//   - every activity once, on an allowed crane; positions consistent from step to step
//   - the assigned crane goes from where it is to the pickup (at speed), serves there, then
//     takes the load to the dropoff (at speed); a crane that changes position in a step
//     without an activity moves there at speed from its move start (the step's start or later)
//   - a crane's moves don't overlap in time
//   - pick >= ReadyTime, pick >= end of every predecessor, end <= DueDate
//   - at every instant every crane is inside its range and neighbours are >= safety apart.
//     Trajectories are piecewise linear, so the distance of two cranes is linear between
//     the breakpoints of both: checking at every breakpoint of every crane is exact.
//   - the makespan is when the last crane stops
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <string>

#include "check.hpp"

namespace {
struct Pt { double t, x; };

double at(const std::vector<Pt>& tr, double t) {
    if (t <= tr.front().t) return tr.front().x;
    if (t >= tr.back().t) return tr.back().x;
    auto it = std::upper_bound(tr.begin(), tr.end(), t, [](double v, const Pt& p) { return v < p.t; });
    const Pt& b = *it;
    const Pt& a = *(it - 1);
    if (b.t - a.t <= 0) return b.x;
    return a.x + (b.x - a.x) * (t - a.t) / (b.t - a.t);
}
} // namespace

CheckResult checkPlan(const CraneData& in, const CranePlan& plan) {
    CheckResult r;
    const double eps = 1e-6;
    auto fail = [&](const std::string& m) {
        if (r.errors.size() < 20) r.errors.push_back(m);
        r.ok = false;
    };
    const int N = in.n, C = in.cranes;
    if (static_cast<int>(plan.steps.size()) != N) { fail("plan has " + std::to_string(plan.steps.size()) + " steps, expected " + std::to_string(N)); return r; }

    std::vector<int> seen(static_cast<size_t>(N), 0);
    std::vector<double> pickOf(static_cast<size_t>(N)), endOf(static_cast<size_t>(N));
    std::vector<std::vector<Pt>> tr(static_cast<size_t>(C));
    for (int c = 0; c < C; ++c) tr[static_cast<size_t>(c)].push_back({0.0, in.initPos[static_cast<size_t>(c)]});
    std::vector<double> pos(in.initPos);

    auto moveTo = [&](int c, double t0, double x) {   // a move at speed from t0; returns the arrival
        auto& T = tr[static_cast<size_t>(c)];
        const Pt last = T.back();
        if (t0 < last.t - eps) fail("crane " + std::to_string(c) + " starts a move at " + std::to_string(t0) + " before its previous move ends at " + std::to_string(last.t));
        const double t = std::max(t0, last.t);
        if (t > last.t) T.push_back({t, last.x});
        const double arrive = t + std::fabs(x - last.x) / in.speed;
        if (x != last.x) T.push_back({arrive, x});
        return arrive;
    };

    for (int i = 0; i < N; ++i) {
        const CraneStep& st = plan.steps[static_cast<size_t>(i)];
        const int a = st.activity, k = st.crane;
        if (a < 0 || a >= N || seen[static_cast<size_t>(a)]++) { fail("step " + std::to_string(i) + ": activity " + std::to_string(a) + " invalid or repeated"); continue; }
        if (k < in.craneLo[static_cast<size_t>(a)] || k > in.craneHi[static_cast<size_t>(a)]) fail("activity " + std::to_string(a) + " on crane " + std::to_string(k) + ", not allowed");
        if (static_cast<int>(st.pos.size()) != C) { fail("step " + std::to_string(i) + ": positions missing"); continue; }
        const double P = in.pickup[static_cast<size_t>(a)], D = in.dropoff[static_cast<size_t>(a)];
        if (std::fabs(st.pos[static_cast<size_t>(k)] - D) > eps) fail("activity " + std::to_string(a) + ": crane " + std::to_string(k) + " ends at " + std::to_string(st.pos[static_cast<size_t>(k)]) + ", not at the dropoff " + std::to_string(D));

        // the assigned crane: to the pickup, serve, to the dropoff
        auto& T = tr[static_cast<size_t>(k)];
        const double t0 = std::max(st.start, T.back().t);
        if (st.start < T.back().t - eps) fail("activity " + std::to_string(a) + ": crane " + std::to_string(k) + " is busy until " + std::to_string(T.back().t) + ", step starts " + std::to_string(st.start));
        const double arrive = moveTo(k, t0, P);
        if (st.pick < arrive - eps) fail("activity " + std::to_string(a) + ": pick at " + std::to_string(st.pick) + " before the crane can be there (" + std::to_string(arrive) + ")");
        const double pick = std::max(st.pick, arrive);
        if (pick > T.back().t) T.push_back({pick, P});
        // the pickup service, the loaded move, the dropoff service (pickShare: the share at P)
        const double up = pick + in.pickShare * in.service;
        T.push_back({up, P});
        const double end = pick + in.service + std::fabs(D - P) / in.speed;
        const double down = up + std::fabs(D - P) / in.speed;
        if (D != P) T.push_back({in.pickShare < 1 ? down : end, D});
        if (in.pickShare < 1 && end > T.back().t) T.push_back({end, D});
        if (std::fabs(end - st.end) > 1e-4) fail("activity " + std::to_string(a) + ": end " + std::to_string(st.end) + " but the move ends at " + std::to_string(end));
        pickOf[static_cast<size_t>(a)] = pick;
        endOf[static_cast<size_t>(a)] = end;
        pos[static_cast<size_t>(k)] = D;

        // cranes that evade in this step
        for (int c = 0; c < C; ++c) {
            if (c == k) continue;
            const double x = st.pos[static_cast<size_t>(c)];
            if (x == pos[static_cast<size_t>(c)]) continue;
            const double tm = st.move.empty() ? st.start : st.move[static_cast<size_t>(c)];
            if (tm < st.start - eps) fail("step " + std::to_string(i) + ": crane " + std::to_string(c) + " starts its move before the step");
            moveTo(c, tm, x);
            pos[static_cast<size_t>(c)] = x;
        }
        if (pick < in.ready[static_cast<size_t>(a)] - eps) fail("activity " + std::to_string(a) + " picked at " + std::to_string(pick) + " before its ready time " + std::to_string(in.ready[static_cast<size_t>(a)]));
        if (end > in.due[static_cast<size_t>(a)] + eps) fail("activity " + std::to_string(a) + " ends at " + std::to_string(end) + " after its due date " + std::to_string(in.due[static_cast<size_t>(a)]));
    }
    for (int a = 0; a < N; ++a) {
        if (!seen[static_cast<size_t>(a)]) continue;
        for (int p : in.pred[static_cast<size_t>(a)])
            if (!seen[static_cast<size_t>(p)] || pickOf[static_cast<size_t>(a)] < endOf[static_cast<size_t>(p)] - eps)
                fail("activity " + std::to_string(a) + " picked at " + std::to_string(pickOf[static_cast<size_t>(a)]) + " before predecessor " + std::to_string(p) + " ends at " + std::to_string(endOf[static_cast<size_t>(p)]));
    }

    // continuous time: ranges and the safety distance at every breakpoint
    std::vector<double> times;
    double makespan = 0;
    for (const auto& T : tr) { for (const Pt& p : T) times.push_back(p.t); makespan = std::max(makespan, T.back().t); }
    std::sort(times.begin(), times.end());
    times.erase(std::unique(times.begin(), times.end()), times.end());
    r.minGap = 1e300;
    for (double t : times) {
        for (int c = 0; c < C; ++c) {
            const double x = at(tr[static_cast<size_t>(c)], t);
            if (x < in.minPos[static_cast<size_t>(c)] - eps || x > in.maxPos[static_cast<size_t>(c)] + eps)
                fail("crane " + std::to_string(c) + " at " + std::to_string(x) + " at time " + std::to_string(t) + ", outside its range");
            if (c + 1 < C) {
                const double gap = at(tr[static_cast<size_t>(c + 1)], t) - x;
                r.minGap = std::min(r.minGap, gap);
                if (gap < in.safety - eps) fail("cranes " + std::to_string(c) + " and " + std::to_string(c + 1) + " only " + std::to_string(gap) + " apart at time " + std::to_string(t));
            }
        }
    }
    if (C < 2) r.minGap = 0;
    r.makespan = makespan;
    if (std::fabs(makespan - plan.makespan) > 1e-4) fail("makespan " + std::to_string(plan.makespan) + " reported, trajectories end at " + std::to_string(makespan));
    return r;
}
