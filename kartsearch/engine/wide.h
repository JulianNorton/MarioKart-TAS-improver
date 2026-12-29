// A wide search along a known drive (wide.py): very many karts side by side. After every few frames only the one that is furthest ahead stays of those that are all but the same.
// The known drive is the yardstick: a kart is worth the frames by which it is ahead of that drive at the same place, and what its speed, boost and charge will save.
#include "port.h"
#include "kart.h"
#include "left.h"
using namespace kart; typedef unsigned long long u64; typedef unsigned int u32;
FIXED World W;
FIXED u8 PADS[32];                      // the button rows that are tried
ROOM float LEFT[286 * 96 * 71];         // frames that speed, boost and charge will save, from worth.py
#define WORST (-1e9f)

struct Point { int x, y, way; float left; };            // the known drive at every frame
struct Plan {
    int pads, guides, hold, frame, last, pieces, size, fades;    // button rows; drives whose buttons are tried too; frames that a row is held; frame of the race; the lap counter that ends it; pieces of the known drive; length of a row of guides; frame from which on a boost counts less and less, because the race ends
    float side, way, slip, v, charge, steer;            // the size of a cell
    float far, turned, noise, best; int end; u32 mask; float off[6];     // frames that a pixel beside the known drive costs, and a degree of direction; frames by which cells are judged wrongly at random; the best lead of the step before; where the cells begin, new for every step
};
struct Go { Kart k; int rel; };         // rel: how many pieces of the known drive the kart is ahead

FN float lead_at(const Point* Y, const Plan& p, const Kart& k, int f, int& rel, float& side, float& turned) {
    int lo = f + rel - 3, hi = lo + 9; float near = 1e30f, part = 0; int when = -1;
    for (int go = 0; go < 2; go++) {
        if (lo < 0) lo = 0; if (hi > p.pieces) hi = p.pieces;
        near = 1e30f; when = -1;
        if (lo < hi) {
            Point a = Y[lo]; float px = (k.x - a.x) * (1 / 65536.f), py = (k.y - a.y) * (1 / 65536.f);
            for (int r = lo; r < hi; r++) {
                const Point b = Y[r + 1]; const float u = (b.x - a.x) * (1 / 65536.f), v = (b.y - a.y) * (1 / 65536.f), n = u * u + v * v;
                float t = n > 0 ? (px * u + py * v) / n : 0; t = t < 0 ? 0 : t > 1 ? 1 : t;
                const float q = px - t * u, w = py - t * v, d = q * q + w * w;
                if (d < near) { near = d; when = r; part = t; side = u * py - v * px < 0 ? -1.f : 1.f; }
                px = (k.x - b.x) * (1 / 65536.f); py = (k.y - b.y) * (1 / 65536.f); a = b;
            }
        }
        if (go || (when > lo && when < hi - 1 && near < 900.f)) break;
        lo = f + rel - 40; hi = f + rel + 41;           // at the edge: further around
    }
    if (when < 0 || near > 3600.f) return WORST;        // more than 60 pixels beside it
    rel = when - f + (part >= .5f); near = sqrtf(near); side *= near;
    const Point& o = Y[when + (part >= .5f)]; turned = (float)(s16)(k.way - o.way);
    return (float)(when - f) + part - o.left;
}
FN float worth(const Point* Y, const Plan& p, const Kart& k, int f, int& rel, float& side, float& turned) {
    const float l = lead_at(Y, p, k, f, rel, side, turned); if (l == WORST) return WORST;
    const int rest = p.end - f - rel; const float counts = rest >= p.fades ? 1.f : rest <= 0 ? 0.f : (float)rest / p.fades;
    return l + counts * LEFT[left_at(k)] - p.far * fabsf(side) - p.turned * fabsf(turned) * (1 / 182.f);
}
FN u64 mix(u64 h, int v) { h ^= (u64)(u32)v + 0x9E3779B97F4A7C15ull + (h << 6) + (h >> 2); return h * 1099511628211ull; }
FN int cut(float v, float size, float off) { return (int)floorf(v / size + off); }
FN u64 cell(const Plan& p, const Kart& k, float side, float turned) {
    u64 h = 1469598103934665603ull; const int kind = k.state == 0 ? 0 : k.state == 2 ? 1 : k.state == 0x12 ? 2 + (k.timer >> 2) : k.state == 0x1C ? 60 : 61;
    h = mix(h, cut(side, p.side, p.off[0])); h = mix(h, cut(turned, p.way, p.off[1])); h = mix(h, cut((float)k.slip, p.slip, p.off[2])); h = mix(h, cut((k.v >> 8) * (1 / 256.f), p.v, p.off[3])); h = mix(h, cut((float)(k.charge > 128 ? 128 : k.charge), p.charge, p.off[4]));
    h = mix(h, cut((float)k.steer, p.steer, p.off[5])); h = mix(h, kind | k.full << 8 | k.slow << 9 | (k.air ? 1 + ((k.vz + 0x100) >> 5) : 0) << 10); h = mix(h, k.lap);
    return h * 0xBF58476D1CE4E5B9ull ^ (h >> 29);
}
FN int button(const Plan& p, const u8* guides, const int* shift, int what, int f, int rel) {     // of row `what`: the first ones are fixed, the others do what a known drive did at this place
    if (what < p.pads) return PADS[what];
    const int g = what - p.pads; int at = f + rel + shift[g]; at = at < 0 ? 0 : at >= p.size ? p.size - 1 : at; return guides[(size_t)g * p.size + at];
}

