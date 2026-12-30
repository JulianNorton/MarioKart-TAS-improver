// Improves drives (polish.py). Many chains side by side: each has its own buttons and changes them a little, again and again; only the clock decides.
// A chain's drive is kept in blocks of 16 frames: the buttons of the block and the kart at its start. There are two copies of both, and a bit that says which
// one is valid: a try writes the other one, and to accept it only turns bits. A thread that is done with a try begins the next one at once, so that nobody
// waits for the longest try of its neighbours; all go on block by block. A try's buttons are worked out block by block while it drives.
// A chain whose drive dies (it falls, or hits a Thwomp) counts as lost, but goes on: the further it comes, the better, until it lives.
#include "drive.h"
#include "left.h"
typedef unsigned long long u64; typedef unsigned int u32;
#define NONE (-1e9f)                            // the lead of a drive that is worth nothing
#define LOST (-1e6f)                            // a drive that dies in frame f has the lead LOST + f
#define LIVES (-1e5f)                           // every lead above this is one of a living drive
#define EDITS 4

struct Mark {                                   // a kart in 80 bytes, and its lead
    int x, y, v, acc; s16 vx, vy, vz, z, slip, turn, steer, skid; u16 way, head, charge, keys, held, tile, inwall, view;
    u8 grip, row, side, touch, pipe, state, mode, air, timer, flags, lap, top; float lead; int began, rel, free_[2];       // rel: how many pieces of the given drive it is ahead
};
struct Point { int x, y; float left; int way; };        // the given drive at every frame
struct Rules { int chains, blocks, window, final, base, size, iters, per, need; float cut, turned, near; };   // a stretch: `window` frames from frame `base` on; final: it goes to the line, to lap counter `need`. per: chains of an island. turned: frames that a degree of another direction than the given drive's costs. near: pixels within which a kart still counts as on the drive
struct Isle {                                   // what an island works on: its given drive is the yardstick
    int yard, given, pieces, open, end_int, row, rows, ahead;   // where its given drive begins in Y and `given`; the frames that may change; the good drives that it may take pieces of; frames that the best drive was ahead when the stretch began
    int other[8], back[4];                      // where the same place is in the other laps of the given drive, and in earlier laps of its own drives, in frames from here (0: none)
    int guest, guests;                          // drives from elsewhere that it may also take pieces of
    float end_part; int free_;
};
struct Head {
    float lead, top, hot, big; int count, ended, root, tail; u32 r, tries, frames, taken;     // count: marks that are known; ended: first frame not driven
    int top_root, free_; u64 pm, mm;            // which copy of the buttons and of the mark is valid
};
struct Edit { int a, b, by; u8 mask, val, src; };       // frames a to b: the buttons in `mask` are those of `by` frames later in src (0 the try so far, 1 a good drive, 2 the given one, 3 none), then ^ val

