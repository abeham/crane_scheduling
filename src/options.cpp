// The options sidecar of the extended model: a small JSON reader and the defaults and checks of
// docs/extended-model.md. bench/options_ext.py has the same rules (and a few more checks of
// feasibility); this reader checks what the decoder relies on.
#include "options.hpp"

#include <cctype>
#include <cmath>
#include <fstream>
#include <map>
#include <memory>
#include <sstream>
#include <stdexcept>

namespace {

// ---------- a minimal JSON value and parser ----------
struct J {
    enum T { Null, Bool, Num, Str, Arr, Obj } t = Null;
    bool b = false;
    double n = 0;
    std::string s;
    std::vector<J> a;
    std::map<std::string, J> o;
};

struct Parser {
    const std::string& s;
    size_t i = 0;
    [[noreturn]] void fail(const std::string& m) const { throw std::runtime_error("JSON at " + std::to_string(i) + ": " + m); }
    void ws() { while (i < s.size() && std::isspace(static_cast<unsigned char>(s[i]))) ++i; }
    bool lit(const char* w) {
        const size_t n = std::char_traits<char>::length(w);
        if (s.compare(i, n, w) == 0) { i += n; return true; }
        return false;
    }
    std::string str() {
        if (s[i] != '"') fail("expected a string");
        std::string out;
        for (++i; i < s.size() && s[i] != '"'; ++i) {
            if (s[i] == '\\') {
                ++i;
                if (i >= s.size()) fail("bad escape");
                const char c = s[i];
                out += c == 'n' ? '\n' : c == 't' ? '\t' : c;   // \uXXXX is not needed here
            } else {
                out += s[i];
            }
        }
        if (i >= s.size()) fail("unterminated string");
        ++i;
        return out;
    }
    J value() {
        ws();
        if (i >= s.size()) fail("unexpected end");
        J v;
        const char c = s[i];
        if (c == '{') {
            v.t = J::Obj;
            ++i;
            ws();
            if (s[i] == '}') { ++i; return v; }
            for (;;) {
                ws();
                std::string k = str();
                ws();
                if (s[i] != ':') fail("expected ':'");
                ++i;
                v.o[k] = value();
                ws();
                if (s[i] == ',') { ++i; continue; }
                if (s[i] == '}') { ++i; return v; }
                fail("expected ',' or '}'");
            }
        }
        if (c == '[') {
            v.t = J::Arr;
            ++i;
            ws();
            if (s[i] == ']') { ++i; return v; }
            for (;;) {
                v.a.push_back(value());
                ws();
                if (s[i] == ',') { ++i; continue; }
                if (s[i] == ']') { ++i; return v; }
                fail("expected ',' or ']'");
            }
        }
        if (c == '"') { v.t = J::Str; v.s = str(); return v; }
        if (lit("true")) { v.t = J::Bool; v.b = true; return v; }
        if (lit("false")) { v.t = J::Bool; return v; }
        if (lit("null")) return v;
        if (lit("Infinity")) { v.t = J::Num; v.n = INFINITY; return v; }
        size_t used = 0;
        try { v.n = std::stod(s.substr(i), &used); } catch (...) { fail("bad value"); }
        v.t = J::Num;
        i += used;
        return v;
    }
};

const J* get(const J& o, const char* k) {
    auto it = o.o.find(k);
    return it == o.o.end() || it->second.t == J::Null ? nullptr : &it->second;
}
double num(const J& v, const std::string& what) {
    if (v.t != J::Num) throw std::runtime_error(what + ": expected a number");
    return v.n;
}
int integer(const J& v, const std::string& what) {
    const double x = num(v, what);
    if (x != std::floor(x)) throw std::runtime_error(what + ": expected an integer");
    return static_cast<int>(x);
}
const std::vector<J>& arr(const J& v, const std::string& what, size_t n = 0) {
    if (v.t != J::Arr) throw std::runtime_error(what + ": expected a list");
    if (n && v.a.size() != n) throw std::runtime_error(what + ": expected " + std::to_string(n) + " entries");
    return v.a;
}
void keys(const J& v, const std::string& what, std::initializer_list<const char*> known) {
    if (v.t != J::Obj) throw std::runtime_error(what + ": expected an object");
    for (const auto& [k, x] : v.o) {
        bool ok = false;
        for (const char* q : known) ok = ok || k == q;
        if (!ok) throw std::runtime_error(what + ": unknown key '" + k + "'");
    }
}

void fill(const J& root, const CraneData& in, ExtOptions& o) {
    const size_t N = static_cast<size_t>(in.n), C = static_cast<size_t>(in.cranes);
    keys(root, "options", {"pickup_share", "speed", "push_loaded", "max_excess_loaded", "tools", "pauses", "zones"});
    o.speedEmpty = in.speed;
    double loaded = -1;
    if (const J* sp = get(root, "speed")) {
        keys(*sp, "speed", {"empty", "loaded", "loaded_by_activity"});
        if (const J* e = get(*sp, "empty")) o.speedEmpty = num(*e, "speed.empty");
        if (const J* l = get(*sp, "loaded")) loaded = num(*l, "speed.loaded");
        if (const J* l = get(*sp, "loaded_by_activity"))
            for (const J& x : arr(*l, "speed.loaded_by_activity", N)) o.speedLoaded.push_back(num(x, "speed.loaded_by_activity"));
    }
    if (loaded < 0) loaded = o.speedEmpty;
    if (o.speedLoaded.empty()) o.speedLoaded.assign(N, loaded);
    if (o.speedEmpty <= 0) throw std::runtime_error("speed.empty must be > 0");
    for (double x : o.speedLoaded)
        if (x <= 0 || x > o.speedEmpty * (1 + 1e-12)) throw std::runtime_error("a loaded speed must be > 0 and at most speed.empty");
    if (const J* p = get(root, "push_loaded")) {
        if (p->t != J::Bool) throw std::runtime_error("push_loaded: expected true or false");
        o.pushLoaded = p->b;
    }
    if (const J* m = get(root, "max_excess_loaded")) o.maxExcessLoaded = num(*m, "max_excess_loaded");
    o.pickupShare = in.pickShare;
    if (const J* r = get(root, "pickup_share")) o.pickupShare = num(*r, "pickup_share");
    if (!(o.pickupShare >= 0 && o.pickupShare <= 1)) throw std::runtime_error("pickup_share: between 0 and 1");

    if (const J* t = get(root, "tools")) {
        keys(*t, "tools", {"types", "required", "initial", "change_time", "mode", "per_crane", "stations"});
        o.tools = true;
        if (!get(*t, "types")) throw std::runtime_error("tools.types: missing");
        o.types = static_cast<int>(arr(*get(*t, "types"), "tools.types").size());
        if (o.types < 1) throw std::runtime_error("tools.types: needs at least one type");
        o.required.assign(N, -1);
        o.initial.assign(C, -1);
        if (const J* r = get(*t, "required"))
            for (size_t a = 0; a < N; ++a) o.required[a] = integer(arr(*r, "tools.required", N)[a], "tools.required");
        if (const J* r = get(*t, "initial"))
            for (size_t c = 0; c < C; ++c) o.initial[c] = integer(arr(*r, "tools.initial", C)[c], "tools.initial");
        for (int x : o.required) if (x < -1 || x >= o.types) throw std::runtime_error("tools.required: bad type");
        for (int x : o.initial) if (x < -1 || x >= o.types) throw std::runtime_error("tools.initial: bad type");
        if (const J* ch = get(*t, "change_time")) o.changeTime = num(*ch, "tools.change_time");
        const J* pc = get(*t, "per_crane");
        const J* st = get(*t, "stations");
        std::string mode;
        if (const J* m = get(*t, "mode")) mode = m->s;
        else if (pc && !st) mode = "per_crane";
        else if (st && !pc) mode = "stations";
        else throw std::runtime_error("tools.mode: missing (and not inferable)");
        if (mode == "per_crane") {
            if (!pc) throw std::runtime_error("tools.per_crane: required in per_crane mode");
            for (size_t c = 0; c < C; ++c) {
                std::vector<double> row;
                for (const J& x : arr(arr(*pc, "tools.per_crane", C)[c], "tools.per_crane[c]", static_cast<size_t>(o.types)))
                    row.push_back(num(x, "tools.per_crane"));
                for (double x : row)
                    if (x < in.minPos[c] || x > in.maxPos[c]) throw std::runtime_error("tools.per_crane: a change position outside the crane's range");
                o.perCrane.push_back(row);
            }
        } else if (mode == "stations") {
            if (!st) throw std::runtime_error("tools.stations: required in stations mode");
            o.stations = true;
            o.station.assign(static_cast<size_t>(o.types), Station{});
            std::vector<bool> seen(static_cast<size_t>(o.types), false);
            for (const J& s : arr(*st, "tools.stations")) {
                keys(s, "tools.stations[]", {"type", "pos", "copies"});
                const J* ty = get(s, "type");
                const J* ps = get(s, "pos");
                if (!ty || !ps) throw std::runtime_error("tools.stations: type and pos are required");
                const int j = integer(*ty, "tools.stations.type");
                if (j < 0 || j >= o.types || seen[static_cast<size_t>(j)]) throw std::runtime_error("tools.stations: one station per type");
                seen[static_cast<size_t>(j)] = true;
                o.station[static_cast<size_t>(j)].pos = num(*ps, "tools.stations.pos");
                if (const J* cp = get(s, "copies")) o.station[static_cast<size_t>(j)].copies = integer(*cp, "tools.stations.copies");
            }
            for (bool b : seen) if (!b) throw std::runtime_error("tools.stations: every type needs a station");
        } else {
            throw std::runtime_error("tools.mode: per_crane | stations");
        }
    }
    if (const J* ps = get(root, "pauses"))
        for (const J& p : arr(*ps, "pauses")) {
            keys(p, "pauses[]", {"crane", "pos", "duration", "earliest", "latest_end"});
            Pause q;
            if (!get(p, "crane") || !get(p, "pos") || !get(p, "duration")) throw std::runtime_error("pauses: crane, pos and duration are required");
            q.crane = integer(*get(p, "crane"), "pauses.crane");
            q.pos = num(*get(p, "pos"), "pauses.pos");
            q.duration = num(*get(p, "duration"), "pauses.duration");
            if (const J* e = get(p, "earliest")) q.earliest = num(*e, "pauses.earliest");
            if (const J* e = get(p, "latest_end")) q.latestEnd = num(*e, "pauses.latest_end");
            if (q.crane < 0 || q.crane >= in.cranes) throw std::runtime_error("pauses.crane: no such crane");
            if (q.pos < in.minPos[static_cast<size_t>(q.crane)] || q.pos > in.maxPos[static_cast<size_t>(q.crane)])
                throw std::runtime_error("pauses.pos: outside the crane's range");
            o.pauses.push_back(q);
        }
    if (const J* zs = get(root, "zones"))
        for (const J& z : arr(*zs, "zones")) {
            keys(z, "zones[]", {"lo", "hi", "from", "to"});
            Zone q;
            if (!get(z, "lo") || !get(z, "hi") || !get(z, "from") || !get(z, "to")) throw std::runtime_error("zones: lo, hi, from and to are required");
            q.lo = num(*get(z, "lo"), "zones.lo");
            q.hi = num(*get(z, "hi"), "zones.hi");
            q.from = num(*get(z, "from"), "zones.from");
            q.to = num(*get(z, "to"), "zones.to");
            if (!(q.lo < q.hi) || !(q.from < q.to)) throw std::runtime_error("zones: need lo < hi and from < to");
            o.zones.push_back(q);
        }
}

} // namespace

bool loadExtOptions(const std::string& path, const CraneData& in, ExtOptions& o, std::string& error) {
    o = ExtOptions{};
    try {
        J root;
        root.t = J::Obj;
        if (!path.empty() && path != "-") {
            std::ifstream f(path);
            if (!f) { error = "can't read " + path; return false; }
            std::stringstream ss;
            ss << f.rdbuf();
            const std::string text = ss.str();
            Parser p{text};
            root = p.value();
        }
        fill(root, in, o);
    } catch (const std::exception& e) {
        error = path + ": " + e.what();
        return false;
    }
    return true;
}

std::string findExtOptions(const std::string& datPath) {
    std::string stem = datPath;
    const size_t dot = stem.rfind('.');
    const size_t slash = stem.find_last_of("/\\");
    if (dot != std::string::npos && (slash == std::string::npos || dot > slash)) stem = stem.substr(0, dot);
    const std::string p = stem + ".options.json";
    std::ifstream f(p);
    return f ? p : std::string();
}
