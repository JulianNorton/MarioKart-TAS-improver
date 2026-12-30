// Drives given buttons on the card, for checks: every kart of one drive, or the last kart of many.
#include "port.h"
#include "kart.h"
using namespace kart;
FIXED World W;
#define THREAD const unsigned id = THREAD_ID; if (id >= (unsigned)count) return

// rows[id]: the kart before the first button of drive id and after each of its `frames` buttons
KERNEL rows(int count, const Kart* start, const u8* pads, int frames, Kart* out) {
    THREAD; Kart k = start[id]; out[(size_t)id * (frames + 1)] = k;
    for (int f = 0; f < frames; f++) { step(W, k, pads[(size_t)id * frames + f]); out[(size_t)id * (frames + 1) + f + 1] = k; }
}

// Replay continuations from one checkpoint and return the crossing without a frame-by-frame trace.
KERNEL finishes(int count, const Kart* start, const u8* pads, int frames, int need, double* out) {
    THREAD; Kart k = *start;
    const u8* buttons = pads + (size_t)id * frames;
    const int line = W.line << 16;
    for (int f = 0; f < frames; f++) {
        const int y = k.y;
        step(W, k, buttons[f]);
        if (k.dead) break;
        if (k.lap >= need) {
            out[id] = f + (double)(y - line) / (y - k.y);
            return;
        }
    }
    out[id] = -1;
}

FN int next_number(int r) {      // the game's next random number
    const int low = r & 255, s = (low ^ r >> 8) | low << 8, b = (low << 1) ^ s; int out = b >> 1 ^ 0xFF80;
    if (b & 1) out ^= 0x8180; else if (out == 0xAA55) out = 0;
    return out & 0xFFFF;
}
// out[id][t]: which of the four Thwomps can be touched t frames after they began, if that was in frame first + id. number: the random number at GO
KERNEL thwomps(int count, int first, int number, int frames, u8* out) {
    THREAD; const int began = first + id; int r = number; for (int f = 1; f < began; f++) r = next_number(r);
    int z[4], speed[4], state[4], timer[4]; for (int i = 0; i < 4; i++) { z[i] = 0x1000; speed[i] = state[i] = timer[i] = 0; }
    for (int t = 0; t < frames; t++) {
        int low = 0;
        for (int n = 0; n < 4; n++) {
            const int i = -n & 3; z[i] = z[i] + speed[i] & 0xFFFF;         // the game always takes them in the order 0, 3, 2, 1
            switch (state[i]) {
            case 0: z[i] = 0x1000 | (z[i] & 0xFF); r = next_number(r); timer[i] = (r & 0x7F) + 0x10; state[i] = 1; break;   // how long will it wait?
            case 1: if (!--timer[i]) { state[i] = 2; speed[i] = -0x40; } break;
            case 2: if (z[i] & 0x8000) { z[i] = speed[i] = 0; timer[i] = 14; state[i] = 3; } else speed[i] -= 0x20; break;  // falls
            case 3: if (!--timer[i]) { timer[i] = 120; state[i] = 4; } break;                                                // down
            case 4: if (!--timer[i]) state[i] = 5; break;
            default: speed[i] = 0x40; if (z[i] >= 0x1000) state[i] = 0;                                                      // rises
            }
            low |= (z[i] < 0x400) << i;
        }
        r = next_number(r); out[(size_t)id * frames + t] = low;
    }
}
