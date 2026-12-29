"""The game's 20 maps and 8 drivers, and the buttons that lead to each of them from power-on."""
from __future__ import annotations

from typing import NamedTuple


class Map(NamedTuple):
    name: str
    cup: str
    way: str            # what to press in the menu of the maps
    number: int         # what the game calls it
    state: str          # how well this tool knows it: "ready", or what is missing


class Driver(NamedTuple):
    name: str
    way: str
    number: int
    kind: str           # drivers of one kind drive exactly alike


RAMPS, GROUND = "ramps and jumps are not known to the tool yet", "deep mud, water or ice are not known to the tool yet"
UNTESTED = "not tested yet"
MAPS = {
    "mc1": Map("Mario Circuit 1", "Mushroom Cup", "rb", 7, "ready"),
    "dp1": Map("Donut Plains 1", "Mushroom Cup", "rdb", 19, UNTESTED),
    "gv1": Map("Ghost Valley 1", "Mushroom Cup", "rddb", 16, RAMPS),
    "bc1": Map("Bowser Castle 1", "Mushroom Cup", "rdddb", 17, RAMPS),
    "mc2": Map("Mario Circuit 2", "Mushroom Cup", "rddddb", 15, RAMPS),
    "ci1": Map("Choco Island 1", "Flower Cup", "drb", 18, UNTESTED),
    "gv2": Map("Ghost Valley 2", "Flower Cup", "drdb", 1, UNTESTED),
    "dp2": Map("Donut Plains 2", "Flower Cup", "drddb", 2, UNTESTED),
    "bc2": Map("Bowser Castle 2", "Flower Cup", "drdddb", 3, RAMPS),
    "mc3": Map("Mario Circuit 3", "Flower Cup", "drddddb", 0, UNTESTED),
    "kb1": Map("Koopa Beach 1", "Star Cup", "ddrb", 13, GROUND),
    "ci2": Map("Choco Island 2", "Star Cup", "ddrdb", 10, GROUND),
    "vl1": Map("Vanilla Lake 1", "Star Cup", "ddrddb", 12, GROUND),
    "bc3": Map("Bowser Castle 3", "Star Cup", "ddrdddb", 9, RAMPS),
    "mc4": Map("Mario Circuit 4", "Star Cup", "ddrddddb", 14, UNTESTED),
    "dp3": Map("Donut Plains 3", "Special Cup", "dddrb", 11, RAMPS),
    "kb2": Map("Koopa Beach 2", "Special Cup", "dddrdb", 6, GROUND),
    "gv3": Map("Ghost Valley 3", "Special Cup", "dddrddb", 8, UNTESTED),
    "vl2": Map("Vanilla Lake 2", "Special Cup", "dddrdddb", 4, GROUND),
    "rr": Map("Rainbow Road", "Special Cup", "dddrddddb", 5, "ready"),
}
DRIVERS = {
    "dkjr": Driver("Donkey Kong Jr.", "drr", 8, "heavy"),
    "bowser": Driver("Bowser", "rr", 4, "heavy"),
    "mario": Driver("Mario", "", 0, "even"),
    "luigi": Driver("Luigi", "d", 2, "even"),
    "princess": Driver("Princess", "r", 6, "quick"),
    "yoshi": Driver("Yoshi", "dr", 14, "quick"),
    "koopa": Driver("Koopa Troopa", "rrr", 10, "light"),
    "toad": Driver("Toad", "drrr", 12, "light"),
}
# Buttons as the game reads them: B Y Select Start Up Down Left Right A X L R, from bit 15 down to bit 4
B, SELECT, START, UP, DOWN, LEFT, RIGHT, A, L, R = 0x8000, 0x2000, 0x1000, 0x800, 0x400, 0x200, 0x100, 0x80, 0x20, 0x10
PRESS = dict(l=LEFT, r=RIGHT, d=DOWN, u=UP, b=B)
# from power-on to the drivers of the time trial: (buttons, frames)
OPENING = ((0, 56), (UP, 1), (0, 7), (LEFT, 1), (0, 6), (DOWN, 2), (0, 5), (RIGHT, 5), (0, 53), (RIGHT, 3), (0, 3), (DOWN, 2), (0, 5), (LEFT, 2), (0, 4), (UP, 3), (0, 91),
           (B, 1), (0, 12), (B, 1), (0, 24), (DOWN, 1), (B, 1), (0, 25), (B, 1), (0, 97))
SPECIAL_CUP = (L, R, L, R, L, L, R, R, A)       # the game's own button code that opens the Special Cup


def buttons(pad: int) -> int:
    """A byte of a run (B, Y, Left, Right, R, L, A, X from the lowest bit) as the game reads it."""
    return (pad & 1) << 15 | (pad & 2) << 13 | (pad & 4) << 7 | (pad & 8) << 5 | (pad & 16) | (pad & 32) | (pad & 64) << 1 | (pad & 128) >> 1


def pad(word: int) -> int:
    """The other way round."""
    return word >> 15 & 1 | word >> 13 & 2 | word >> 7 & 4 | word >> 5 & 8 | word & 48 | word >> 1 & 64 | word << 1 & 128


def way(map_: str, driver: str) -> list[int]:
    """What to press in every frame from power-on until a map is chosen. The countdown begins some hundred frames later."""
    out = [press for press, frames in OPENING for _ in range(frames)]
    for c in DRIVERS[driver].way:
        out += [PRESS[c], 0]
    out += [B, 0, B] + [0] * 200 + [LEFT] + [0] * 60
    for press in SPECIAL_CUP:
        out += [press, 0, 0]
    out += [0] * 60
    for c in MAPS[map_].way:
        out += [PRESS[c]] + [0] * 54
    return out + [0] * 50 + [B, 0]
