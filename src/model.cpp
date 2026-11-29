// Crane scheduling as a Solventia model.
//
// Decisions
//   sequence  order(activities, preds): the order in which activities start; predecessors first
//   crane     ints(N, lo_a, hi_a): the crane that does each activity
//
// Decoder: one scan along the sequence. Its state is, per crane c,
//   pos_c       where the crane is
//   free_c      when it has finished its last move
//   lo_c, hi_c  the stretch of rail it swept in its last move (strict, entry, follow)
//   last_c      the last activity it did (N: none yet)
//   track only: its last kKnots breakpoints (time, position), the last one (free_c, pos_c),
//               and the end of its last activity, instead of lo_c and hi_c
// plus the start S, the pick and the end time of the step. A step for activity a on crane k:
//   1. k goes to Pickup[a], then to Dropoff[a]. Every other crane c is pushed just far enough
//      to keep |c - k| * safety to k; a pushed crane only ever moves
//      away from k, so it ends at min(pos_c, min(P, D) - (k - c) s) on the left of k and at
//      max(pos_c, max(P, D) + (c - k) s) on its right. The cranes that move form one block
//      of neighbours around k.
//   2. When the step starts, by one of four rules (Decoder in data.hpp):
//      strict  S = max(S of the previous step,
//                      ReadyTime[a] - deadhead of k,
//                      free_c of every crane c that moves in this step,
//                      free_d of every crane d that stays but is next to a moving crane whose
//                             sweep comes within safety of d's last swept stretch,
//                      free_d of every crane d whose last activity is a predecessor of a).
//              Every moving crane starts at S.
//      entry   k starts at S >= free_k; a pushed crane c starts its move at max(S, free_c),
//              as soon as it has finished its last one. For a moving crane m and its
//              neighbour d on the side away from k, m must not come within safety of d's
//              last stretch before free_d: max(S, free_m) + tau >= free_d, tau being the time
//              from m's start until m would come that close (m's path is known: a pushed
//              crane moves straight, k goes to the pickup, serves, goes to the dropoff). The
//              predecessors only bound the pick: pick >= free_d.
//              Once free, a pushed d moves away from m at full speed, so m, never faster,
//              doesn't catch up with it. A pushed crane that starts late keeps the stretch of
//              its previous move in [lo_c, hi_c] until its new free time.
//      follow  as entry, but for a neighbour d that doesn't move in this step the bound is
//              lead_d, when d's last move entered its final straight leg (its loaded move, or
//              its push), instead of free_d. Only before lead_d can d be anywhere in its
//              stretch; from then on it either moves away from m at full speed, so m can
//              follow, or towards its final position, which m's targets keep clear of. One
//              more state part per crane (lead_c).
//      track   as entry, but every crane's trajectory from S on is known exactly (its last
//              kKnots breakpoints), and a moving crane m starts no earlier than the last start
//              from which its path would come within safety of its neighbour's trajectory,
//              in closed form (see the code). It never takes a window before the neighbour
//              arrives. A predecessor bounds the pick by its own end. A crane is not pushed
//              before its oldest kept breakpoint it still needs (S >= knot 2), so 8 suffice.
//      All: S >= S of the previous step and pick >= ReadyTime[a].
//   3. pick = S + deadhead, end = pick + service + flow; free_k = end, a pushed crane is free
//      when it has arrived.
// Why this is all the history needed: S never decreases along the sequence and every crane
// finishes a move before it starts the next, so at S only a crane's last move can still be
// under way, and until free_c the crane stays inside [lo_c, hi_c]. Cranes keep their order
// at all times, so a moving crane can only meet its neighbour; a crane further away is
// shielded by that neighbour. Every decoded plan keeps the safety distance at all times; the
// driver checks this independently, in continuous time.
//
// Ranges: the push targets depend only on (k, P, D), so whether every crane stays inside
// [MinPos_c, MaxPos_c] is known per activity and crane beforehand; the crane domain of each
// activity holds exactly the cranes for which it does (an interval), and nothing is penalised.
// Constraint: every activity ends by its due date.
// Objectives: the makespan (when the last crane stops), then the sum of activity ends (a
// tie-breaker that gives the search a slope on makespan plateaus).
//
// The scan has 5 C + 3 state parts, 6 C + 3 with follow and 18 C + 3 with track. Solventia's
// lib-0.3.0 (main since 4386268) takes up to 1024 parts and a lambda of any size; lib-0.1.0 and
// lib-0.2.0 took 32 parts and 256 registers, which kept follow to 2 cranes and entry to 3.
#include <algorithm>
#include <array>
#include <cmath>
#include <numeric>
#include <stdexcept>
#include <string>
#include <utility>