FN Kart open(const Mark& p, int clock) {
    Kart k; k.x = p.x; k.y = p.y; k.v = p.v; k.acc = p.acc; k.vx = p.vx; k.vy = p.vy; k.vz = p.vz; k.z = p.z; k.slip = p.slip; k.turn = p.turn; k.steer = p.steer; k.skid = p.skid;
    k.way = p.way; k.head = p.head; k.view = p.view; k.charge = p.charge; k.keys = p.keys; k.held = p.held; k.tile = p.tile; k.inwall = p.inwall; k.grip = p.grip; k.row = p.row;
    k.side = p.side; k.touch = p.touch; k.pipe = p.pipe; k.state = p.state; k.mode = p.mode; k.air = p.air; k.timer = p.timer; k.full = p.flags & 1; k.hit = p.flags >> 1 & 1; k.slow = p.flags >> 2 & 1;
    k.lap = p.lap; k.top = p.top; k.dead = 0; k.clock = clock; k.began = p.began; return k;
}
FN Mark shut(const Kart& k, int rel, float lead) {
    Mark p; p.x = k.x; p.y = k.y; p.v = k.v; p.acc = k.acc; p.vx = k.vx; p.vy = k.vy; p.vz = k.vz; p.z = k.z; p.slip = k.slip; p.turn = k.turn; p.steer = k.steer; p.skid = k.skid;
    p.way = k.way; p.head = k.head; p.charge = k.charge; p.keys = k.keys; p.held = k.held; p.tile = k.tile; p.inwall = k.inwall; p.view = k.view; p.grip = k.grip; p.row = k.row;
    p.side = k.side; p.touch = k.touch; p.pipe = k.pipe; p.state = k.state; p.mode = k.mode; p.air = k.air; p.timer = k.timer; p.flags = k.full | k.hit << 1 | k.slow << 2; p.lap = k.lap; p.top = k.top;
    p.lead = lead; p.began = k.began; p.rel = rel; p.free_[0] = p.free_[1] = 0; return p;
}
FN bool same(const Mark& a, const Mark& b) {    // the kart only
    const int *p = (const int*)&a, *q = (const int*)&b; int d = p[16] ^ q[16];
    for (int i = 0; i < 15; i++) d |= p[i] ^ q[i];
    return !d;
}
FN Mark get(const Mark* M, size_t at) { Mark m; for (int i = 0; i < 5; i++) write16((char*)&m + 16 * i, read16((const char*)(M + at) + 16 * i)); return m; }
FN void put(Mark* M, size_t at, const Mark& m) { for (int i = 0; i < 5; i++) write16((char*)(M + at) + 16 * i, read16((const char*)&m + 16 * i)); }
FN int bit(u64 m, int i) { return (int)(m >> i & 1); }
FN void turn_bits(u64& m, int from, int to) { if (to > from) m ^= (to - from >= 64 ? ~0ull : (1ull << (to - from)) - 1) << from; }        // [from, to)
struct Env { const Rules* R; const Isle* I; Mark* M; Word4* P; Word4* TP; const Point* Y; const float* V; const u8* rows; const u8* given; const int* shift; int id; };      // shift: frames that each drive in `rows` is later at the same place
FN size_t spot(const Env& e, int copy, int block) { return ((size_t)(copy * e.R->blocks + block)) * e.R->chains + e.id; }
FN int limit(int i, int lo, int hi) { return i < lo ? lo : i > hi ? hi : i; }

FN float left_of(const Env& e, const Kart& k) { return e.V[left_at(k)]; }
// how many frames earlier than the given drive the kart is at its place, at frame f of the race. rel: pieces it was ahead at the last look
FN float lead_at(const Env& e, const Kart& k, int f, int& rel) {
    const int mid = f + e.I->ahead, least = mid - 30 > 0 ? mid - 30 : 0, most = mid + 45 < e.I->pieces ? mid + 45 : e.I->pieces;
    const float room = e.R->near > 1.f ? e.R->near : 120.f;
    int lo = f + rel - 3, hi = lo + 8; float near = 1e30f, part = 0; int when = -1;
    for (int go = 0; go < 2; go++) {
        if (lo < least) lo = least; if (hi > most) hi = most;
        near = 1e30f; when = -1;
        if (lo < hi) {
            Point a = e.Y[lo]; float px = (k.x - a.x) * (1 / 16384.f), py = (k.y - a.y) * (1 / 16384.f);
            for (int r = lo; r < hi; r++) {
                const Point b = e.Y[r + 1]; const float u = (b.x - a.x) * (1 / 16384.f), v = (b.y - a.y) * (1 / 16384.f), n = u * u + v * v;
                float t = n > 0 ? (px * u + py * v) / n : 0; t = t < 0 ? 0 : t > 1 ? 1 : t;
                const float p = px - t * u, q = py - t * v, d = p * p + q * q;
                if (d < near) { near = d; when = r; part = t; }
                px = (k.x - b.x) * (1 / 16384.f); py = (k.y - b.y) * (1 / 16384.f); a = b;
            }
        }
        if (go || (when > lo && when < hi - 1 && near < room * room)) break;
        lo = least; hi = most;                  // at the edge: everywhere
    }
    if (when < 0 || near > room * room) return NONE;
    rel = when - f;
    const int w = when + (part >= 1);
    return (float)(when - f) + part - .01f * sqrtf(near) - e.R->turned * abs((int)(s16)(k.way - e.Y[w].way)) * (1 / 182.f) + left_of(e, k) - e.Y[w].left;
}
FN float finish(const Env& e, int y, const Kart& k, int f) {      // the lead of a kart that crossed the end line in frame f of the race; y: before it
    const float t = (float)(y - (W.line << 16)) / (float)(y - k.y); return (float)(e.I->end_int - f) + (e.I->end_part - t);
}
FN int own(const Env& e, const Head& h, int f) {          // the chain's button of frame f of the stretch
    const Rules& R = *e.R;
    if (f >= R.window) return e.rows[(size_t)h.root * R.size + limit(R.base + f + h.tail, 0, R.size - 1)];
    if (f < 0) return e.rows[(size_t)h.root * R.size + limit(R.base + f, 0, R.size - 1)];
    const u32* w = (const u32*)(e.P + spot(e, bit(h.pm, f >> 4), f >> 4));
    return w[f >> 2 & 3] >> (8 * (f & 3)) & 255;
}
FN int tried(const Env& e, const Head& h, const Edit* E, int n, int row, int f) {        // the button of the try
    int out = 0, got = -1, at = -99999;
    for (int g = 0; g < 3; g++) {
        const int m = g == 0 ? 12 : g == 1 ? 48 : 0xC3; int pos = f, x = 0, v = -1;
        for (int i = n - 1; i >= 0 && v < 0; i--) {
            const Edit& d = E[i];
            if (pos < d.a || pos >= d.b) continue;
            x ^= d.val & m;
            if (!(d.mask & m)) continue;
            if (d.src == 0) pos += d.by;
            else if (d.src == 3) v = 0;
            else v = (d.src == 1 ? e.rows + (size_t)row * e.R->size : e.given)[limit(e.R->base + pos + d.by, 0, e.R->size - 1)];
        }
        if (v < 0) { if (pos != at) { got = own(e, h, pos); at = pos; } v = got; }
        out |= (v ^ x) & m;
    }
    return out;
}
FN u32 rnd(u32& r) { r = r * 747796405u + 2891336453u; u32 w = ((r >> ((r >> 28) + 4)) ^ r) * 277803737u; return w >> 22 ^ w; }
FN int pick(u32& r, int n) { return n < 2 ? (rnd(r), 0) : (int)((u64)rnd(r) * (u32)n >> 32); }

