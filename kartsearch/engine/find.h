// A first run on a map that nobody has driven yet (find.py): many karts side by side; after every few frames the best kart of each small cell goes on.
// What a kart is worth is only time: the frames that it still needs to the line at a normal pace, less what its speed, boost and charge will save.
#include "port.h"
#include "kart.h"
#include "left.h"
using namespace kart; typedef unsigned long long u64;
FIXED World W;
FIXED u8 PADS[32];               // the button rows that are tried
ROOM float FIELD[256 * 256];      // pixels to the line, from field.py
ROOM float LEFT[286 * 96 * 71];   // frames that speed, boost and charge will save, from worth.py
#define THREAD const unsigned id = THREAD_ID; if (id >= (unsigned)count) return
#define NEVER 1e9f

struct Plan { int pads, hold, frame, last; float lap, pace, fear, noise; int seed; };    // button rows, frames that each is held, frame of the race, lap counter that ends it, pixels of a lap, pixels in a frame, frames by which cells are judged wrongly at random

FN int ground_at(int x, int y) { return ((unsigned)x >> 16) < 1024 && ((unsigned)y >> 16) < 1024 ? W.ground[((unsigned)y >> 19) * 128 + ((unsigned)x >> 19)] : W.off_ground; }
FN bool falls(int g) { return g < 0x40; }
BIG_FN float way_left(const Kart& k, const Plan& p) {
    const float x = (unsigned)k.x / 262144.f - .5f, y = (unsigned)k.y / 262144.f - .5f; const int a = (int)floorf(x), b = (int)floorf(y); if (a < 0 || b < 0 || a > 254 || b > 254) return NEVER;
    const float f = x - a, g = y - b; float s = 0, w = 0, least = NEVER;
    for (int i = 0; i < 4; i++) { const float d = FIELD[(b + (i >> 1)) * 256 + a + (i & 1)], u = ((i & 1) ? f : 1 - f) * ((i >> 1) ? g : 1 - g); if (d < 1e8f) { s += d * u; w += u; if (d < least) least = d; } }
    if (w < .05f) return NEVER;
    const float d = s / w; return (d - least > 40 ? least : d) + p.lap * (p.last - 1 - k.lap);
}
BIG_FN float worth(const Kart& k, const Plan& p) {
    const float d = way_left(k, p); if (d > 1e8f) return -NEVER;
    float fear = 0;                     // where will it be soon, if it just goes on?
    if (k.air) {
        int n = 0, z = k.z, vz = k.vz; while (z >= 0 && n < 40) { vz -= 0x1A; z += vz; n++; }
        if (falls(ground_at(k.x + k.vx * 256 * (n + 1), k.y + k.vy * 256 * (n + 1)))) fear = 5;
    } else for (int n = 8; n <= 24; n += 8) if (falls(ground_at(k.x + k.vx * 256 * n, k.y + k.vy * 256 * n))) fear += 1;
    return -d / p.pace + LEFT[left_at(k)] - p.fear * fear;
}
BIG_FN u64 cell(const Kart& k) {
    const int v = k.v >> 16;
    const u64 q[] = {(unsigned)k.x >> 19, (unsigned)k.y >> 19, (u64)k.way >> 11, (u64)((k.slip + 32768) >> 12), (u64)v >> 6, (u64)(k.charge > 128 ? 5 : k.charge >> 5), (u64)(k.state == 0 ? 0 : k.state == 2 ? 1 : k.state == 0x12 ? 2 : 3),
                     (u64)(k.air ? 1 + ((k.vz + 0x100) >> 7) : 0), (u64)((k.steer + 32768) >> 10), (u64)k.lap};
    u64 h = 1469598103934665603ull; for (u64 v : q) { h ^= v + 0x9E3779B97F4A7C15ull + (h << 6) + (h >> 2); h *= 1099511628211ull; } return h;
}

// every kart with every button row. value: what it is worth then (-1e9: lost); key: its cell; done: the exact frame in which it finished, else 1e9
KERNEL grow(int count, const Plan* plan, const Kart* from, float* value, u64* key, float* done) {
    THREAD; const Plan p = *plan; Kart k = from[id / p.pads]; const int pad = PADS[id % p.pads]; value[id] = -NEVER; key[id] = ~0ull; done[id] = NEVER;
    for (int j = 0; j < p.hold; j++) {
        const int by = k.y; step(W, k, pad); if (k.dead || k.state == 0x16) return;
        if (k.lap >= p.last) { done[id] = p.frame + j + (by - (W.line << 16)) / (float)(by - k.y); return; }
        if (k.lap < 127) return;
    }
    value[id] = worth(k, p); if (value[id] == -NEVER) return;
    key[id] = cell(k); u64 h = (key[id] ^ (u64)(unsigned)(p.seed + p.frame) * 0x9E3779B97F4A7C15ull) * 0xBF58476D1CE4E5B9ull; value[id] += p.noise * ((h >> 40) * (1 / 16777216.f) - .5f);
}

// A stable sort by cell puts each cell in one run of adjacent children. Only the first thread of that run scans its scores.
KERNEL cell_winners(int count, const u64* key, const int* child, const float* value, int* winners) {
    THREAD;
    const u64 cell = key[id];
    if (id && key[id - 1] == cell) { winners[id] = -1; return; }
    int winner = child[id];
    float best = value[winner];
    for (unsigned i = id + 1; i < (unsigned)count && key[i] == cell; i++) {
        const int candidate = child[i];
        const float score = value[candidate];
        if (score > best) { best = score; winner = candidate; }
    }
    winners[id] = winner;
}

KERNEL keep(int count, int hold, const Kart* from, const int* who, const u8* what, Kart* to) {
    THREAD; Kart k = from[who[id]]; for (int j = 0; j < hold; j++) step(W, k, what[id]); to[id] = k;
}
