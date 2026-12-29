// Where a kart stands in the table of what it still has at a place: speed, rest of a boost, charge. left.py makes the table and holds the same lines for
// numpy; nothing else knows how it is laid out. Compiles as C++ and as CUDA.
#pragma once
#include "kart.h"
namespace kart {
KART_FN int left_at(const Kart& k) {
    int v = KS(k.v >> 16), c = k.charge; v = v < 0 ? 0 : v > 1143 ? 1143 : v; c = c < 0 ? 0 : c > 140 ? 140 : c;
    const int boost = (k.state == 0x12 ? (k.timer < 48 ? k.timer : 48) : 0) + 47 * k.full;      // full in a boost: a second one follows
    return ((v >> 2) * 96 + boost) * 71 + (c >> 1);
}
}  // namespace kart
