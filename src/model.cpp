// Crane scheduling as a Solventia model.
//
// Decisions
//   sequence  order(activities, preds): the order in which activities start; predecessors first
//   crane     ints(N, lo_a, hi_a): the crane that does each activity
//
// Decoder: one scan along the sequence. Its state is, per crane c,
//   pos_c       where the crane is
//   free_c      when it has finished its last move
//   lo_c, hi_c  the stretch of rail it swept in its last move
//   last_c      the last activity it did (N: none yet)
// plus the start S, the pick and the end time of the step. A step for activity a on crane k:
//   1. k goes to Pickup[a], then to Dropoff[a]. Every other crane c is pushed just far enough
//      to keep |c - k| * safety to k (as in the Hexaly model); a pushed crane only ever moves
//      away from k, so it ends at min(pos_c, min(P, D) - (k - c) s) on the left of k and at
//      max(pos_c, max(P, D) + (c - k) s) on its right. The cranes that move form one block
//      of neighbours around k.
//   2. S = max(S of the previous step,
//              ReadyTime[a] - deadhead of k,
//              free_c of every crane c that moves in this step,
//              free_d of every crane d that stays but is next to a moving crane whose sweep
//                     comes within safety of d's last swept stretch,
//              free_d of every crane d whose last activity is a predecessor of a).
//      Every moving crane starts at S with the same speed; a pushed crane never travels
//      further than the crane pushing it, so it is out of the way in time.
//   3. pick = S + deadhead, end = pick + service + flow; free_k = end, a pushed crane is free
//      when it has arrived.
// Why this is all the history needed: S never decreases along the sequence, so every earlier
// move of a crane ended before its last move started, i.e. before S. Only a crane's last
// move can still be under way. Cranes keep their order at all times, so only a crane next to
// the moving block can be met; one further away is shielded by its neighbour. Every decoded
// plan keeps the safety distance at all times; the driver checks this independently, in
// continuous time.
//
// Ranges: the push targets depend only on (k, P, D), so whether every crane stays inside
// [MinPos_c, MaxPos_c] is known per activity and crane beforehand; the crane domain of each
// activity holds exactly the cranes for which it does (an interval), and nothing is penalised.
// Constraint: every activity ends by its due date.
// Objectives: the makespan (when the last crane stops), then the sum of activity ends (a
// tie-breaker that gives the search a slope on makespan plateaus).
//
// The scan has 5 C + 3 state parts (Solventia: at most 32) and its lambda must fit the
// engine's tape of 256 registers; both limit C (kMaxCranes).
#include <algorithm>
#include <array>
#include <numeric>
#include <stdexcept>
#include <string>
#include <utility>

#include <solventia.hpp>
#include "data.hpp"

using namespace solventia;