// makes up a change. low, high: the frames that it can touch. False: nothing
FN bool change(const Env& e, const Head& h, u32& r, Edit* E, int& n, int& row, int& low, int& high) {
    const Rules& R = *e.R; const int size = R.window, open = e.I->open, ahead = e.I->ahead; const bool lost = h.lead < LIVES;
    TABLE u8 kinds[28] = {0, 0, 1, 1, 2, 2, 3, 3, 3, 4, 5, 5, 6, 6, 6, 7, 7, 8, 8, 8, 9, 10, 10, 11, 11, 12, 13, 13};
    TABLE u8 groups[4] = {12, 12, 48, 3}, gases[4] = {1, 1, 1, 0}, steers[3] = {0, 4, 8}, shoulders[5] = {0, 0, 16, 32, 48}, single[6] = {1, 2, 16, 32, 16, 32};
    n = 0; low = size; high = 0; row = e.I->guests && pick(r, 3) == 0 ? e.I->guest + pick(r, e.I->guests) : e.I->row + pick(r, e.I->rows); const int moved = e.shift[row];
    const bool late = R.final && (rnd(r) & 1); int at = late ? open * 2 / 3 + pick(r, open / 3) : pick(r, open);
    if (lost && pick(r, 4)) at = limit(h.ended - 1 - pick(r, 70), 0, open - 1);         // most of its changes shortly before the place where it dies
    const int edits = 1 + (pick(r, 3) == 0) + (pick(r, 6) == 0); const bool big = (rnd(r) >> 8) * (1 / 16777216.f) < h.big;
    const int lead = lost ? ahead : (int)floorf((h.lead < ahead - 5 ? ahead - 5.f : h.lead > ahead + 20 ? ahead + 20.f : h.lead) + .5f);
    for (int i = 0; i < edits && n < EDITS; i++) {
        if (i) at = limit(at + pick(r, 41) - 20, 0, open - 1);
        int kind = kinds[pick(r, 28)]; if (big && i == 0) kind = 20 + pick(r, 6);
        const int len = 1 + pick(r, rnd(r) & 1 ? 4 : 16); Edit d; d.a = at; d.b = at + len; d.by = 0; d.mask = 255; d.val = 0; d.src = 3;
        if (kind <= 1 || kind == 10) {          // the next change (of a group) of buttons comes earlier or later
            const int g = kind == 10 ? groups[pick(r, 4)] : 255, by = 1 + pick(r, 3); const bool later = kind == 10 ? rnd(r) & 1 : kind == 1;
            int was = tried(e, h, E, n, row, at) & g, now = was, j = at + 1; const int upto = at + 32 < open ? at + 32 : open;
            for (; j < upto; j++) { now = tried(e, h, E, n, row, j) & g; if (now != was) break; }
            if (now == was || j >= upto) continue;
            d.mask = g; if (later) { d.a = j; d.b = j + by; d.val = was; } else { d.a = j - by > 0 ? j - by : 0; d.b = j; d.val = now; }
        } else if (kind == 2) d.val = gases[pick(r, 4)] | steers[pick(r, 3)] | shoulders[pick(r, 5)];       // new buttons
        else if (kind == 3) { d.mask = 12; d.val = steers[pick(r, 3)]; }                                   // other steering only
        else if (kind == 4) { d.mask = 0; d.val = single[pick(r, 6)]; }                                    // one button more or less
        else if (kind == 5 || kind == 6 || kind == 12) {        // frames less or more: everything after it moves, up to a place further on or to the end
            const int by = kind == 12 ? 2 + pick(r, 2) : 1; const bool less = kind == 12 ? rnd(r) & 1 : kind == 5;
            d.src = 0; d.b = rnd(r) & 1 ? size : at + 10 + pick(r, 120); if (less) d.by = by; else { d.by = -by; d.a = at + by; }
        } else if (kind == 7) { d.src = 1; d.by = moved; d.b = at + 5 + pick(r, 80); }                                    // buttons of another good drive
        else if (kind == 8) {                   // one group of buttons comes earlier or later than the rest, over a stretch
            const int by = 1 + pick(r, 3), to = pick(r, 4) == 0 ? size : at + 5 + pick(r, 120); d.mask = groups[pick(r, 4)]; d.src = 0;
            if (rnd(r) & 1) { d.by = by; d.b = to - by; } else { d.by = -by; d.a = at + by; d.b = to; }
        } else if (kind == 9) {                 // two neighbouring runs of equal buttons change places
            if (n + 2 > EDITS) continue;
            const int p = tried(e, h, E, n, row, at); int a = at, b = at + 1; while (a > 0 && a > at - 20 && tried(e, h, E, n, row, a - 1) == p) a--;
            while (b < open && b < at + 20 && tried(e, h, E, n, row, b) == p) b++;
            const int q = tried(e, h, E, n, row, b); if (q == p) continue;
            int z = b + 1; while (z < size && z < b + 20 && tried(e, h, E, n, row, z) == q) z++;
            d.a = a; d.b = a + z - b; d.val = q; E[n++] = d; low = a < low ? a : low;
            d.a = a + z - b; d.b = z; d.val = p;
        } else if (kind == 11) {                // what a drive did at the same place in another lap, up to four frames off
            const int far = 5 + pick(r, rnd(r) & 3 ? 80 : 200), off = pick(r, 9) - 4;
            if (rnd(r) & 1) { const int o = e.I->back[pick(r, 4)]; if (!o) continue; d.src = 1; row = h.root; d.by = off - o; }
            else { const int o = e.I->other[pick(r, 8)]; if (!o) continue; d.src = 2; d.by = off + o + lead - ahead; }
            d.b = at + far; if (R.base + at + d.by < 0 || R.base + at + d.by >= R.size) continue;
        } else if (kind == 13) {                // the given buttons again, moved by about the lead
            d.src = 2; d.by = lead + pick(r, 3) - 1; d.b = rnd(r) & 1 ? size : at + 10 + pick(r, 150);
        }
        // the bigger ones
        else if (kind == 20) { d.val = gases[pick(r, 4)] | steers[pick(r, 3)] | shoulders[pick(r, 5)]; d.b = at + 10 + pick(r, 51); }                     // a long run of the same buttons
        else if (kind == 21) { const int by = 3 + pick(r, 10); d.src = 0; d.b = size; if (rnd(r) & 1) d.by = by; else { d.by = -by; d.a = at + by; } }        // all that comes, much earlier or later
        else if (kind == 22) { d.src = 1; d.by = moved + pick(r, 9) - 4; d.b = at + 20 + pick(r, 200); }                                                       // a long piece of another good drive, moved
        else if (kind == 23) { d.src = 1; d.by = moved + pick(r, 9) - 4; d.b = size; }                                                                         // all of its rest
        else if (kind == 24) { d.mask = 12; d.val = steers[pick(r, 3)]; d.b = at + 8 + pick(r, 40); }                                                    // steering held long
        else if (kind == 25) { d.mask = 48; d.val = shoulders[pick(r, 5)]; d.b = at + 8 + pick(r, 60); }                                                 // a shoulder button held long, or none
        if (d.b > size) d.b = size; if (d.a >= d.b) continue;
        E[n++] = d; low = d.a < low ? d.a : low; high = d.b > high ? d.b : high;
    }
    return n > 0 && low < open;
}
FN Word4 words(const Env& e, const Head& h, const Edit* E, int n, int row, int at) {     // the try's buttons of a block
    u32 w[4];
    for (int i = 0; i < 4; i++) { w[i] = 0; for (int j = 0; j < 4; j++) w[i] |= (u32)tried(e, h, E, n, row, at + 4 * i + j) << (8 * j); }
    return word4(w[0], w[1], w[2], w[3]);
}
FN bool equal(Word4 a, Word4 b) { return !((a.x ^ b.x) | (a.y ^ b.y) | (a.z ^ b.z) | (a.w ^ b.w)); }
FN void keep_top(const Env& e, Head& h) {       // the best drive of this chain, before it changes for the worse
    if (h.lead <= h.top + 1e-5f) return;
    h.top = h.lead; h.top_root = h.root;     // a copy of another chain can have another root
    for (int b = 0; b < e.R->blocks; b++) e.TP[(size_t)b * e.R->chains + e.id] = e.P[spot(e, bit(h.pm, b), b)];
}
#define ENV Env e; e.R = &R; e.id = THREAD_ID; if (e.id >= R.chains) return; const Isle I = isles[e.id / R.per]; e.I = &I; e.M = M; e.P = P; e.TP = TP; e.Y = Y + I.yard; e.V = V; e.rows = rows; e.given = given + I.given; e.shift = shift;
#define ARGS const Rules* rules, const Isle* isles, Head* H, Mark* M, Word4* P, Word4* TP, const Point* Y, const float* V, const u8* rows, const u8* given, const int* shift