#include <solventia.hpp>
#include "data.hpp"

using namespace solventia;

namespace {
constexpr int kMaxCranes = 5;   // the generator's limit; the engine (main since 4386268) takes more

constexpr Vector<double> hPick, hDrop, hReady;
constexpr Vector<double> hCS;                  // c * safety, per crane
constexpr Vector<int> hCrane;                  // follows the crane decision
constexpr Table<double> hPrec;                 // hPrec(suc, pre) = 1; column N: "no activity"
constexpr Value<double> hSafety, hSpeed, hService;
constexpr Value<double> hUp;                   // track with the split service (rule 4): the pickup's share of the service

// rules: 0 strict, 1 entry, 2 follow (one more part per crane: when its last straight leg
// starts), 3 track (per crane its last kKnots breakpoints and its last activity's end instead
// of the swept stretch)
constexpr int kKnots = 8;              // a crane's trajectory: its last 8 breakpoints (time, position)
// rule 4: track with the service split between pickup and dropoff (CraneData::pickShare < 1).
// k's path has one breakpoint more (its arrival at D, before the dropoff service), so it keeps
// one more: with 8 the knot bound set 1.1-1.3 % of the starts in random plans at share 0.5.
template <int R> constexpr int kK = R == 4 ? kKnots + 1 : kKnots;
template <int R> constexpr int W = R >= 3 ? 3 + 2 * (kK<R> - 1) + 1 : 5;   // parts per crane
template <int C, int R = 0> constexpr int kParts = W<R> * C + 3 + (R == 2 ? C : 0);
// per crane: pos and free are its last breakpoint (track: knot kKnots - 1)
template <int R> constexpr int P_POS(int c) { return W<R> * c + 0; }
template <int R> constexpr int P_FREE(int c) { return W<R> * c + 1; }
template <int R> constexpr int P_LAST(int c) { return W<R> * c + (R >= 3 ? 2 : 4); }
constexpr int P_LO(int c) { return 5 * c + 2; }            // strict, entry, follow
constexpr int P_HI(int c) { return 5 * c + 3; }
template <int R> constexpr int P_LEND(int c) { return W<R> * c + 3; }        // track: the end of its last activity
template <int R> constexpr int P_KT(int c, int j) { return W<R> * c + 4 + 2 * j; }   // track: knot j < kK - 1
template <int R> constexpr int P_KX(int c, int j) { return W<R> * c + 5 + 2 * j; }
template <int C, int R> constexpr int P_S = W<R> * C;
template <int C, int R> constexpr int P_PICK = W<R> * C + 1;
template <int C, int R> constexpr int P_END = W<R> * C + 2;
template <int C> constexpr int P_LEAD(int c) { return 5 * C + 3 + c; }
constexpr double kFar = 1e12;          // later or earlier than any time of a plan (finite: no inf * 0)

// Rule 4 (track, split service): pickShare of the service at the pickup, the rest at the
// dropoff. k's path is then (S, p), (pick, P), (pick + up, P), (pick + up + flow, D) and it
// stands at D until its end: one breakpoint more. Rule 3 is the lambda with the whole service at
// the pickup, unchanged.
template <int C, int R>
ops::LamState<kParts<C, R>> step(const std::array<Int, kParts<C, R> + 1>& x) {
    const Int item = x[kParts<C, R>];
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
        const Int p = x[P_POS<R>(c)];
        const Int cs = hCS[cc];
        mine[c] = k == cc;
        q[c] = iif(mine[c], D, iif(k > cc, min(p, A + cs), max(p, B + cs)));
        nlo[c] = min(p, iif(mine[c], mn, q[c]));
        nhi[c] = max(p, iif(mine[c], mx, q[c]));
        mv[c] = mine[c] || (q[c] != p);
        pk = pk + mine[c] * p;
    }
    const Int dead = abs(P - pk) / v;
    Int S = max(x[P_S<C, R>], hReady[item] - dead);
    if constexpr (R == 0) {
        for (int d = 0; d < C; ++d) {
            Int wait = mv[d] || hPrec(item, x[P_LAST<R>(d)]);
            if (d + 1 < C) wait = wait || (mv[d + 1] && (nlo[d + 1] < x[P_HI(d)] + s));
            if (d > 0) wait = wait || (mv[d - 1] && (nhi[d - 1] > x[P_LO(d)] - s));
            S = max(S, wait * x[P_FREE<R>(d)]);
        }
    } else if constexpr (R <= 2) {
        // Every crane c may still be in its last move until free_c, inside [lo_c, hi_c]. k
        // starts at S >= free_k; a pushed crane starts its move at max(S, free_c), as soon as
        // it is free. A crane m moving towards its neighbour d (further from k) must not come
        // within safety of d's stretch before free_d: max(S, free_m) + tau >= free_d, with tau
        // the time from m's start until it would. A pushed m moves straight from p; k goes to
        // P, serves, then goes to D. Once free, a pushed d moves away from m at full speed,
        // so m, at most as fast, can't catch up with it.
        // Follow: a d that doesn't move in this step is only somewhere in its stretch until its
        // last move enters its final straight leg (lead_d: a loaded move, or a push). From then
        // on it either moves away from m at full speed, or towards its final position, which
        // m's targets respect. So m's bound is lead_d instead of free_d.
        const Int late = dead + hService;            // k's loaded move starts at S + late
        for (int d = 0; d < C; ++d) {
            const Int fd = x[P_FREE<R>(d)];
            Int td = fd;
            if constexpr (R == 2) td = iif(mv[d], fd, x[P_LEAD<C>(d)]);
            S = max(S, mine[d] * fd);                                // k ends its last move first
            S = max(S, hPrec(item, x[P_LAST<R>(d)]) * (fd - dead));     // pick >= end of a predecessor
            if (d > 0) {        // left neighbour m, moving up towards d (k is m or left of it)
                const int m = d - 1;
                const Int thr = x[P_LO(d)] - s, p = x[P_POS<R>(m)];
                const Int tau = iif(p >= thr, Int(0), iif(mine[m] && P < thr, late + (thr - P) / v, (thr - p) / v));
                S = max(S, (mv[m] && (k <= Int(m)) && (nhi[m] > thr) && (x[P_FREE<R>(m)] + tau < td)) * (td - tau));
            }
            if (d + 1 < C) {    // right neighbour m, moving down towards d (k is m or right of it)
                const int m = d + 1;
                const Int thr = x[P_HI(d)] + s, p = x[P_POS<R>(m)];
                const Int tau = iif(p <= thr, Int(0), iif(mine[m] && P > thr, late + (P - thr) / v, (p - thr) / v));
                S = max(S, (mv[m] && (k >= Int(m)) && (nlo[m] < thr) && (x[P_FREE<R>(m)] + tau < td)) * (td - tau));
            }
        }
    } else {
        // Track. Every crane keeps its last kK<R> breakpoints; S never decreases and a crane
        // that moves keeps those from before S that it needs, so from S on its trajectory is
        // known exactly. For each neighbour pair the crane nearer k, m, moves towards the
        // other, d, or the pair doesn't move. In m's direction (sign g), m's new path f, as
        // offsets from its start, must stay safety behind d's trajectory h: g x_m <= g x_d - s.
        // So m must start later than every t - u with f(u) > h(t). The latest such start is at
        // a knot of f or of h (both are piecewise linear, at speed v or standing): at a knot u
        // of f, the last time h is below f(u); at a knot t of h, the first offset where f is
        // above h(t). (Knot 2 of f, the end of the service, and f's segments other than the
        // first and the loaded move are never the latest.) If d is pushed too, its push starts
        // at max(S, free_d) and from S >= free_d on it moves away at full speed, so the bound is
        // at most free_d. A pushed m starts at max(S, free_m): it bounds S only beyond free_m.
        // A crane is never pushed before the oldest breakpoint it keeps: S >= knot 2 (with 8 knots this
        // binds only for a third push queued behind a crane's own move before its loaded leg).
        const Int svc = hService, flow = (mx - mn) / v;
        for (int d = 0; d < C; ++d) {
            const Int fd = x[P_FREE<R>(d)];
            S = max(S, mine[d] * fd);                                       // k ends its last move first
            S = max(S, hPrec(item, x[P_LAST<R>(d)]) * (x[P_LEND<R>(d)] - dead)); // pick >= end of a predecessor
            S = max(S, (mv[d] - mine[d]) * x[P_KT<R>(d, 2)]);                  // pushed: its knots don't overflow
        }
        for (int c = 0; c + 1 < C; ++c) {
            const Int g = k <= Int(c);                   // m = c, d = c + 1; else m = c + 1, d = c
            const Int sg = 2 * g - 1;
            auto sel = [&](const Int& a, const Int& b) { return iif(g, a, b); };
            const Int pm = sel(x[P_POS<R>(c)], x[P_POS<R>(c + 1)]), qm = sel(q[c], q[c + 1]);
            const Int mm = sel(mine[c], mine[c + 1]), mvm = sel(mv[c], mv[c + 1]);
            const Int fm = sel(x[P_FREE<R>(c)], x[P_FREE<R>(c + 1)]);
            const Int mvd = sel(mv[c + 1], mv[c]), qd = sel(q[c + 1], q[c]);
            const Int fd = sel(x[P_FREE<R>(c + 1)], x[P_FREE<R>(c)]), pd = sel(x[P_POS<R>(c + 1)], x[P_POS<R>(c)]);
            // f: m's path; knots 0, 1 (pickup or push target), 2 (end of service), 3 (the target)
            const Int pu = abs(qm - pm) / v;
            const Int u1 = iif(mm, dead, pu);
            Int u2, u3;     // the end of k's pickup service, and its arrival at D
            if constexpr (R == 4) {
                u2 = iif(mm, dead + hUp, pu);
                u3 = iif(mm, dead + hUp + flow, pu);
            } else {
                u2 = iif(mm, dead + svc, pu);
                u3 = iif(mm, dead + svc + flow, pu);
            }
            const Int y0 = sg * pm, y1 = sg * iif(mm, P, qm), y3 = sg * iif(mm, D, qm);
            // h: d's trajectory less safety, in m's direction; knot 6 is d's push in this step
            std::array<Int, kK<R> + 1> ht, hx;
            for (int j = 0; j + 1 < kK<R>; ++j) {
                ht[j] = sel(x[P_KT<R>(c + 1, j)], x[P_KT<R>(c, j)]);
                hx[j] = sg * sel(x[P_KX<R>(c + 1, j)], x[P_KX<R>(c, j)]) - s;
            }
            ht[kK<R> - 1] = fd;
            hx[kK<R> - 1] = sg * pd - s;
            ht[kK<R>] = fd + abs(qd - pd) / v;
            hx[kK<R>] = sg * qd - s;
            auto lastBelow = [&](const Int& y) {
                Int t = Int(-kFar);
                for (int j = 0; j < kK<R>; ++j)
                    t = max(t, iif(hx[j + 1] < y, ht[j + 1], iif(hx[j] < y, ht[j] + (y - hx[j]) / v, Int(-kFar))));
                return t;
            };
            auto firstAbove = [&](const Int& y) {
                auto seg = [&](const Int& fa, const Int& fb, const Int& ua) {
                    return iif(fa > y, ua, iif(fb > y, ua + (y - fa) / v, Int(kFar)));
                };
                return min(seg(y0, y1, Int(0)), seg(y1, y3, u2));
            };
            Int X = max(max(lastBelow(y0), lastBelow(y1) - u1), lastBelow(y3) - u3);
            for (int j = 0; j <= kK<R>; ++j) X = max(X, ht[j] - firstAbove(hx[j]));
            X = iif(mvd, min(X, fd), X);
            S = max(S, iif(mvm && (fm < X), X, Int(0)));
        }
    }
    const Int pick = S + dead;
    const Int end = pick + hService + (mx - mn) / v;