// every kart with every button row; each cell keeps the best: table[cell] = worth << 32 | number of the try. done: the earliest finish, in 1/1024 frames << 32 | number of the try
KERNEL grow(int count, const Plan* plan, const Go* from, const Point* Y, const u8* guides, const int* shift, u64* table, u64* done) {
    const u32 id = THREAD_ID; if (id >= (u32)count) return; const Plan p = *plan; const int all = p.pads + p.guides; Go g = from[id / all]; const int what = id % all;
    for (int j = 0; j < p.hold; j++) {
        const int by = g.k.y; step(W, g.k, button(p, guides, shift, what, p.frame + j, g.rel)); if (g.k.dead || g.k.state == 0x16) return;
        if (g.k.lap >= p.last) { const float t = p.frame + j + (by - (W.line << 16)) / (float)(by - g.k.y); ATOMIC_MIN64(done, (u64)(u32)(t * 1024) << 32 | id); return; }
    }
    float side = 0, turned = 0, v = worth(Y, p, g.k, p.frame + p.hold, g.rel, side, turned); if (v < p.best - 40) return;
    const u64 h = cell(p, g.k, side, turned);
    v += p.noise * ((h >> 40) * (1 / 16777216.f) - .5f);
    ATOMIC_MAX64(table + (h & p.mask), (u64)(u32)((v + 1000) * 1024) << 32 | id);
}
// how many cells have a kart of each worth (bins of 1/16 frame)
KERNEL sorted(int count, const u64* table, u32* bins) { const u32 id = THREAD_ID; if (id >= (u32)count) return; const u64 t = table[id]; if (t) ATOMIC_ADD(bins + ((u32)(t >> 32) >> 6 & 0x7FFF), 1u); }
// the numbers of the tries that go on: those of at least this worth
KERNEL take(int count, const u64* table, u32 least, u32 room, u32* n, u32* out) {
    const u32 id = THREAD_ID; if (id >= (u32)count) return; const u64 t = table[id]; if (!t || ((u32)(t >> 32) >> 6) < least) return;
    const u32 at = ATOMIC_ADD(n, 1u); if (at < room) out[at] = (u32)t;
}
KERNEL keep(int count, const Plan* plan, const Go* from, const Point* Y, const u8* guides, const int* shift, const u32* who, Go* to, float* value, u8* pressed) {
    const u32 id = THREAD_ID; if (id >= (u32)count) return; const Plan p = *plan; const int all = p.pads + p.guides; Go g = from[who[id] / all]; const int what = who[id] % all;
    for (int j = 0; j < p.hold; j++) { const int b = button(p, guides, shift, what, p.frame + j, g.rel); pressed[(size_t)id * p.hold + j] = b; step(W, g.k, b); }
    float side = 0, turned = 0; value[id] = worth(Y, p, g.k, p.frame + p.hold, g.rel, side, turned); to[id] = g;
}
