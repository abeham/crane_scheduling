// The extended crane model (docs/extended-model.md): the track decoder of src/model.cpp with the
// options A-F. bench/decode_ext.py is the same decoder in Python (its docstring explains each
// rule); bench/replay_ext.py checks that the two agree step by step.
//
// Decisions
//   sequence  order(items, preds): activities 0..N-1, then the pauses (option E), then the zones
//             (option F); an item's step starts no earlier than the previous one's
//   crane     ints(items): the crane of each activity (a pause's is fixed, a zone has none)
//
// State per crane: pos, free, last activity, its end, its tool, and its last K breakpoints
// (K = 8, + 2 with tools, + 1 with push_loaded; the parts are sized for the largest K). Then
// the step's start, pick and end, the makespan so far (without pauses), an infeasibility flag
// (a push out of range, a tool stop out of range, no tool copy), one cleared flag per zone and
// one copy count per tool type (stations).
//
// Zones need lib-0.3.0: before it, the constraint form hash (msearch.hpp, Form::lambda) walked
// the lambda as a tree, and the zone rule reuses the start many times, so the search didn't
// start (finding 6 in the README).
//
// The options are known when the model is built, so the lambda is traced with only what they
// need: with every option off the tape computes exactly what the base model's track rule does.
// The number of state parts must be a compile-time constant (the template spelling of the
// scan), so it is sized for kMaxZones zones and kMaxTypes tool types.
#include <algorithm>
#include <array>
#include <cmath>
#include <numeric>
#include <stdexcept>
#include <string>
#include <utility>

#include <solventia.hpp>
#include "data.hpp"
#include "model_ext.hpp"

using namespace solventia;

