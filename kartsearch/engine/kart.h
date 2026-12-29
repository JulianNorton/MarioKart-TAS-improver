// The kart alone, as the game computes it in a time trial: no picture, no sound, no other karts.
// Every value is what the game holds in its memory after the same frame (check.py compares them). Nothing of the game is stored here: the map and
// the number tables are read from the user's own ROM at run time (struct World, filled by world.py).
// Compiles as C++ and as CUDA. Units: a pixel of the track map is 1; positions are 16.16; angles go round once in 65536.
#pragma once
#ifndef KART_FN
#define KART_FN inline
#endif

namespace kart {
typedef unsigned char u8; typedef unsigned short u16; typedef short s16;

struct World {
    u8 ground[128 * 128];       // surface of each tile of 8 pixels: 0x40 road, 0x54 dirt, 0x80 wall, 0x26 off the track
    u8 zone[64 * 64];           // checkpoint of each square of 16 pixels; bit 7: the end line counts here
    u8 angle[4224];             // eighth of a turn from a pair of lengths
    s16 sine[256], small[256];  // the maths chip's sine, and its correction for the low byte
    s16 inverse[128], root[65]; // first guesses for 1 / number, and the root in 64 steps
    u16 tune[48];               // the driver's table ($0710): acceleration, limits, steering
    u16 grip[8][8];             // how the slide builds and runs down, by row
    u16 row_grip[16];           // row of `grip` for a surface
    u16 damp[8], fast[8], brake[8], coast[8], dirt[8], spin[8];        // steering at speed; slowing down above the limit, braking, without gas, on dirt, spinning
    s16 pipes[64]; int n_pipes; // the map's obstacles, all of them: x and y of up to 32
    s16 off_ground;             // surface outside the map
    int line, limit;            // the end line's y; the speed the kart settles at
    int lighter;                // so many rows less grip for the light karts, 16 for each row
    int kind;                   // what the obstacles are: 0 pipes, 1 Thwomps
    int first, starts, frames;  // the Thwomps' timetable: one row for each frame in which they can begin, from `first` on; a row has so many frames
    const u8* low;              // the timetable (obstacles.py): bit i is set when Thwomp i of the loaded four can be touched in that frame
};

struct Kart {
    int x, y;                   // 16.16
    int vx, vy, vz, z;
    int v, acc;                 // speed and what is added to it, 16.16
    int way, head, view;        // direction of travel, of the kart, and of the picture of the kart
    int slip, turn, steer, skid;
    int charge, keys, held, grip, row;
    int tile, inwall, side, touch, pipe;
    int state, mode, air, timer;
    int full, hit, slow;        // charge full; a touch has not been dealt with yet; moving on after a touch
    int lap, top;               // lap counter as the game has it (0x80: lap 1), and its highest value
    int dead;                   // 1: fell off the track; 2: something this model does not know; 3: touched a Thwomp
    int clock, began;           // frames since GO; the frame in which the Thwomps began, 0 before that
};

#define KU(a) ((a) & 0xFFFF)
#define KS(a) ((int)(s16)(a))

KART_FN int sine(const World& w, int a) {                // a: 0..65535
    int s = KS(a);
    if (s < 0) { if (s == -32768) return 0; s = -s; int r = w.sine[s >> 8] + (w.small[s & 255] * w.sine[64 + (s >> 8)] >> 15); return -(r > 32767 ? 32767 : KS(r)); }
    int r = w.sine[s >> 8] + (w.small[s & 255] * w.sine[64 + (s >> 8)] >> 15);
    return r > 32767 ? 32767 : KS(r);
}
KART_FN int cosine(const World& w, int a) {
    int s = KS(a);
    if (s < 0) { if (s == -32768) return -32768; s = -s; }
    int r = w.sine[64 + (s >> 8)] - (w.small[s & 255] * w.sine[s >> 8] >> 15);
    return r < -32768 ? -32767 : KS(r);
}

// ---- Numbers with a 16-bit part and an exponent: value = part * 2^exponent / 32768. The console's maths chip (DSP-1) computes with them, and we need its rounding.
// Its tables come from formulas (world.py: chip()).
KART_FN int room(int v, int bits) {                     // how often a signed number of so many bits can be doubled before it overflows, at most bits - 1
    int n = 0; for (unsigned u = v < 0 ? ~v : v, top = 1u << (bits - 2); n < bits - 1 && !(u & top); u <<= 1) n++;
    return n;
}
KART_FN void fill16(int v, int& part, int& up) { int n = room(v, 16); part = KS(v << n); up = KS(up - n); }       // makes the part as large as it can be
KART_FN void fill31(int v, int& part, int& n) {         // the same for the 31-bit result of a multiplication; n: how often it was doubled
    v = (int)((unsigned)v << 1) >> 1; n = room(v, 31);
    part = n == 4 ? KS((v >> 15) << 4) : KS((long long)v << n >> 15);       // with four doublings the chip loses the lower half
}
KART_FN int plain(int part, int up) { return up > 0 ? (part > 0 ? 32767 : part < 0 ? -32767 : 0) : up < -15 ? 0 : part >> -up; }       // back to a plain 16-bit number
KART_FN int length(const World& w, int a, int b) {      // the root of a * a + b * b: from a table of 64 steps, straight between them
    int part, n, square = a * a + b * b; if (square == 0) return 0;
    fill31(square, part, n); if (n & 1) part >>= 1;
    const s16* at = w.root + (part >> 9);
    return KS(at[0] + ((at[1] - at[0]) * (part & 511) >> 9)) >> (n >> 1);
}
KART_FN void inverse(const World& w, int part, int up, int& out, int& out_up) {        // 1 / number: a first guess from a table, made better twice as Newton did
    if (part == 0) { out = 0x7fff; out_up = 0x2f; return; }
    const bool below = part < 0; int c = below ? (part < -32767 ? 32767 : -part) : part, n = room(c, 16); c <<= n; up -= n;
    if (c == 0x4000) { out = below ? -0x4000 : 0x7fff; up -= below; }
    else {
        int i = w.inverse[(c - 0x4000) >> 7];
        for (int again = 0; again < 2; again++) i = KS((i + (-i * (c * i >> 15) >> 15)) << 1);
        out = KS(below ? -i : i);
    }
    out_up = 1 - up;
}
// Where the chip puts a point of the track in the picture: h, how far to the right of the middle; size, 256 when the point is as near as the kart. The game asks this for every
// pipe, and the kart can touch it only when it is large enough. The camera looks along the kart's heading from 256 quarter pixels behind it.
KART_FN int halved(int part, int times) { return times == 0 ? part * 32767 >> 15 : times == 11 ? part >> 15 : part >> times; }       // as the chip does it: once 32767/32768, and wrong for eleven
KART_FN void picture(const World& w, const Kart& k, int px, int py, int& h, int& size) {
    const int turn = KU(k.head + 0xC0), s = sine(w, turn), c = cosine(w, turn), flat = sine(w, 0x3400);
    int dx, dy, nx, ny; fill31(px - KS(k.x >> 14), dx, nx); fill31(py - KS(k.y >> 14), dy, ny);         // from the kart to the point; then both with the same exponent
    const int n = nx < ny ? nx : ny; dx = halved(dx >> 1, nx - n); dy = halved(dy >> 1, ny - n);
    int ahead = KS(KS(-(dx * KS(flat * -s >> 15) >> 15)) + KS(-(dy * KS(flat * c >> 15) >> 15)));       // towards the camera
    ahead = n <= 17 ? (int)((unsigned)ahead << (17 - n)) : ahead >> (n - 17);
    if (ahead == -1) ahead = 0;
    int away, na, near_, up; fill31(256 + (ahead >> 1), away, na); inverse(w, away, 0, near_, up);      // the distance from the camera, and one part of it
    const int scale = near_ >> 1, right = KS(KS(dx * KS(c * 32767 >> 15) >> 15) + KS(dy * KS(s * 32767 >> 15) >> 15));
    int part, e = 0; fill16(KS(right * scale >> 15), part, e); h = plain(part, KS(na - 4 - n + e));
    fill16(scale, part, up); size = plain(part, KS(up + na - 28));
}

KART_FN int direction(const World& w, int a, int b, int none) {      // angle of a vector in steps of 256; `none` when it has no length
    if (a == 0) return b == 0 ? none : b > 0 ? 0x8000 : 0;
    int p = a < 0 ? -a : a, q = b < 0 ? -b : b, s = a < 0 ? 2 : 0;
    if (b == 0) return s ? 0xC000 : 0x4000;
    if (b < 0) s++;
    int t;
    if (q >= p) {
        while (q > 63) { p >>= 1; q >>= 1; }
        t = w.angle[p * 64 + q];
        return KU((s == 0 ? 0x80 - t : s == 1 ? t : s == 2 ? 0x80 + t : -t) << 8);
    }
    while (p > 63) { p >>= 1; q >>= 1; }
    t = w.angle[q * 64 + p];
    return KU((s == 0 ? 0x40 + t : s == 1 ? 0x40 - t : s == 2 ? 0xC0 - t : 0xC0 + t) << 8);
}
KART_FN void push(const World& w, Kart& k, int angle, int speed) { k.vx = KS(sine(w, angle) * speed >> 15); k.vy = KS(-KS(cosine(w, angle) * speed >> 15)); }

KART_FN bool wall_at(const World& w, int tile) { return w.ground[tile & 0x3FFF] & 0x80; }

// Is the kart in a wall? Sets the surface under it. Coming into a wall turns the way round, in x, in y or in both.
KART_FN bool in_wall(const World& w, Kart& k, int& surface) {
    if (k.z >= 0x400) { surface = 0x40; return false; }
    int px = (unsigned)k.x >> 16, py = KU(((unsigned)k.y >> 16) - 1);
    if (py >= 0x400 || px >= 0x400) { surface = w.off_ground; return false; }
    int at = (py >> 3) * 128 + (px >> 3), g = w.ground[at];
    surface = g;
    if (!(g & 0x80)) { k.tile = at; return false; }
    k.touch = 8;
    int d = at - k.tile, i;
    k.tile = at;
    if (d >= 0) i = d == 1 ? 0 : d - 126;
    else { i = -d - 122; if (i < 0) i = 4; }
    if (i < 0 || i >= 8) return true;
    bool fx, fy;
    if (i & 1) {                // from a tile that shares only a corner with this one
        int side_x = i == 1 || i == 7 ? 1 : -1, side_y = i == 1 || i == 3 ? -128 : 128;
        bool a = wall_at(w, at + side_x), b = wall_at(w, at + side_y);
        fx = a == b || b; fy = a == b || a;
        if (a != b) { fx = !a; fy = a; }
    } else { fx = i == 0 || i == 4; fy = !fx; }
    if (fx) k.vx = KS(-k.vx);
    if (fy) { k.vy = KS(-k.vy); k.side = k.vy >= 0 ? 4 : 6; } else k.side = k.vx >= 0 ? 0 : 2;
    return true;
}

KART_FN void walls(const World& w, Kart& k, int& surface) {
    if (k.inwall & 0x4000) {
        if (in_wall(w, k, surface)) {
            int q = k.view >> 14 & 3;
            k.vx = q < 2 ? 0x100 : -0x100; k.vy = q == 1 || q == 2 ? 0x100 : -0x100; k.side = 0;
        } else k.inwall = 0;
        return;
    }
    if (in_wall(w, k, surface)) {
        int n = (k.inwall & 0xFF00) | ((k.inwall + 1) & 0xFF);
        if ((n & 0xFF) >= 8) n |= 0x4000;
        k.inwall = n | 0x8000;
        return;
    }
    if (!(k.inwall & 0x8000)) return;
    k.inwall = 0; k.hit = 1;    // just out of a wall
    int a = k.vx < 0 ? -k.vx : k.vx, b = k.vy < 0 ? -k.vy : k.vy;
    if (a < 0xC0 && b < 0xC0) { k.vx = k.vx >= 0 ? 0x100 : -0x100; k.vy = k.vy >= 0 ? 0x100 : -0x100; return; }
    if ((k.v >> 16) >= 0x500) { k.vx = KS(k.vx * 0x40 >> 8); k.vy = KS(k.vy * 0x40 >> 8); return; }
    k.vx = KS(k.vx * (k.side < 4 ? 0x80 : 0xF0) >> 8); k.vy = KS(k.vy * (k.side < 4 ? 0xF0 : 0x80) >> 8);
}

KART_FN int back16(int a) {     // the way back from a pipe that is straight ahead
    a = KU(-a);
    if (!(a & 0x8000)) return a < 0x80 ? a : 0x80;
    if (a >= 0xFF80) return -0x80;
    return a >= 0xFE00 ? KS(a) : KS(0x8000 | a >> 1);
}

KART_FN void obstacles(const World& w, Kart& k) {
    if (k.inwall || k.z >= 0x400) return;
    int px = (unsigned)k.x >> 16, py = (unsigned)k.y >> 16;
    for (int i = 0; i < w.n_pipes; i++) {
        if ((unsigned)(w.pipes[2 * i] - px + 4) >= 8 || (unsigned)(w.pipes[2 * i + 1] - py + 4) >= 8) continue;
        int h, size; picture(w, k, w.pipes[2 * i] * 4, w.pipes[2 * i + 1] * 4, h, size);
        if (size < 0xE0 || size >= 0x120) continue;
        if (w.kind == 1) {      // the game makes the kart spin or squashes it: no drive goes on from there
            if (!k.began) return;
            int row = k.began - w.first, at = k.clock - k.began;
            if (row < 0 || row >= w.starts || at >= w.frames) { k.dead = 2; return; }
            if (w.low[(unsigned)row * (unsigned)w.frames + at] >> (i & 3) & 1) { k.dead = 3; return; }
            continue;
        }
        if (k.pipe >= 2) continue;
        int was = k.pipe, v = k.v >> 16;
        k.hit = 1; k.pipe = 8;
        if (was == 1) {
            if (v == 0) k.vx = k.vy = 0x100; else if (v < 0x40) k.vy = KS(k.vy * 2);
            continue;
        }
        if (h >= 0 ? h < 6 : h >= -6) { k.vx = back16(k.vx); k.vy = back16(k.vy); continue; }
        push(w, k, KU(k.way + (h < 0 ? 0x1000 : 0xF000)), v < 0x100 ? v : v >> 1);
    }
}

// ---- slide and boost
KART_FN void run_down(const World& w, Kart& k, int g) {
    const u16* t = w.grip[g];
    if (k.turn < 0) { k.turn += t[6]; if (k.turn > 0) k.turn = 0; } else { k.turn -= t[6]; if (k.turn < 0) k.turn = 0; }
    if (k.slip < 0) { int a = k.slip + t[4]; if (a < 0) { k.slip = a; return; } }
    else { int a = k.slip - t[4]; if (a >= 0) { k.slip = a; return; } }
    if (k.full) { k.full = 0; k.state = 0x12; k.timer = 0x30; } else k.state = 0;
}
KART_FN void clamp_slip(const World& w, Kart& k, int a, int g) {       // a: 16 bits
    int most = w.grip[g][2]; a = KU(a);
    if (a & 0x8000) { int b = KU(-a); k.slip = b < most ? KS(a) : KS(-most); }
    else k.slip = a < most ? a : KS(most);
}
KART_FN void turn_by(const World& w, Kart& k, int dir, int g) {        // dir -1: left
    int a = k.turn, up = w.grip[g][6], most = w.grip[g][7];
    if (dir < 0) k.turn = KS(a < 0 ? a + up : a >= most ? a - up : a + up);
    else k.turn = KS(a >= 0 ? a - up : KU(-a) >= most ? a + up : a - up);
}
KART_FN void settle(const World& w, Kart& k) {          // no slide: does one begin?
    k.skid = 0;
    int v = k.v >> 16, g = k.grip >> 4;
    if (v >= 0x100) {
        int a = v - w.limit;
        if (a >= 0) { k.state = 2; return; }
        if (KU(a) >= w.grip[g][0] && (k.steer < 0 ? -k.steer : k.steer) >= 0x300) { k.state = 2; return; }
    }
    run_down(w, k, g);
}
KART_FN void slide(const World& w, Kart& k, int s08) {
    int g = k.grip >> 4, v = k.v >> 16, c4 = k.keys, carry = 1;
    const u16* t = w.grip[g];
    if (v < 0x100) { k.state = 0x1C; return; }          // a row of 0 is only on surfaces that this track does not have
    bool steers = c4 & 0x8000;
    if (!steers && (c4 & 0x30)) { if (v < 0x1C0) carry = 0; else steers = true; }
    if (!steers || !(c4 & 0x300)) {
        int by = KU(t[1] + 0xE0 + carry);
        k.skid = KS(k.skid < 0 ? k.skid + by : k.skid - by);
        run_down(w, k, g);
        return;
    }
    if (c4 & 0x200) {           // left
        turn_by(w, k, -1, g);
        if (k.slip < 0) { k.skid = KS(k.skid + s08); clamp_slip(w, k, k.slip + t[5], g); }
        else {
            k.skid = KS(k.skid - t[1]);
            if (k.skid < 0 && KU(k.skid) < 0x8600) k.state = 0x10;
            clamp_slip(w, k, k.slip + t[3], g);
        }
    } else {                    // right
        turn_by(w, k, 1, g);
        if (k.slip >= 0) { k.skid = KS(k.skid - s08); clamp_slip(w, k, k.slip - t[5], g); }
        else {
            k.skid = KS(k.skid + t[1]);
            if (k.skid >= 0x7A00) k.state = 0x0E;
            clamp_slip(w, k, k.slip - t[3], g);
        }
    }
}
KART_FN void slip_state(const World& w, Kart& k, int s08) {
    switch (k.state) {
    case 0: settle(w, k); return;
    case 2: case 4: case 6: case 8: slide(w, k, s08); return;
    case 0x12: case 0x14: if (k.grip == 0x70) settle(w, k); return;
    case 0x1C:
        run_down(w, k, 0);
        if (k.slip == 0) k.state = 0;
        else if (k.slip < -0x4000 || k.slip >= 0x4000) k.state = k.mode = 0x16;
        return;
    case 0x16: {
        bool stop = false;
        if (!(k.keys & 0x8000)) { if ((k.v >> 16) >= 0x10) return; stop = true; }
        else if ((k.v >> 16) < 0xC0) stop = true;
        else {
            if (k.turn > 0) { k.turn -= 0x40; if (k.turn < 0) k.turn = 0; } else if (k.turn < 0) { k.turn += 0x40; if (k.turn > 0) k.turn = 0; }
            if (k.slip > 0) { if (k.slip >= 0x40) { k.slip -= 0x40; return; } stop = true; }
            else if (k.slip < 0) { if (k.slip < -0x40) { k.slip += 0x40; return; } stop = true; }
        }
        if (stop) k.slip = 0;
        k.state = 0x1C; k.mode = 0;
        return; }
    case 0x0E: case 0x10: {
        bool out;
        if (k.state == 0x0E) { out = KU(k.turn) < 0x480; k.turn = KS(k.turn - 0x480); } else { out = KU(k.turn) + 0x480 > 0xFFFF; k.turn = KS(k.turn + 0x480); }
        if ((k.v >> 16) < 0x180 && out) k.state = 0x1C;
        return; }
    default: k.dead = 2;
    }
}

KART_FN void steering(const World& w, Kart& k, int de) {
    const u16* t = w.tune + de / 2;     // most, against, more, back
    int b = k.steer;
    if (k.keys & 0x200) b = b > 0 ? b - t[1] : -b < t[0] ? b - t[2] : -t[0];
    else if (k.keys & 0x100) b = b < 0 ? b + t[1] : b < t[0] ? b + t[2] : t[0];
    else if (b < 0) { b += t[3]; if (b > 0) b = 0; } else { b -= t[3]; if (b < 0) b = 0; }
    k.steer = KS(b);
}

KART_FN void set_acc(Kart& k, int a) { k.acc = (int)((unsigned)a << 16) | (k.acc & 0xFFFF); }
KART_FN void speed_up(const World& w, Kart& k) {
    int v = k.v >> 16, y = v >= 0x3FF ? 7 : v < 0x300 ? 0 : (v - 0x300) >> 5;
    k.steer = KS(k.steer + (KS(w.damp[y]) * k.steer >> 15));
    k.acc = w.tune[(v < 0x400 ? v : 0x3FF) >> 6] << 8;
}
KART_FN void spin_speed(const World& w, Kart& k) {
    if (k.state != 0x16) { k.mode = 0; return; }
    if (k.slip == 0) { k.state = 0x1C; k.mode = 0; return; }
    int a = k.slip < 0 ? KU(-k.slip) : k.slip; if (a >= 0x4000) a = 0x3F00;
    set_acc(k, KS(w.spin[a >> 11 & 7]));
}
KART_FN void speed(const World& w, Kart& k) {
    int v = k.v >> 16;
    if (k.mode == 0x16) { spin_speed(w, k); return; }
    if (k.mode == 0x10) {
        if (--k.timer == 0) { k.full = 0; k.mode = 0; return; }
        if (v > 0x7E0) { k.v = 0x7E0 << 16 | (k.v & 0xFFFF); set_acc(k, 0); } else set_acc(k, 0x32);
        return;
    }
    if (k.mode != 0) { k.dead = 2; return; }
    if ((k.keys & 0x30) && (k.keys & 0x300)) { if (++k.charge >= 0x80) k.full = 1; } else k.charge = 0;
    switch (k.state) {
    case 0: case 2: case 4: case 6: case 8:
        if (k.keys & 0x4000) set_acc(k, KS(w.brake[v >> 8 & 7]));
        else if (!(k.keys & 0x8000)) set_acc(k, KS(w.coast[v >> 8 & 7]));
        else {
            int limit = w.tune[16 + k.row / 2];
            if (!(limit & 0x8000) && v > limit) { set_acc(k, KS(w.dirt[v >> 8 & 7])); return; }
            if (v >= w.limit) { int a = v - w.limit; if (a >= 0x200) a = 0x1FF; set_acc(k, KS(w.fast[a >> 6 & 7])); return; }
            speed_up(w, k);
        }
        return;
    case 0x0E: case 0x10: set_acc(k, -16); return;
    case 0x12: case 0x14:
        if (--k.timer == 0) { k.state = 0x1C; return; }
        if (v > w.limit + 0xC0) { k.v = (w.limit + 0xC0) << 16 | (k.v & 0xFFFF); set_acc(k, 0); } else set_acc(k, 2);
        return;
    case 0x16: spin_speed(w, k); return;
    case 0x1C: speed_up(w, k); return;
    default: k.dead = 2;
    }
}

KART_FN int word_of(int pad) {  // our byte of buttons (B Y Left Right R L A X) as the game reads them
    return (pad & 1) << 15 | (pad & 2) << 13 | (pad & 4) << 7 | (pad & 8) << 5 | (pad & 16) | (pad & 32) | (pad & 64) << 1 | (pad & 128) >> 1;
}

KART_FN void step(const World& w, Kart& k, int pad) {
    int held = word_of(pad), fresh = held & ~k.held; k.held = held; k.clock++;
    // the kart moves
    int before = (unsigned)k.y >> 16;
    k.x += (int)((unsigned)k.vx << 8); k.y += (int)((unsigned)k.vy << 8);
    int px = (unsigned)k.x >> 16, py = (unsigned)k.y >> 16;
    if (px < 0x400 && py < 0x400) {
        int zone = w.zone[(py >> 4) * 64 + (px >> 4)];
        if (zone & 0x80) {
            if (before >= w.line && py < w.line) { k.lap = (k.lap + 1) & 255; if (k.lap > k.top) k.top = k.lap; }
            else if (before < w.line && py >= w.line) k.lap = (k.lap - 1) & 255;
        }
        // the Thwomps begin when the kart passes the first checkpoint of lap 2
        if (w.kind == 1 && !k.began && (zone & 0x7F) != 0x7F && (k.lap << 8 | (zone & 0x7F)) > 0x8100) k.began = k.clock;
    }
    int surface; walls(w, k, surface);
    obstacles(w, k);
    if (k.inwall & 0x8000) k.slow = 1;
    else if (k.pipe) { k.pipe--; k.slow = 1; }
    else if (k.touch) { k.touch--; k.slow = 1; }
    else k.slow = 0;
    if (!k.slow) {
        k.v += k.acc;
        if (k.v < 0) k.v = 0;
        push(w, k, k.way, k.v >> 16);
    }
    // up in the air, or on the ground
    if (k.air) {
        k.vz -= 0x1A;
        k.z += k.vz;
        if (k.z < 0) { k.z = 0; k.vz = 0; k.air = 0; if (k.mode != 0x10) k.mode = 0; }
    } else {
        int c4 = k.keys;
        if ((c4 & 0x8000) && (c4 & 0x300) && (c4 & 0x30)) k.charge++; else k.charge = 0;
        if (k.hit) {
            k.hit = 0;
            int a = direction(w, k.vx, k.vy, -1);
            if (a < 0) { k.way = k.head; k.slip = 0; }
            else {
                int d = KS(a - k.head);
                if (d >= -0x2000 && d < 0x2000 && (c4 & 0x8000)) { k.slip = d; k.way = a; k.state = 0x1C; }
                else { k.slip = d >= -0x2000 && d < 0x2000 ? KS(c4) : d; k.state = k.mode = 0x16; }
            }
            k.v = length(w, k.vx, k.vy) << 16 | (k.v & 0xFFFF);
        }
        if (c4 & 4 ? !(c4 & 0x20) : (c4 & 8) && !(c4 & 0x10)) {        // a hop
            if (k.row >= 0x14 && (k.v >> 16) >= 0x250) k.v -= 0x40 << 16;
            k.vz = 0xE0; k.air = 2;
        }
        if (surface < 0x40) { k.dead = 1; return; }
        k.row = surface & 0x1E;
    }
    // the kart turns
    if ((k.v >> 16) >= 0x80 || k.air) k.head = KU(k.head + (k.steer >> 3));
    else k.dead = 2;            // almost standing still: the game turns the kart another way then, and nobody wants to be there
    k.way = KU(k.head + k.slip); k.view = KU(k.head - k.turn);
    if (k.slow) return;
    // buttons
    int s08 = fresh >> 8 & 3, de;
    k.keys = held | (fresh >> 2 & 12) | s08;
    if (k.keys & 0x4030) { de = 0x50; k.grip = 0x70; }
    else { de = 0x40; s08 = w.row_grip[k.row >> 1]; k.grip = s08 > w.lighter ? s08 - w.lighter : 0; }
    slip_state(w, k, s08);
    steering(w, k, de);
    speed(w, k);
}
}  // namespace kart