KERNEL polish(ARGS) {
    const Rules R = *rules; ENV
    Head h = H[e.id]; if (h.lead < NONE / 2) return;
    Edit E[EDITS]; int n = 0, row = 0, low = 0, high = 0, f = 0, first = 0, rel = 0; bool need = true, inside = false; Kart k; float least = 0, floor_ = 0; u32 r = h.r;
    int y = 0;
    for (int it = 0; it < R.iters; it++) {
        Word4 old, now; bool ready = false;
        for (int go = 0; go < 4; go++) {        // a new try, up to the first block that is different
            if (need) {
                if (!change(e, h, r, E, n, row, low, high)) continue;
                need = false; inside = false; f = low & ~15;
                if (f >= h.ended) { need = true; continue; }
            }
            old = e.P[spot(e, bit(h.pm, f >> 4), f >> 4)];
            now = f < high && f + 16 > low ? words(e, h, E, n, row, f) : old;
            if (inside) { ready = true; break; }
            if (!equal(old, now)) {
                first = f >> 4; const Mark m = get(e.M, spot(e, bit(h.mm, first), first)); k = open(m, R.base + f); rel = m.rel; inside = true;
                const float u = ((rnd(r) >> 8) + 1) * (1 / 16777216.f), warm = h.hot * log(u); least = h.lead + warm; floor_ = R.cut > 0 && h.lead > LIVES ? R.cut - warm : 1e18f; h.tries++;
                ready = true; break;
            }
            f += 16; if (f >= high || f >= h.ended || f >= R.window || f >= ((e.I->open + 15) & ~15)) need = true;
        }
        if (!ready) continue;
        const int b = f >> 4; e.P[spot(e, !bit(h.pm, b), b)] = now;
        float res = 0; bool over = false; int ended = 0; const float most = (float)(e.I->end_int - R.base) + e.I->end_part - least;
        for (int i = 0; i < 16; i++) {
            y = k.y;
            const u32 w = i < 8 ? (i < 4 ? now.x : now.y) : i < 12 ? now.z : now.w;
            step(W, k, w >> (8 * (i & 3)) & 255);
            if (k.dead) { over = true; ended = f + i + 1; res = LOST + (f + i); h.frames += i + 1; break; }
            if (k.lap >= R.need) { over = true; ended = f + i + 1; res = finish(e, y, k, R.base + f + i); h.frames += i + 1; break; }
        }
        int back = 0x7fffffff;
        if (!over) {
            h.frames += 16; f += 16; const int j = f >> 4;
            const float l = R.final && (float)f > most ? NONE : lead_at(e, k, R.base + f, rel);
            if (f >= R.window) { over = true; ended = R.window; res = R.final ? NONE : l; }
            else {
                const Mark m = shut(k, rel, l); bool known = j < h.count; Mark o;
                if (known) o = get(e.M, spot(e, bit(h.mm, j), j));
                if (known && f >= high && same(m, o)) { over = true; back = j; res = h.lead; }
                else if (R.final && (float)f > most) { over = true; res = NONE; }
                else if (known && j > first + 1 && l < o.lead - floor_) { over = true; res = NONE; }
                else put(e.M, spot(e, !bit(h.mm, j), j), m);
            }
        }
        if (!over) continue;
        need = true;
        if (res < least || res < NONE / 2) continue;
        if (res < h.lead) keep_top(e, h);
        if (back == 0x7fffffff) { turn_bits(h.pm, first, b + 1); turn_bits(h.mm, first + 1, b + 1); h.count = b + 1; h.ended = ended; }
        else { turn_bits(h.pm, first, back); turn_bits(h.mm, first + 1, back); }
        h.lead = res; h.taken++;
    }
    h.r = r; H[e.id] = h;
}