namespace {
constexpr int kMaxCranes = 5;
constexpr int kKmax = 11;              // breakpoints per crane: 8, + 2 with tools, + 1 with push_loaded
constexpr int kMaxZones = 8;
constexpr int kMaxTypes = 4;
constexpr double kFar = 1e12;          // later than any time of a plan (finite: no inf * 0)
constexpr double kNoDue = 1e15;

constexpr int W = 5 + 2 * (kKmax - 1);   // parts per crane
constexpr int P_POS(int c) { return W * c + 0; }
constexpr int P_FREE(int c) { return W * c + 1; }
constexpr int P_LAST(int c) { return W * c + 2; }
constexpr int P_LEND(int c) { return W * c + 3; }
constexpr int P_TOOL(int c) { return W * c + 4; }
constexpr int P_KT(int c, int j) { return W * c + 5 + 2 * j; }   // knot j < K - 1
constexpr int P_KX(int c, int j) { return W * c + 6 + 2 * j; }
template <int C> constexpr int P_S = W * C;
template <int C> constexpr int P_PICK = W * C + 1;
template <int C> constexpr int P_END = W * C + 2;
template <int C> constexpr int P_SPAN = W * C + 3;
template <int C> constexpr int P_BAD = W * C + 4;
template <int C> constexpr int P_ZONE(int z) { return W * C + 5 + z; }
template <int C> constexpr int P_COUNT(int j) { return W * C + 5 + kMaxZones + j; }
template <int C> constexpr int kParts = W * C + 5 + kMaxZones + kMaxTypes;

// per item (activities, pauses, zones)
constexpr Vector<double> hKind, hP, hD, hSvc, hVl, hReady, hReq, hZi;
constexpr Vector<double> hUp;           // split service: the part at the pickup (a pause: its duration)
constexpr Vector<int> hCrane;
constexpr Table<double> hPrec;          // hPrec(item, pre) = 1; column NI: "no activity"
constexpr Table<double> hTC;            // per_crane change positions: (crane, type)
constexpr Vector<double> hSP;           // station positions, per type
constexpr Vector<double> hCS, hMin, hMax;   // per crane: c * safety, range

// What the options make of the step (known when the model is built).
struct Cfg {
    int K = 8;
    int zones = 0, types = 0;
    bool tools = false, stations = false, push = false, uniform = true, pauses = false;
    bool split = false;     // the service split between pickup and dropoff (pickup_share < 1)
    double ve = 1, s = 0, ch = 0, maxEx = -1;
    std::vector<Zone> zone;
    std::vector<double> minPos, maxPos;
};

// The step's configuration. Solventia's lambdas capture nothing (data goes through handles), and
// this is not data but what the tape is made of, so it lives here, set before the model is built
// (one model per process: crane_run_ext solves one instance).
Cfg gCfg;

using Knots = std::vector<std::pair<Int, Int>>;   // (time or offset, position)

// The last time h (constant after its last knot) is below y. Moving segments have slope +-v
// when every speed is the same (the base model's arithmetic, kept exact); else their own.
Int lastBelow(const Knots& h, const Int& y, const Cfg& g) {
    Int t = Int(-kFar);
    for (size_t j = 0; j + 1 < h.size(); ++j) {
        const auto& [t0, x0] = h[j];
        const auto& [t1, x1] = h[j + 1];
        const Int cross = g.uniform ? t0 + (y - x0) / Int(g.ve) : t0 + (y - x0) * (t1 - t0) / (x1 - x0);
        t = max(t, iif(x1 < y, t1, iif(x0 < y, cross, Int(-kFar))));
    }
    return t;
}

// The first offset at which path f (constant after its last knot) is above y.
Int firstAbove(const Knots& f, const Int& y, const Cfg& g) {
    Int u = Int(kFar);
    for (size_t i = 0; i < f.size(); ++i) {
        const auto& [u0, x0] = f[i];
        if (i + 1 == f.size()) {
            u = min(u, iif(x0 > y, u0, Int(kFar)));
            break;
        }
        const auto& [u1, x1] = f[i + 1];
        const Int cross = g.uniform ? u0 + (y - x0) / Int(g.ve) : u0 + (y - x0) * (u1 - u0) / (x1 - x0);
        u = min(u, iif(x0 > y, u0, iif(x1 > y, cross, Int(kFar))));
    }
    return u;
}

// (first, last) offset of path f strictly inside (lo, hi), first >= kFar if never; last is
// kFar if it ends inside and `tail` (the zone is cleared already) is set.
std::pair<Int, Int> inside(const Knots& f, double lo, double hi, const Int& tail) {
    Int first = Int(kFar), last = Int(-kFar);
    const Int L(lo), H(hi);
    for (size_t i = 0; i + 1 < f.size(); ++i) {
        const auto& [u0, x0] = f[i];
        const auto& [u1, x1] = f[i + 1];
        const Int a = min(x0, x1), b = max(x0, x1);
        const Int touches = (b > L) && (a < H);
        const Int still = x1 == x0;
        const Int ua = u0 + (min(max(L, a), H) - x0) / (x1 - x0) * (u1 - u0);
        const Int ub = u0 + (max(min(H, b), L) - x0) / (x1 - x0) * (u1 - u0);
        first = min(first, iif(touches, iif(still, u0, min(ua, ub)), Int(kFar)));
        last = max(last, iif(touches, iif(still, u1, max(ua, ub)), Int(-kFar)));
    }
    const auto& [uL, xL] = f.back();
    const Int in = (xL > L) && (xL < H);
    first = iif(in, min(first, uL), first);
    last = iif(in, iif(tail, Int(kFar), max(last, uL)), last);
    return {first, last};
}

template <int C>
ops::LamState<kParts<C>> step(const std::array<Int, kParts<C> + 1>& x, const Cfg& g) {
    const int K = g.K;
    const Int item = x[kParts<C>];
    const Int kind = hKind[item];
    const Int isZone = g.zones > 0 ? Int(kind == Int(2)) : Int(0);
    const Int isPause = g.pauses ? Int(kind == Int(1)) : Int(0);
    const Int isAct = kind == Int(0);
    const Int k = hCrane[item];
    const Int P = hP[item], D = hD[item], svc = hSvc[item], vl = hVl[item];
    const Int s = Int(g.s), ve = Int(g.ve);

    std::array<Int, C> pos, fr, mine;
    Int pk = 0, curT = 0;
    for (int c = 0; c < C; ++c) {
        pos[c] = x[P_POS(c)];
        fr[c] = x[P_FREE(c)];
        mine[c] = g.zones > 0 ? Int(iif(isZone, Int(0), k == Int(c))) : Int(k == Int(c));
        pk = pk + mine[c] * pos[c];
        if (g.tools) curT = curT + mine[c] * x[P_TOOL(c)];
    }
    // the empty run: straight, or by way of up to two tool stops (an unused stop is where the
    // crane already is, with length 0; it doesn't count for the sweep the pushes clear)
    Knots run{{Int(0), pk}};
    Int need = -1, change = 0, use1 = 0, use2 = 0, x1 = P, x2 = P, a1 = 0, a2 = 0, ch1 = 0, ch2 = 0;
    Int dead;
    if (g.tools) {
        need = hReq[item];
        change = (need >= Int(0)) && (curT != need) && (isZone == Int(0));
        const Int nz = max(need, Int(0)), oz = max(curT, Int(0));
        Int sNew;
        if (g.stations) {
            const Int sOld = hSP[oz];
            sNew = hSP[nz];
            use1 = change && (curT >= Int(0)) && (sOld != sNew);
            x1 = iif(use1, sOld, pk);
        } else {
            sNew = hTC(max(k, Int(0)), nz);
        }
        if (!g.stations) x1 = pk;
        use2 = change;
        x2 = iif(use2, sNew, x1);
        a1 = abs(x1 - pk) / ve;
        ch1 = use1 * Int(g.ch);
        a2 = a1 + ch1 + abs(x2 - x1) / ve;
        ch2 = use2 * Int(g.ch);
        run = {{Int(0), pk}, {a1, x1}, {a1 + ch1, x1}, {a2, x2}, {a2 + ch2, x2}};
        dead = a2 + ch2 + abs(P - x2) / ve;
    } else {
        dead = abs(P - pk) / ve;
    }
    const Int v1 = iif(use1, x1, P), v2 = iif(use2, x2, P);     // the stops in the sweep
    const Int mn = min(min(P, D), min(v1, v2)), mx = max(max(P, D), max(v1, v2));
    const Int A = mn - k * s, B = mx - k * s;
    const Int flow = abs(D - P) / vl;

    // push targets: around k, or (a zone's step) out of the zone
    std::array<Int, C> q, mv;
    Int split = -1;
    if (g.zones > 0) {
        const Int mid = (P + D) * Int(0.5);
        Int r = -1, l = C;
        for (int c = 0; c < C; ++c) {
            const Int in = (pos[c] > P) && (pos[c] < D);
            r = max(r, iif(in && (pos[c] <= mid), Int(c), Int(-1)));
            l = min(l, iif(in && (pos[c] > mid), Int(c), Int(C)));
        }
        split = iif(r >= Int(0), r, l - Int(1));
        for (int c = 0; c < C; ++c) {
            const Int cc = c;
            const Int qz = iif(r >= cc, min(pos[c], P - (r - cc) * s), iif(l <= cc, max(pos[c], D + (cc - l) * s), pos[c]));
            const Int qa = iif(mine[c], D, iif(k > cc, min(pos[c], A + hCS[cc]), max(pos[c], B + hCS[cc])));
            q[c] = iif(isZone, qz, qa);
        }
    } else {
        for (int c = 0; c < C; ++c) {
            const Int cc = c;
            q[c] = iif(mine[c], D, iif(k > cc, min(pos[c], A + hCS[cc]), max(pos[c], B + hCS[cc])));
        }
    }
    for (int c = 0; c < C; ++c) mv[c] = mine[c] || (q[c] != pos[c]);

    Int S = max(x[P_S<C>], hReady[item] - dead);
    if (g.zones > 0) S = max(x[P_S<C>], iif(isZone, Int(0), hReady[item] - dead));
    Int bad = 0;
    for (int d = 0; d < C; ++d) {
        S = max(S, mine[d] * fr[d]);                                         // k ends its last move first
        S = max(S, hPrec(item, x[P_LAST(d)]) * (x[P_LEND(d)] - dead));       // pick >= end of a predecessor
        S = max(S, (mv[d] - mine[d]) * x[P_KT(d, 2)]);                       // pushed: its knots don't overflow
    }
    // paths, as offsets from each mover's start; k's has the hold (push_loaded) once it is known.
    // up: when k's pickup service ends; with the split service (pickup_share < 1) k then stands
    // at D for the rest of it after its last knot, until its end (standing after the last knot
    // is implied everywhere). Without the split, up is svc itself: the same tape as before.
    const Int up = g.split ? Int(hUp[item]) : svc;
    Int hold = 0;
    auto kpath = [&](bool leg1) {
        Knots f = run;
        f.push_back({dead, P});
        f.push_back({dead + up, P});
        if (leg1) return f;
        if (g.push) f.push_back({dead + up + hold, P});
        f.push_back({dead + up + hold + flow, D});
        return f;
    };
    // The track bound of mover m (m = c if mIsC, else c + 1) against the other crane d of the pair
    // (c, c + 1), for a path f given as one per crane; base: the reduced knots of src/model.cpp.
    const bool base = !g.tools && !g.push && g.uniform && !g.split;   // the base arithmetic assumes one speed, no split
    auto pairBound = [&](int c, const Int& mIsC, const Knots& fk, bool kOnly) -> std::pair<Int, Int> {
        auto sel = [&](const Int& a, const Int& b) { return iif(mIsC, a, b); };
        const Int sg = 2 * mIsC - 1;
        const Int pm = sel(pos[c], pos[c + 1]), qm = sel(q[c], q[c + 1]);
        const Int mm = sel(mine[c], mine[c + 1]), mvm = sel(mv[c], mv[c + 1]);
        const Int fm = sel(fr[c], fr[c + 1]);
        const Int mvd = sel(mv[c + 1], mv[c]), qd = sel(q[c + 1], q[c]);
        const Int fd = sel(fr[c + 1], fr[c]), pd = sel(pos[c + 1], pos[c]);
        Knots h;
        for (int j = 0; j + 1 < K; ++j)
            h.push_back({sel(x[P_KT(c + 1, j)], x[P_KT(c, j)]), sg * sel(x[P_KX(c + 1, j)], x[P_KX(c, j)]) - s});
        h.push_back({fd, sg * pd - s});
        h.push_back({fd + abs(qd - pd) / ve, sg * qd - s});
        Int X;
        if (base && !kOnly) {
            // exactly the base model's arithmetic: knots 0, 1 and 3 of f, its first and loaded segments
            const Int pu = abs(qm - pm) / ve;
            const Int u1 = iif(mm, dead, pu), u2 = iif(mm, dead + svc, pu), u3 = iif(mm, dead + svc + flow, pu);
            const Int y0 = sg * pm, y1 = sg * iif(mm, P, qm), y3 = sg * iif(mm, D, qm);
            auto seg = [&](const Int& fa, const Int& fb, const Int& ua, const Int& y) {
                return iif(fa > y, ua, iif(fb > y, ua + (y - fa) / ve, Int(kFar)));
            };
            X = max(max(lastBelow(h, y0, g), lastBelow(h, y1, g) - u1), lastBelow(h, y3, g) - u3);
            for (const auto& [t, y] : h) X = max(X, t - min(seg(y0, y1, Int(0), y), seg(y1, y3, u2, y)));
        } else {
            Knots f;
            if (kOnly) {
                for (const auto& [u, xx] : fk) f.push_back({u, sg * xx});
            } else {
                const Int pu = abs(qm - pm) / ve;
                for (size_t i = 0; i < fk.size(); ++i) {
                    const Int ui = iif(mm, fk[i].first, i == 0 ? Int(0) : pu);
                    const Int xi = iif(mm, fk[i].second, i == 0 ? pm : qm);
                    f.push_back({ui, sg * xi});
                }
            }
            X = Int(-kFar);
            for (const auto& [u, y] : f) X = max(X, lastBelow(h, y, g) - u);
            for (const auto& [t, y] : h) X = max(X, t - firstAbove(f, y, g));
        }
        X = iif(mvd, min(X, fd), X);         // d escapes at the empty speed, never slower than m
        return {X, kOnly ? Int(mm) : Int(mvm && (fm < X))};
    };
    for (int c = 0; c + 1 < C; ++c) {
        const Int mIsC = g.zones > 0 ? Int(iif(isZone, split < Int(c + 1), k <= Int(c))) : Int(k <= Int(c));
        const Int skip = g.zones > 0 ? Int(isZone && (split == Int(c))) : Int(0);
        const auto [X, on] = pairBound(c, mIsC, kpath(g.push), false);
        S = max(S, iif(on && (skip == Int(0)), X, Int(0)));
    }
    // A: the loaded leg's own start, and B: the hold at most max_excess_loaded
    if (g.push) {
        Int X2 = Int(-kFar);
        const Knots leg{{Int(0), P}, {flow, D}};
        for (int c = 0; c + 1 < C; ++c) {
            const Int mIsC = k <= Int(c);
            const auto [X, isK] = pairBound(c, mIsC, leg, true);
            X2 = max(X2, iif(isK && (isZone == Int(0)), X, Int(-kFar)));
        }
        if (g.maxEx >= 0) S = max(S, X2 - Int(g.maxEx) - dead - up);
        hold = max(Int(0), X2 - (S + dead + up));
        if (g.zones > 0) hold = iif(isZone, Int(0), hold);
    }
    // F: every mover leaves a zone before it is blocked or enters it only after. Each (mover,
    // zone) pair forbids an open interval (L, H) of starts; the start is the least point >= S in
    // none of them, in closed form: E_i, the least free jump target t_j = to - first above H_i,
    // doesn't depend on S, so S appears once per interval. (Iterating "jump to the target" would
    // nest S in itself, which costs even more in the engine's constraint hash: see the header.)
    if (g.zones > 0) {
        const Knots fk = kpath(false);
        std::vector<Int> Ls, Hs, Ts;
        for (int c = 0; c < C; ++c)
            for (int z = 0; z < g.zones; ++z) {
                const Zone& zn = g.zone[static_cast<size_t>(z)];
                // c's path: k's, or a push (padded with its last knot to the same length)
                const Knots fp{{Int(0), pos[c]}, {abs(q[c] - pos[c]) / ve, q[c]}};
                Knots f;
                for (size_t i = 0; i < fk.size(); ++i) {
                    const auto& b = fp[std::min(i, fp.size() - 1)];
                    f.push_back({iif(mine[c], fk[i].first, b.first), iif(mine[c], fk[i].second, b.second)});
                }
                const Int own = isZone && (hZi[item] == Int(z));
                const auto [first, last] = inside(f, zn.lo, zn.hi, x[P_ZONE<C>(z)]);
                // the move started at st conflicts iff L0 < st < H; a push starts at max(S, free)
                const Int L0 = Int(zn.from + 1e-9) - last, H0 = Int(zn.to - 1e-9) - first;
                const Int act = mv[c] && (own == Int(0)) && (first < Int(kFar)) && (mine[c] || (fr[c] < H0));
                const Int L = iif(mine[c] || (fr[c] <= L0), L0, Int(-kFar));
                Ls.push_back(iif(act, L, Int(-kFar)));
                Hs.push_back(iif(act, H0, Int(-kFar)));
                Ts.push_back(iif(act, Int(zn.to) - first, Int(kFar)));
            }
        const size_t M = Ls.size();
        std::vector<Int> freeT;
        for (size_t j = 0; j < M; ++j) {
            Int in = 0;
            for (size_t i = 0; i < M; ++i) in = max(in, (Ts[j] > Ls[i]) && (Ts[j] < Hs[i]));
            freeT.push_back(in == Int(0));
        }
        Int Sz = S;
        for (size_t i = 0; i < M; ++i) {
            Int E = Int(kFar);
            for (size_t j = 0; j < M; ++j) E = min(E, iif(freeT[j] && (Ts[j] > Hs[i]), Ts[j], Int(kFar)));
            Sz = max(Sz, iif((S > Ls[i]) && (S < Hs[i]), E, Int(-kFar)));
        }
        S = Sz;
    }
    // ranges of pushes and of tool stops
    for (int c = 0; c < C; ++c) bad = max(bad, (q[c] < Int(g.minPos[static_cast<size_t>(c)] - 1e-9)) || (q[c] > Int(g.maxPos[static_cast<size_t>(c)] + 1e-9)));
    if (g.tools) {
        const Int lo = hMin[max(k, Int(0))], hi = hMax[max(k, Int(0))];
        bad = max(bad, use1 && ((x1 < lo - Int(1e-9)) || (x1 > hi + Int(1e-9))));
        bad = max(bad, use2 && ((x2 < lo - Int(1e-9)) || (x2 > hi + Int(1e-9))));
    }
    const Int pick = S + dead;
    const Int endK = pick + svc + hold + flow;

    ops::LamState<kParts<C>> out;
    Int zend = S, span = x[P_SPAN<C>];
    // k's path in absolute times, summed as src/model.cpp sums them: from the pick on, (pick + up)
    // + hold + flow, not S plus the offset (dead + up + ...), which rounds otherwise. The search
    // with several threads tells such last-bit differences apart (finding 7 in the README).
    Knots kp;
    for (const auto& [u, xx] : run) kp.push_back({S + u, xx});
    {
        Int t = pick + up;
        kp.push_back({pick, P});
        kp.push_back({t, P});
        if (g.push) { t = t + hold; kp.push_back({t, P}); }
        kp.push_back({t + flow, D});
    }
    // k's path, appended to its knots: without its last knot, which is the end (the free time
    // stores it); with the split service its last knot is the arrival at D, before the end, so all
    const int Lk = static_cast<int>(kp.size()) + (g.split ? 1 : 0);
    for (int c = 0; c < C; ++c) {
        const Int fc = fr[c], pc = pos[c];
        const Int st = max(S, fc), arr = st + abs(q[c] - pc) / ve;
        const Int psh = mv[c] - mine[c];
        auto kt = [&](int j) { return j + 1 < K ? x[P_KT(c, j)] : fc; };
        auto kx = [&](int j) { return j + 1 < K ? x[P_KX(c, j)] : pc; };
        // the new knots: old ones and the move's, the last K of them
        for (int j = 0; j + 1 < K; ++j) {
            // k: the last K of [old knots 0..K-1, its path]; pushed: of [old knots, (st, p), (arr, q)]
            Int mt, mxk;
            if (j + Lk < K) { mt = kt(j + Lk); mxk = kx(j + Lk); }
            else { mt = kp[static_cast<size_t>(j + Lk - K)].first; mxk = kp[static_cast<size_t>(j + Lk - K)].second; }
            const Int pt = j + 2 < K ? kt(j + 2) : st, px = j + 2 < K ? kx(j + 2) : pc;
            out.part[P_KT(c, j)] = iif(mine[c], mt, iif(psh, pt, kt(j))).n;
            out.part[P_KX(c, j)] = iif(mine[c], mxk, iif(psh, px, kx(j))).n;
        }
        for (int j = K - 1; j < kKmax - 1; ++j) {          // unused knot slots pass through
            out.part[P_KT(c, j)] = x[P_KT(c, j)].n;
            out.part[P_KX(c, j)] = x[P_KX(c, j)].n;
        }
        const Int fnew = iif(mine[c], endK, iif(mv[c], arr, fc));
        out.part[P_FREE(c)] = fnew.n;
        out.part[P_POS(c)] = q[c].n;
        out.part[P_LAST(c)] = iif(mine[c] && isAct, item, x[P_LAST(c)]).n;
        out.part[P_LEND(c)] = iif(mine[c] && isAct, endK, x[P_LEND(c)]).n;
        out.part[P_TOOL(c)] = g.tools ? iif(mine[c] && change, need, x[P_TOOL(c)]).n : x[P_TOOL(c)].n;
        zend = max(zend, iif(mv[c], arr, Int(0)));
        span = max(span, iif(mv[c] && ((isPause && mine[c]) == Int(0)), fnew, Int(0)));
    }
    const Int endStep = g.zones > 0 ? Int(iif(isZone, zend, endK)) : endK;
    // tool copies (stations): a take needs one, a return gives one back
    for (int j = 0; j < kMaxTypes; ++j) {
        Int cnt = x[P_COUNT<C>(j)];
        if (g.stations && j < g.types) {
            const Int take = use2 && (need == Int(j));
            const Int give = change && (curT >= Int(0)) && (curT == Int(j));
            bad = max(bad, take && (cnt < Int(1)));
            cnt = cnt - take + give;
        }
        out.part[P_COUNT<C>(j)] = cnt.n;
    }
    for (int z = 0; z < kMaxZones; ++z)
        out.part[P_ZONE<C>(z)] = (z < g.zones ? max(x[P_ZONE<C>(z)], isZone && (hZi[item] == Int(z))) : x[P_ZONE<C>(z)]).n;
    out.part[P_S<C>] = S.n;
    out.part[P_PICK<C>] = pick.n;
    out.part[P_END<C>] = endStep.n;
    out.part[P_SPAN<C>] = span.n;
    out.part[P_BAD<C>] = max(x[P_BAD<C>], bad).n;
    return out;
}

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
ExtPlan solveC(const CraneData& in, const ExtOptions& o, double seconds, int threads, long long seed, long long work, const WarmStart* warm) {
    const int N = in.n, NP = static_cast<int>(o.pauses.size()), NZ = static_cast<int>(o.zones.size());
    const int NI = N + NP + NZ;
    if (NZ > kMaxZones) throw std::invalid_argument("at most " + std::to_string(kMaxZones) + " zones");
    if (o.tools && o.types > kMaxTypes) throw std::invalid_argument("at most " + std::to_string(kMaxTypes) + " tool types");
    Cfg g;
    g.tools = o.tools;
    g.stations = o.tools && o.stations;
    g.push = o.pushLoaded;
    g.pauses = NP > 0;
    g.zones = NZ;
    g.zone = o.zones;
    g.types = o.tools ? o.types : 0;
    g.ve = o.speedEmpty;
    g.s = in.safety;
    g.ch = o.changeTime;
    g.maxEx = o.pushLoaded ? o.maxExcessLoaded : -1;
    g.split = o.pickupShare < 1;
    g.minPos = in.minPos;
    g.maxPos = in.maxPos;
    g.K = 8 + (g.tools ? 2 : 0) + (g.push ? 1 : 0);
    // the split service adds a knot to k's path; one more slot where the parts have room (they
    // are sized for tools and push_loaded together, kKmax)
    if (o.pickupShare < 1) g.K = std::min(kKmax, g.K + 1);
    for (double v : o.speedLoaded) g.uniform = g.uniform && v == o.speedEmpty;
    g.uniform = g.uniform && !g.tools;      // tool stops: segments of any length, still at +-v; kept general

    Model m;
    std::vector<int> items(static_cast<size_t>(NI));
    std::iota(items.begin(), items.end(), 0);
    std::vector<int> lo(static_cast<size_t>(NI), 0), hi(static_cast<size_t>(NI), 0);
    for (int a = 0; a < N; ++a) craneDomain(in, a, lo[static_cast<size_t>(a)], hi[static_cast<size_t>(a)]);
    for (int p = 0; p < NP; ++p) lo[static_cast<size_t>(N + p)] = hi[static_cast<size_t>(N + p)] = o.pauses[static_cast<size_t>(p)].crane;

    std::vector<double> kind(static_cast<size_t>(NI)), P(static_cast<size_t>(NI)), D(static_cast<size_t>(NI)), svc(static_cast<size_t>(NI)),
        vl(static_cast<size_t>(NI)), ready(static_cast<size_t>(NI)), due(static_cast<size_t>(NI)), req(static_cast<size_t>(NI), -1),
        zi(static_cast<size_t>(NI), -1), key(static_cast<size_t>(NI));
    for (int a = 0; a < N; ++a) {
        const size_t i = static_cast<size_t>(a);
        kind[i] = 0; P[i] = in.pickup[i]; D[i] = in.dropoff[i]; svc[i] = in.service; vl[i] = o.speedLoaded[i];
        ready[i] = in.ready[i]; due[i] = in.due[i] > 0 ? in.due[i] : kNoDue;
        if (o.tools) req[i] = o.required[i];
        key[i] = in.ready[i] * 1e4 + in.pickup[i];
    }
    for (int p = 0; p < NP; ++p) {
        const size_t i = static_cast<size_t>(N + p);
        const Pause& q = o.pauses[static_cast<size_t>(p)];
        kind[i] = 1; P[i] = D[i] = q.pos; svc[i] = q.duration; vl[i] = o.speedEmpty; ready[i] = q.earliest;
        due[i] = std::isfinite(q.latestEnd) ? q.latestEnd : kNoDue;
        key[i] = q.earliest * 1e4 + q.pos;
    }
    const double rail = in.maxPos.back() - in.minPos.front();
    for (int z = 0; z < NZ; ++z) {
        const size_t i = static_cast<size_t>(N + NP + z);
        const Zone& q = o.zones[static_cast<size_t>(z)];
        kind[i] = 2; P[i] = q.lo; D[i] = q.hi; svc[i] = 0; vl[i] = o.speedEmpty; ready[i] = 0; due[i] = q.from; zi[i] = z;
        key[i] = std::max(0.0, q.from - rail / o.speedEmpty) * 1e4;
    }
    std::vector<std::vector<int>> pred(static_cast<size_t>(NI));
    for (int a = 0; a < N; ++a) pred[static_cast<size_t>(a)] = in.pred[static_cast<size_t>(a)];
    auto sequence = order(m, items, pred, key);
    auto crane = m.ints(NI, lo, hi);

    Dense<double> prec(NI, NI + 1);
    for (int a = 0; a < N; ++a)
        for (int p : in.pred[static_cast<size_t>(a)]) prec(a, p) = 1;
    std::vector<double> cs(static_cast<size_t>(C)), sp(static_cast<size_t>(std::max(1, g.types)), 0.0);
    for (int c = 0; c < C; ++c) cs[static_cast<size_t>(c)] = c * in.safety;
    Dense<double> tc(C, std::max(1, g.types));
    if (o.tools && !o.stations)
        for (int c = 0; c < C; ++c)
            for (int j = 0; j < o.types; ++j) tc(c, j) = o.perCrane[static_cast<size_t>(c)][static_cast<size_t>(j)];
    if (g.stations)
        for (int j = 0; j < o.types; ++j) sp[static_cast<size_t>(j)] = o.station[static_cast<size_t>(j)].pos;
    m.bind(hKind = kind, hP = P, hD = D, hSvc = svc, hVl = vl, hReady = ready, hReq = req, hZi = zi,
           hPrec = prec, hTC = tc, hSP = sp, hCS = cs, hMin = in.minPos, hMax = in.maxPos, hCrane = crane);
    if (g.split) {      // the pickup's share of an activity's service; pauses and zones keep theirs whole
        std::vector<double> upv(svc);
        for (int a = 0; a < N; ++a) upv[static_cast<size_t>(a)] = o.pickupShare * in.service;
        m.bind(hUp = upv);
    }

    ops::InitState<kParts<C>> init;
    for (int c = 0; c < C; ++c) {
        const double p0 = in.initPos[static_cast<size_t>(c)];
        init.part[P_POS(c)] = p0;
        init.part[P_FREE(c)] = 0.0;
        init.part[P_LAST(c)] = static_cast<double>(NI);
        init.part[P_LEND(c)] = 0.0;
        init.part[P_TOOL(c)] = o.tools ? o.initial[static_cast<size_t>(c)] : -1.0;
        for (int j = 0; j + 1 < kKmax; ++j) {
            init.part[P_KT(c, j)] = 0.0;
            init.part[P_KX(c, j)] = p0;
        }
    }
    init.part[P_S<C>] = 0.0;
    init.part[P_PICK<C>] = 0.0;
    init.part[P_END<C>] = 0.0;
    init.part[P_SPAN<C>] = 0.0;
    init.part[P_BAD<C>] = 0.0;
    for (int z = 0; z < kMaxZones; ++z) init.part[P_ZONE<C>(z)] = 0.0;
    for (int j = 0; j < kMaxTypes; ++j) init.part[P_COUNT<C>(j)] = g.stations && j < g.types ? o.station[static_cast<size_t>(j)].copies : 0.0;

    gCfg = g;
    auto parts = sequence.scan(init, [](auto... a) {
        return step<C>(std::array<Int, sizeof...(a)>{a...}, gCfg);
    });

    m.constraint(parts[P_END<C>] <= sequence.map(due));
    if (NZ > 0 || o.tools) m.constraint(parts[P_BAD<C>].last() <= 0.0);
    Expr makespan;
    if (NP == 0) {               // as the base model: when the last crane stops
        Exprs ends;
        for (int c = 0; c < C; ++c) ends.push_back(parts[P_FREE(c)].last());
        makespan = max(ends);
    } else {
        makespan = parts[P_SPAN<C>].last();
    }
    m.minimize(makespan);
    m.minimize(parts[P_END<C>].sum());

    const double left = in.minPos.front(), right = in.maxPos.back();
    std::vector<int> zone(static_cast<size_t>(NI), 0);
    for (int a = 0; a < NI; ++a) {
        if (a >= N) { zone[static_cast<size_t>(a)] = lo[static_cast<size_t>(a)]; continue; }
        const double mid = 0.5 * (in.pickup[static_cast<size_t>(a)] + in.dropoff[static_cast<size_t>(a)]);
        const int z = static_cast<int>((mid - left) / std::max(1e-9, right - left) * C);
        zone[static_cast<size_t>(a)] = std::clamp(z, lo[static_cast<size_t>(a)], hi[static_cast<size_t>(a)]);
    }
    Hints hints;
    if (threads > 0) hints.threads(threads);
    if (seed >= 0) hints.seed(static_cast<std::uint64_t>(seed));
    if (work > 0) hints.work(work);
    if (warm) {                 // items: activities, pauses, zones (as plan.seq and plan.crane)
        hints.start(sequence, warm->seq);
        hints.start(crane, warm->crane);
    } else {
        hints.start(crane, zone);
    }
    auto sol = m.solve(Duration(seconds), hints);

    // the plan: steps, and every crane's trajectory from the knots of every step's state
    ExtPlan plan;
    plan.seq = sol[sequence];
    plan.crane = sol[crane];
    const Values S = sol[parts[P_S<C>]], pick = sol[parts[P_PICK<C>]], end = sol[parts[P_END<C>]];
    std::vector<std::vector<std::pair<double, double>>> kn(static_cast<size_t>(C));
    std::vector<Values> tool(static_cast<size_t>(C)), posv(static_cast<size_t>(C));
    for (int c = 0; c < C; ++c) {
        kn[static_cast<size_t>(c)].push_back({0.0, in.initPos[static_cast<size_t>(c)]});
        const Values fv = sol[parts[P_FREE(c)]];
        posv[static_cast<size_t>(c)] = sol[parts[P_POS(c)]];
        tool[static_cast<size_t>(c)] = sol[parts[P_TOOL(c)]];
        for (int j = 0; j + 1 < g.K; ++j) {
            const Values t = sol[parts[P_KT(c, j)]], xx = sol[parts[P_KX(c, j)]];
            for (size_t i = 0; i < t.size(); ++i) kn[static_cast<size_t>(c)].push_back({t[i], xx[i]});
        }
        for (size_t i = 0; i < fv.size(); ++i) kn[static_cast<size_t>(c)].push_back({fv[i], posv[static_cast<size_t>(c)][i]});
    }
    for (int c = 0; c < C; ++c) {
        auto& v = kn[static_cast<size_t>(c)];
        std::sort(v.begin(), v.end());
        v.erase(std::unique(v.begin(), v.end()), v.end());
        plan.traj.push_back(v);
    }
    for (size_t i = 0; i < plan.seq.size(); ++i) {
        const int it = plan.seq[i];
        ExtStep st;
        st.item = it;
        st.kind = it < N ? 0 : it < N + NP ? 1 : 2;
        st.crane = st.kind == 2 ? -1 : plan.crane[static_cast<size_t>(it)];
        st.start = S[i];
        st.pick = pick[i];
        st.end = end[i];
        // tool changes: replay the stops of the step (double arithmetic as in the lambda)
        if (o.tools && st.kind == 0) {
            const int k = st.crane;
            const double before = i == 0 ? (o.initial[static_cast<size_t>(k)]) : tool[static_cast<size_t>(k)][i - 1];
            const int need = o.required[static_cast<size_t>(it)];
            if (need >= 0 && static_cast<int>(before) != need) {
                const int cur = static_cast<int>(before);
                const double p0 = i == 0 ? in.initPos[static_cast<size_t>(k)] : posv[static_cast<size_t>(k)][i - 1];
                double xa = p0, xb;
                bool u1 = false;
                if (o.stations) {
                    const double so = cur >= 0 ? o.station[static_cast<size_t>(cur)].pos : 0, sn = o.station[static_cast<size_t>(need)].pos;
                    u1 = cur >= 0 && so != sn;
                    if (u1) xa = so;
                    xb = sn;
                } else {
                    xb = o.perCrane[static_cast<size_t>(k)][static_cast<size_t>(need)];
                }
                const double t1 = std::abs(xa - p0) / o.speedEmpty, c1 = u1 ? o.changeTime : 0;
                const double t2 = t1 + c1 + std::abs(xb - xa) / o.speedEmpty;
                if (u1) plan.changes.push_back({k, st.start + t1, st.start + t1 + c1, xa, cur, -1});
                plan.changes.push_back({k, st.start + t2, st.start + t2 + o.changeTime, xb,
                                        o.stations ? (u1 ? -1 : cur) : cur, need});
            }
        }
        plan.steps.push_back(st);
    }
    plan.makespan = sol[makespan];
    plan.feasible = sol.feasible();
    return plan;
}

template <int C>
ExtPlan dispatch(const CraneData& in, const ExtOptions& o, double seconds, int threads, long long seed, long long work, const WarmStart* warm) {
    if constexpr (C > kMaxCranes) {
        throw std::invalid_argument("at most " + std::to_string(kMaxCranes) + " cranes");
    } else {
        if (in.cranes == C) return solveC<C>(in, o, seconds, threads, seed, work, warm);
        return dispatch<C + 1>(in, o, seconds, threads, seed, work, warm);
    }
}
} // namespace

ExtPlan solveCranesExt(const CraneData& in, const ExtOptions& o, double seconds, int threads, long long seed, long long work, const WarmStart* warm) {
    if (in.cranes < 1) throw std::invalid_argument("need at least one crane");
    return dispatch<1>(in, o, seconds, threads, seed, work, warm);
}
