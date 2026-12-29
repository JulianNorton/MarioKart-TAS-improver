// How far it is to the finish line, for every square of 4 pixels of a map (field.py). A step goes over ground that holds a kart, or as a hop over anything but a wall.
// Only the game's own rule for counting laps is used: the counter goes up when the kart crosses the line upwards in the marked area, and down the other way.
#include "port.h"
#include "kart.h"
using namespace kart;
FIXED World W;
#define SIDE 256
#define FAR 1e9f
#define THREAD const unsigned id = THREAD_ID; if (id >= SIDE * SIDE) return

FN int ground(int x, int y) { return W.ground[(y >> 1) * 128 + (x >> 1)]; }
FN bool marked(int x, int y) { return W.zone[(y >> 2) * 64 + (x >> 2)] & 0x80; }
FN bool wall(int g) { return g & 0x80; }
FN bool holds(int g, int least) { return !wall(g) && g >= least && (g & 0xF0) != 0x20; }       // 0x20 to 0x2F: the kart falls

// what lies on the straight way from one square to another. 0: ground all the way, 1: at least one square that does not hold a kart, 2: a wall, or over the line where laps count
BIG_FN int between(int x, int y, int u, int v, int least) {
    const int line = W.line >> 2, dx = u - x, dy = v - y, n = max(abs(dx), abs(dy)); int out = 0, px = x, py = y;
    for (int i = 1; i <= n; i++) {
        const int a = x + (int)floorf(dx * (float)i / n + .5f), b = y + (int)floorf(dy * (float)i / n + .5f), g = ground(a, b);
        if (wall(g)) return 2;
        if ((py < line) != (b < line) && (marked(px, py) || marked(a, b))) return 2;
        if (!holds(g, least)) out = 1;
        px = a; py = b;
    }
    return out;
}

// one round: from every square to the best of its neighbours. least: ground from this number on holds a kart. reach: squares that a hop goes; hop: what it costs besides its length.
// all: also for squares over nothing, for karts in the air
KERNEL relax(const float* from, float* to, int least, int reach, float hop, int all, int* changed) {
    THREAD; const int x = id % SIDE, y = id / SIDE, line = W.line >> 2; const bool safe = holds(ground(x, y), least); const float old = from[id]; float best = old; to[id] = old;
    if (y == line && safe && marked(x, y)) { to[id] = 0; if (old != 0) *changed = 1; return; }
    if (!safe && (!all || wall(ground(x, y)))) return;
    if (safe) for (int b = -3; b <= 3; b++) for (int a = -3; a <= 3; a++) {
        const int u = x + a, v = y + b; if ((!a && !b) || u < 0 || v < 0 || u >= SIDE || v >= SIDE || !holds(ground(u, v), least)) continue;
        const float d = from[v * SIDE + u] + 4 * sqrtf((float)(a * a + b * b)); if (d < best - .01f && !between(x, y, u, v, least)) best = d;
    }
    for (int b = -reach; b <= reach; b++) for (int a = -reach; a <= reach; a++) {
        const int u = x + a, v = y + b; if (a * a + b * b > reach * reach || u < 0 || v < 0 || u >= SIDE || v >= SIDE || !holds(ground(u, v), least)) continue;
        const float d = from[v * SIDE + u] + 4 * sqrtf((float)(a * a + b * b)) + (safe ? hop : 0); if (d < best - .01f && between(x, y, u, v, least) < 2) best = d;
    }
    if (best < old) { to[id] = best; *changed = 1; }
}