// drives the chain's buttons from the first mark and writes everything anew. test: only compares, and gives 1 if something is different
FN int whole(const Env& e, Head& h, bool test) {
    const Rules& R = *e.R; const Mark m0 = get(e.M, spot(e, bit(h.mm, 0), 0)); Kart k = open(m0, R.base); int rel = m0.rel, wrong = 0, count = 1, ended = 0x7fffffff; float lead = NONE;
    for (int f = 0; f < 16 * R.blocks; f++) {          // whole blocks, as polish() does
        const int y = k.y;
        step(W, k, own(e, h, f)); if (k.dead) { lead = LOST + f; ended = f + 1; break; }
        if (k.lap >= R.need) { lead = finish(e, y, k, R.base + f); ended = f + 1; break; }
        if ((f + 1) % 16) continue;
        const float l = lead_at(e, k, R.base + f + 1, rel); const int j = (f + 1) >> 4;
        if (f + 1 >= R.window) { if (!R.final) { lead = l; ended = R.window; } break; }
        const Mark m = shut(k, rel, l); count = j + 1;
        if (test) { const Mark o = get(e.M, spot(e, bit(h.mm, j), j)); if (!same(o, m)) wrong |= 1; if (!(fabsf(o.lead - m.lead) < 1e-4f)) wrong |= 2; } else put(e.M, spot(e, bit(h.mm, j), j), m);
    }
    if (test) { if (!(fabsf(lead - h.lead) < 1e-4f)) wrong |= 4; if (count != h.count) wrong |= 8; if (ended != h.ended) wrong |= 16; return wrong; }
    h.lead = lead; h.count = count; h.ended = ended; return 0;
}
// a chain begins with a row of `rows`, from frame `cuts` of the stretch on moved by `tail`. same: the chain that already has these buttons, or this one
KERNEL begin(ARGS, const Mark* starts, const int* cuts, const int* same) {
    const Rules R = *rules; ENV
    if (same[e.id] != e.id) return;
    Head h = H[e.id]; h.pm = h.mm = 0;
    put(M, spot(e, 0, 0), get(starts, h.root)); const u8* mine = rows + (size_t)h.root * R.size;
    for (int b = 0; b < R.blocks; b++) {
        u32 w[4]; for (int i = 0; i < 4; i++) { w[i] = 0; for (int j = 0; j < 4; j++) { const int f = 16 * b + 4 * i + j; w[i] |= (u32)(f < cuts[e.id] ? mine[limit(R.base + f, 0, R.size - 1)] : mine[limit(R.base + f + h.tail, 0, R.size - 1)]) << (8 * j); } }
        P[spot(e, 0, b)] = word4(w[0], w[1], w[2], w[3]);
    }
    h.top = NONE; h.top_root = h.root; h.tries = h.frames = h.taken = 0;
    whole(e, h, false); H[e.id] = h;
}
KERNEL prove(ARGS, int* wrong) { const Rules R = *rules; ENV Head h = H[e.id]; wrong[e.id] = h.lead < NONE / 2 ? 0 : whole(e, h, true); }
KERNEL settle(ARGS) { const Rules R = *rules; ENV Head h = H[e.id]; if (h.lead < NONE / 2) return; keep_top(e, h); H[e.id] = h; }
// chain e.id becomes a copy of chain from[e.id], if that is another one
KERNEL copy(ARGS, const int* from) {
    const Rules R = *rules; ENV const int o = from[e.id]; if (o == e.id || o < 0) return;
    Head h = H[e.id]; const Head s = H[o]; if (h.lead > NONE / 2) keep_top(e, h);
    Env q = e; q.id = o;
    for (int b = 0; b < R.blocks; b++) { P[spot(e, bit(s.pm, b), b)] = P[spot(q, bit(s.pm, b), b)]; if (b < s.count) put(M, spot(e, bit(s.mm, b), b), get(M, spot(q, bit(s.mm, b), b))); }
    h.lead = s.lead; h.count = s.count; h.ended = s.ended; h.root = s.root; h.tail = s.tail; h.pm = s.pm; h.mm = s.mm;
    H[e.id] = h;
}
// the same as copy, for a chain that has not driven yet: it takes the whole drive, including the best one, and keeps its own random numbers
KERNEL clone(ARGS, const int* from) {
    const Rules R = *rules; ENV const int o = from[e.id]; if (o == e.id || o < 0) return;
    Head h = H[e.id]; const Head s = H[o]; Env q = e; q.id = o;
    for (int b = 0; b < R.blocks; b++) { P[spot(e, bit(s.pm, b), b)] = P[spot(q, bit(s.pm, b), b)]; if (b < s.count) put(M, spot(e, bit(s.mm, b), b), get(M, spot(q, bit(s.mm, b), b))); }
    h.lead = s.lead; h.top = s.top; h.count = s.count; h.ended = s.ended; h.root = s.root; h.tail = s.tail; h.top_root = s.top_root; h.pm = s.pm; h.mm = s.mm;
    H[e.id] = h;
}
// the kart of a chain's best drive (TP) after `frames` frames of the stretch
KERNEL advance(ARGS, const Mark* starts, int frames, const int* who, int count, Mark* to, u8* fine) {
    const int at = THREAD_ID; if (at >= count) return;
    const Rules R = *rules; const int id = who[at]; const Isle I = isles[id / R.per];
    const Head h = H[id]; Kart k = open(get(starts, h.top_root), R.base);
    for (int f = 0; f < frames && !k.dead; f++) step(W, k, ((const u32*)(TP + (size_t)(f >> 4) * R.chains + id))[f >> 2 & 3] >> (8 * (f & 3)) & 255);
    fine[at] = !k.dead; put(to, at, shut(k, I.ahead, 0));
}

// where the kart is in every fourth frame of the best drives of the given chains, in quarters of a pixel: for the picture
KERNEL lines(ARGS, const Mark* starts, const int* who, int count, int points, u16* out) {
    const unsigned at = THREAD_ID; if (at >= (unsigned)count) return;
    const Rules R = *rules; const int id = who[at]; const Head h = H[id]; Kart k = open(get(starts, h.top_root), R.base);
    for (int f = 0; f < 4 * points; f++) {
        if (f % 4 == 0) { out[2 * (at * points + f / 4)] = (u16)((unsigned)k.x >> 14); out[2 * (at * points + f / 4) + 1] = (u16)((unsigned)k.y >> 14); }
        if (!k.dead && f < R.window) step(W, k, ((const u32*)(TP + (size_t)(f >> 4) * R.chains + id))[f >> 2 & 3] >> (8 * (f & 3)) & 255);
    }
}