namespace {
constexpr int kMaxCranes = 5;

constexpr Vector<double> hPick, hDrop, hReady;
constexpr Vector<double> hCS;                  // c * safety, per crane
constexpr Vector<int> hCrane;                  // follows the crane decision
constexpr Table<double> hPrec;                 // hPrec(suc, pre) = 1; column N: "no activity"
constexpr Value<double> hSafety, hSpeed, hService;

template <int C> constexpr int kParts = 5 * C + 3;
constexpr int P_POS(int c) { return 5 * c + 0; }
constexpr int P_FREE(int c) { return 5 * c + 1; }
constexpr int P_LO(int c) { return 5 * c + 2; }
constexpr int P_HI(int c) { return 5 * c + 3; }
constexpr int P_LAST(int c) { return 5 * c + 4; }
template <int C> constexpr int P_S = 5 * C;
template <int C> constexpr int P_PICK = 5 * C + 1;
template <int C> constexpr int P_END = 5 * C + 2;

template <int C>
ops::LamState<kParts<C>> step(const std::array<Int, kParts<C> + 1>& x) {
    const Int item = x[kParts<C>];
    const Int k = hCrane[item];
    const Int P = hPick[item], D = hDrop[item];
    const Int s = hSafety, v = hSpeed;
    const Int mn = min(P, D), mx = max(P, D);
    const Int ks = k * s;
    const Int A = mn - ks, B = mx - ks;      // left of k: A + c s; right of k: B + c s

    std::vector<Int> q(C, Int(0)), nlo(C, Int(0)), nhi(C, Int(0)), mv(C, Int(0)), mine(C, Int(0));
    Int pk = 0;
    for (int c = 0; c < C; ++c) {
        const Int cc = c;
        const Int p = x[P_POS(c)];
        const Int cs = hCS[cc];
        mine[c] = k == cc;
        q[c] = iif(mine[c], D, iif(k > cc, min(p, A + cs), max(p, B + cs)));
        nlo[c] = min(p, iif(mine[c], mn, q[c]));
        nhi[c] = max(p, iif(mine[c], mx, q[c]));
        mv[c] = mine[c] || (q[c] != p);
        pk = pk + mine[c] * p;
    }
    const Int dead = abs(P - pk) / v;
    Int S = max(x[P_S<C>], hReady[item] - dead);
    for (int d = 0; d < C; ++d) {
        Int wait = mv[d] || hPrec(item, x[P_LAST(d)]);
        if (d + 1 < C) wait = wait || (mv[d + 1] && (nlo[d + 1] < x[P_HI(d)] + s));
        if (d > 0) wait = wait || (mv[d - 1] && (nhi[d - 1] > x[P_LO(d)] - s));
        S = max(S, wait * x[P_FREE(d)]);
    }
    const Int pick = S + dead;
    const Int end = pick + hService + (mx - mn) / v;

    ops::LamState<kParts<C>> out;
    for (int c = 0; c < C; ++c) {
        out.part[P_POS(c)] = q[c].n;
        out.part[P_FREE(c)] = iif(mine[c], end, max(x[P_FREE(c)], S + (nhi[c] - nlo[c]) / v)).n;
        out.part[P_LO(c)] = iif(mv[c], nlo[c], x[P_LO(c)]).n;
        out.part[P_HI(c)] = iif(mv[c], nhi[c], x[P_HI(c)]).n;
        out.part[P_LAST(c)] = iif(mine[c], item, x[P_LAST(c)]).n;
    }
    out.part[P_S<C>] = S.n;
    out.part[P_PICK<C>] = pick.n;
    out.part[P_END<C>] = end.n;
    return out;
}

// The cranes that can do activity a with every crane inside its range: k's range holds P and
// D, every crane left of k fits at min(P, D) - (k - c) s and every one right of k at
// max(P, D) + (c - k) s. (An interval: each condition holds for all k up to, or from, some k.)
void craneDomain(const CraneData& in, int a, int& lo, int& hi) {
    const double mn = std::min(in.pickup[static_cast<size_t>(a)], in.dropoff[static_cast<size_t>(a)]);
    const double mx = std::max(in.pickup[static_cast<size_t>(a)], in.dropoff[static_cast<size_t>(a)]);
    int first = -1, last = -1;
    for (int k = in.craneLo[static_cast<size_t>(a)]; k <= in.craneHi[static_cast<size_t>(a)]; ++k) {
        bool ok = in.minPos[static_cast<size_t>(k)] <= mn && mx <= in.maxPos[static_cast<size_t>(k)];
        for (int c = 0; ok && c < in.cranes; ++c) {
            if (c < k) ok = mn - (k - c) * in.safety >= in.minPos[static_cast<size_t>(c)];
            if (c > k) ok = mx + (c - k) * in.safety <= in.maxPos[static_cast<size_t>(c)];
        }
        if (ok) { if (first < 0) first = k; last = k; }
        else if (first >= 0) break;
    }
    if (first < 0) throw std::invalid_argument("activity " + std::to_string(a) + ": no allowed crane can do it with every crane inside its range");
    lo = first;
    hi = last;
}

template <int C>
CranePlan solveC(const CraneData& in, double seconds, int threads, long long seed, long long work) {
    const int N = in.n;
    Model m;
    std::vector<int> items(static_cast<size_t>(N));
    std::iota(items.begin(), items.end(), 0);

    std::vector<int> lo(static_cast<size_t>(N)), hi(static_cast<size_t>(N));
    for (int a = 0; a < N; ++a) craneDomain(in, a, lo[static_cast<size_t>(a)], hi[static_cast<size_t>(a)]);

    // start: by ready time, then from left to right
    std::vector<double> key(static_cast<size_t>(N));
    for (int a = 0; a < N; ++a) key[static_cast<size_t>(a)] = in.ready[static_cast<size_t>(a)] * 1e4 + in.pickup[static_cast<size_t>(a)];
    auto sequence = order(m, items, in.pred, key);
    auto crane = m.ints(N, lo, hi);

    Dense<double> prec(N, N + 1);
    for (int a = 0; a < N; ++a)
        for (int p : in.pred[static_cast<size_t>(a)]) prec(a, p) = 1;
    std::vector<double> cs(static_cast<size_t>(C));
    for (int c = 0; c < C; ++c) cs[static_cast<size_t>(c)] = c * in.safety;
    m.bind(hPick = in.pickup, hDrop = in.dropoff, hReady = in.ready, hCS = cs,
           hPrec = prec, hSafety = in.safety, hSpeed = in.speed, hService = in.service,
           hCrane = crane);

    ops::InitState<kParts<C>> init;
    for (int c = 0; c < C; ++c) {
        const double p0 = in.initPos[static_cast<size_t>(c)];
        init.part[P_POS(c)] = p0;
        init.part[P_FREE(c)] = 0.0;
        init.part[P_LO(c)] = p0;
        init.part[P_HI(c)] = p0;
        init.part[P_LAST(c)] = static_cast<double>(N);
    }
    init.part[P_S<C>] = 0.0;
    init.part[P_PICK<C>] = 0.0;
    init.part[P_END<C>] = 0.0;

    auto parts = sequence.scan(init, [](auto... a) {
        return step<C>(std::array<Int, sizeof...(a)>{a...});
    });

    m.constraint(parts[P_END<C>] <= sequence.map(in.due));
    Exprs ends;
    for (int c = 0; c < C; ++c) ends.push_back(parts[P_FREE(c)].last());
    Expr makespan = max(ends);
    m.minimize(makespan);
    m.minimize(parts[P_END<C>].sum());

    // start each activity on the crane whose share of the runway holds its middle
    const double left = in.minPos.front(), right = in.maxPos.back();
    std::vector<int> zone(static_cast<size_t>(N));
    for (int a = 0; a < N; ++a) {
        const double mid = 0.5 * (in.pickup[static_cast<size_t>(a)] + in.dropoff[static_cast<size_t>(a)]);
        const int z = static_cast<int>((mid - left) / std::max(1e-9, right - left) * C);
        zone[static_cast<size_t>(a)] = std::clamp(z, lo[static_cast<size_t>(a)], hi[static_cast<size_t>(a)]);
    }

    Hints hints;
    if (threads > 0) hints.threads(threads);
    if (seed >= 0) hints.seed(static_cast<std::uint64_t>(seed));
    if (work > 0) hints.work(work);
    hints.start(crane, zone);
    auto sol = m.solve(Duration(seconds), hints);

    CranePlan plan;
    const std::vector<int> seq = sol[sequence];
    const std::vector<int> asg = sol[crane];
    const Values S = sol[parts[P_S<C>]], pick = sol[parts[P_PICK<C>]], end = sol[parts[P_END<C>]];
    std::array<Values, C> pos;
    for (int c = 0; c < C; ++c) pos[static_cast<size_t>(c)] = sol[parts[P_POS(c)]];
    for (int i = 0; i < N; ++i) {
        CraneStep st;
        st.activity = seq[static_cast<size_t>(i)];
        st.crane = asg[static_cast<size_t>(st.activity)];
        st.start = S[static_cast<size_t>(i)];
        st.pick = pick[static_cast<size_t>(i)];
        st.end = end[static_cast<size_t>(i)];
        for (int c = 0; c < C; ++c) st.pos.push_back(pos[static_cast<size_t>(c)][static_cast<size_t>(i)]);
        plan.steps.push_back(std::move(st));
    }
    plan.makespan = sol[makespan];
    plan.feasible = sol.feasible();
    return plan;
}

template <int C>
CranePlan dispatch(const CraneData& in, double seconds, int threads, long long seed, long long work) {
    if constexpr (C > kMaxCranes) {
        throw std::invalid_argument("at most " + std::to_string(kMaxCranes) + " cranes (the decoder's scan must fit Solventia's limits)");
    } else {
        if (in.cranes == C) return solveC<C>(in, seconds, threads, seed, work);
        return dispatch<C + 1>(in, seconds, threads, seed, work);
    }
}
} // namespace

CranePlan solveCranes(const CraneData& in, double seconds, int threads, long long seed, long long work) {
    if (in.cranes < 1) throw std::invalid_argument("need at least one crane");
    return dispatch<1>(in, seconds, threads, seed, work);
}