    ops::LamState<kParts<C, R>> out;
    for (int c = 0; c < C; ++c) {
        const Int fc = x[P_FREE<R>(c)];
        out.part[P_POS<R>(c)] = q[c].n;
        out.part[P_LAST<R>(c)] = iif(mine[c], item, x[P_LAST<R>(c)]).n;
        if constexpr (R == 0) {
            out.part[P_FREE<R>(c)] = iif(mine[c], end, max(fc, S + (nhi[c] - nlo[c]) / v)).n;
            out.part[P_LO(c)] = iif(mv[c], nlo[c], x[P_LO(c)]).n;
            out.part[P_HI(c)] = iif(mv[c], nhi[c], x[P_HI(c)]).n;
        } else if constexpr (R >= 3) {
            // k: [knots 4 to kK<R> - 1, (S, p), (pick, P), (pick + service, P)], then (end, D);
            // pushed: [knots 2 to kK<R> - 1, (start, p)], then (arrival, q); standing: unchanged
            const Int pc = x[P_POS<R>(c)];
            const Int st = max(S, fc), arr = st + abs(q[c] - pc) / v;
            const Int psh = mv[c] - mine[c];
            auto kt = [&](int j) { return j + 1 < kK<R> ? x[P_KT<R>(c, j)] : fc; };
            auto kx = [&](int j) { return j + 1 < kK<R> ? x[P_KX<R>(c, j)] : pc; };
            for (int j = 0; j + 1 < kK<R>; ++j) {
                // k keeps its last n knots, a pushed crane its last kK<R> - 2; rule 4: k's path has
                // one knot more, its arrival at D (rule 4: it then stands there until its end)
                const int L = R == 4 ? 5 : 4, n = kK<R> - L;
                Int mt, mx;
                if constexpr (R == 4) {
                    mt = j < n ? kt(j + L) : j == n ? S : j == n + 1 ? pick : j == n + 2 ? pick + hUp : pick + hUp + (B - A) / v;
                    mx = j < n ? kx(j + L) : j == n ? pc : j < n + 3 ? P : D;
                } else {
                    mt = j < n ? kt(j + 4) : j == n ? S : j == n + 1 ? pick : pick + hService;
                    mx = j < n ? kx(j + 4) : j == n ? pc : P;
                }
                const Int pt = j + 2 < kK<R> ? kt(j + 2) : st, px = j + 2 < kK<R> ? kx(j + 2) : pc;
                out.part[P_KT<R>(c, j)] = iif(mine[c], mt, iif(psh, pt, kt(j))).n;
                out.part[P_KX<R>(c, j)] = iif(mine[c], mx, iif(psh, px, kx(j))).n;
            }
            out.part[P_FREE<R>(c)] = iif(mine[c], end, iif(mv[c], arr, fc)).n;
            out.part[P_LEND<R>(c)] = iif(mine[c], end, x[P_LEND<R>(c)]).n;
        } else {
            // a pushed crane that starts late is in its previous move until then: its
            // stretch until the new free time covers both moves
            const Int late_c = fc > S;
            out.part[P_FREE<R>(c)] = iif(mine[c], end, iif(mv[c], max(S, fc) + (nhi[c] - nlo[c]) / v, fc)).n;
            out.part[P_LO(c)] = iif(mv[c], min(nlo[c], iif(late_c, x[P_LO(c)], nlo[c])), x[P_LO(c)]).n;
            out.part[P_HI(c)] = iif(mv[c], max(nhi[c], iif(late_c, x[P_HI(c)], nhi[c])), x[P_HI(c)]).n;
            if constexpr (R == 2)
                out.part[P_LEAD<C>(c)] = iif(mine[c], pick + hService, iif(mv[c], max(S, fc), x[P_LEAD<C>(c)])).n;
        }
    }
    out.part[P_S<C, R>] = S.n;
    out.part[P_PICK<C, R>] = pick.n;
    out.part[P_END<C, R>] = end.n;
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

template <int C, int R>
CranePlan solveC(const CraneData& in, double seconds, int threads, long long seed, long long work, const WarmStart* warm) {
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
    if constexpr (R == 4) m.bind(hUp = in.pickShare * in.service);

    ops::InitState<kParts<C, R>> init;
    for (int c = 0; c < C; ++c) {
        const double p0 = in.initPos[static_cast<size_t>(c)];
        init.part[P_POS<R>(c)] = p0;
        init.part[P_FREE<R>(c)] = 0.0;
        init.part[P_LAST<R>(c)] = static_cast<double>(N);
        if constexpr (R >= 3) {
            init.part[P_LEND<R>(c)] = 0.0;
            for (int j = 0; j + 1 < kK<R>; ++j) {
                init.part[P_KT<R>(c, j)] = 0.0;
                init.part[P_KX<R>(c, j)] = p0;
            }
        } else {
            init.part[P_LO(c)] = p0;
            init.part[P_HI(c)] = p0;
        }
    }
    init.part[P_S<C, R>] = 0.0;
    init.part[P_PICK<C, R>] = 0.0;
    init.part[P_END<C, R>] = 0.0;
    if constexpr (R == 2)
        for (int c = 0; c < C; ++c) init.part[P_LEAD<C>(c)] = 0.0;

    auto parts = sequence.scan(init, [](auto... a) {
        return step<C, R>(std::array<Int, sizeof...(a)>{a...});
    });

    m.constraint(parts[P_END<C, R>] <= sequence.map(in.due));
    Exprs ends;
    for (int c = 0; c < C; ++c) ends.push_back(parts[P_FREE<R>(c)].last());
    Expr makespan = max(ends);
    m.minimize(makespan);
    m.minimize(parts[P_END<C, R>].sum());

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
    if (warm) {
        hints.start(sequence, warm->seq);
        hints.start(crane, warm->crane);
    } else {
        hints.start(crane, zone);
    }
    auto sol = m.solve(Duration(seconds), hints);

    CranePlan plan;
    const std::vector<int> seq = sol[sequence];
    const std::vector<int> asg = sol[crane];
    const Values S = sol[parts[P_S<C, R>]], pick = sol[parts[P_PICK<C, R>]], end = sol[parts[P_END<C, R>]];
    std::array<Values, C> pos, freeAt;
    for (int c = 0; c < C; ++c) {
        pos[static_cast<size_t>(c)] = sol[parts[P_POS<R>(c)]];
        freeAt[static_cast<size_t>(c)] = sol[parts[P_FREE<R>(c)]];
    }
    for (int i = 0; i < N; ++i) {
        CraneStep st;
        st.activity = seq[static_cast<size_t>(i)];
        st.crane = asg[static_cast<size_t>(st.activity)];
        st.start = S[static_cast<size_t>(i)];
        st.pick = pick[static_cast<size_t>(i)];
        st.end = end[static_cast<size_t>(i)];
        for (int c = 0; c < C; ++c) {
            const size_t cc = static_cast<size_t>(c), ii = static_cast<size_t>(i);
            const double before = i == 0 ? in.initPos[cc] : pos[cc][ii - 1];
            st.pos.push_back(pos[cc][ii]);
            // a pushed crane arrives at its free time, so it started its move a travel time earlier
            st.move.push_back(c == st.crane || pos[cc][ii] == before ? st.start
                                                                      : freeAt[cc][ii] - std::abs(pos[cc][ii] - before) / in.speed);
        }
        plan.steps.push_back(std::move(st));
    }
    plan.makespan = sol[makespan];
    plan.feasible = sol.feasible();
    return plan;
}

template <int C>
CranePlan dispatch(const CraneData& in, double seconds, int threads, long long seed, long long work, int rule, const WarmStart* warm) {
    if constexpr (C > kMaxCranes) {
        throw std::invalid_argument("at most " + std::to_string(kMaxCranes) + " cranes (the decoder's scan must fit Solventia's limits)");
    } else {
        if (in.cranes == C) {
            if (rule == 3 && in.pickShare < 1) return solveC<C, 4>(in, seconds, threads, seed, work, warm);
            if (rule == 3) return solveC<C, 3>(in, seconds, threads, seed, work, warm);
            if (rule == 2) return solveC<C, 2>(in, seconds, threads, seed, work, warm);
            if (rule == 1) return solveC<C, 1>(in, seconds, threads, seed, work, warm);
            return solveC<C, 0>(in, seconds, threads, seed, work, warm);
        }
        return dispatch<C + 1>(in, seconds, threads, seed, work, rule, warm);
    }
}
} // namespace


CranePlan solveCranes(const CraneData& in, double seconds, int threads, long long seed, long long work, Decoder decoder, const WarmStart* warm) {
    if (in.cranes < 1) throw std::invalid_argument("need at least one crane");
    int rule = 3;                         // Auto and Track
    if (decoder == Decoder::Strict) rule = 0;
    else if (decoder == Decoder::Entry) rule = 1;
    else if (decoder == Decoder::Follow) rule = 2;
    if (!(in.pickShare >= 0 && in.pickShare <= 1)) throw std::invalid_argument("the pickup share must be between 0 and 1");
    if (in.pickShare < 1 && rule != 3)
        throw std::invalid_argument("a service split between pickup and dropoff (pickup share < 1) needs the track decoder");
    return dispatch<1>(in, seconds, threads, seed, work, rule, warm);
}
