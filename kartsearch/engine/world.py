"""The map and the number tables that the kart's rules (kart.h) need, and the kart itself, read from the user's own ROM and console memory.

Nothing of it comes with the tool: `world()` makes it on the user's computer from
- the console's memory at GO, 131,072 bytes, written by the emulator (platform/),
- the ROM.
The tables of the console's maths chip are formulas: chip()."""
from __future__ import annotations

import math
import struct

import numpy as np

from kartsearch.engine import known

# struct Kart and struct World of kart.h, in the same order
KART = ("x y vx vy vz z v acc way head view slip turn steer skid charge keys held grip row tile inwall side touch pipe state mode air timer "
        "full hit slow lap top dead clock began").split()
C = {name: i for i, name in enumerate(KART)}            # the column of each value in a row of 37 numbers
OBSTACLES = 32
WORLD = np.dtype([("ground", "u1", (128, 128)), ("zone", "u1", (64, 64)), ("angle", "u1", 4224), ("sine", "i2", 256), ("small", "i2", 256), ("inverse", "i2", 128), ("root", "i2", 65),
                  ("tune", "u2", 48), ("grip", "u2", (8, 8)), ("row_grip", "u2", 16), ("damp", "u2", 8), ("fast", "u2", 8), ("brake", "u2", 8), ("coast", "u2", 8),
                  ("dirt", "u2", 8), ("spin", "u2", 8), ("pipes", "i2", 2 * OBSTACLES), ("n_pipes", "i4"), ("off_ground", "i2"), ("line", "i4"), ("limit", "i4"), ("lighter", "i4"),
                  ("kind", "i4"), ("first", "i4"), ("starts", "i4"), ("frames", "i4"), ("low", "u8")], align=True)
RAM = 0x20000
SURFACES, TILES, ZONES, ANGLES, TUNE = 0xB00, 0x10000, 0x15000, 0x19000, 0x710     # where they are in the console's memory
MAP_ID, CHECKPOINTS, LINE, LIMIT, KART_AT = 0x124, 0x148, 0x14A, 0x10B4, 0x1000
TABLES = dict(grip=(0x80AC36, 64), row_grip=(0x80A4A0, 16), damp=(0x80A7FF, 8), fast=(0x80A68D, 8), brake=(0x80A66D, 8), coast=(0x80A67D, 8), dirt=(0x80A65D, 8), spin=(0x80A590, 8))
DRIVER = 0x1012
LIGHTER = 0x80A4C0      # in the ROM: what each driver's kart adds to the row of grip, by the driver's number
OBSTACLE_LIST = 0x5C800     # in the ROM: 64 bytes for each map, the first 16 numbers are the squares on which its obstacles stand


def word(raw: bytes, at: int) -> int:
    return raw[at] | raw[at + 1] << 8


def signed(value: int) -> int:
    return value - 0x10000 if value & 0x8000 else value


def chip() -> dict:
    """The tables of the console's maths chip (DSP-1), in its own rounding."""
    i = np.arange(256)
    return dict(sine=np.clip(np.trunc(32768 * np.sin(2 * math.pi * i / 256)), -32767, 32767), small=np.trunc(3.1416 * i),
                inverse=np.minimum(np.round(2 ** 29 / (0x4000 + 128 * np.arange(128))), 32767), root=np.floor(32767 * np.sqrt(np.arange(65) / 64) + .0001))


def obstacles(rom: bytes, map_id: int) -> list[tuple[int, int]]:
    """The middle of every pipe, Thwomp or other obstacle of a map, in pixels, in the ROM's order."""
    out = []
    for i in range(16):
        square = word(rom, OBSTACLE_LIST + 64 * map_id + 2 * i) & 0x3FFF
        if square:
            out.append((square % 128 * 8 + 4, square // 128 * 8 + 4))
    return out


def world(ram: bytes, rom: bytes) -> np.ndarray:
    """One record of type WORLD."""
    if len(ram) != RAM:
        raise ValueError("The console's memory must have 131,072 bytes")
    if why := known.refusal(ram[DRIVER]):
        raise ValueError(why)
    w = np.zeros(1, WORLD)[0]
    surfaces = np.frombuffer(ram, "u1", 256, SURFACES)
    w["ground"] = surfaces[np.frombuffer(ram, "u1", 128 * 128, TILES)].reshape(128, 128)
    w["zone"] = np.frombuffer(ram, "u1", 64 * 64, ZONES).reshape(64, 64)
    w["angle"] = np.frombuffer(ram, "u1", 4224, ANGLES)
    w["tune"] = np.frombuffer(ram, "<u2", 48, TUNE)
    for name, (address, count) in TABLES.items():
        w[name] = np.frombuffer(rom, "<u2", count, address & 0x7FFFF).reshape(w[name].shape)
    for name, table in chip().items():
        w[name] = table.astype("i2")
    at = obstacles(rom, ram[MAP_ID])
    w["n_pipes"] = len(at)
    w["pipes"][:2 * len(at)] = np.array(at, "i2").reshape(-1)
    w["off_ground"] = ram[SURFACES] if ram[SURFACES] & 0x20 else 0x26
    w["line"], w["limit"] = word(ram, LINE), word(ram, LIMIT)
    w["lighter"] = -signed(word(rom, (LIGHTER & 0x7FFFF) + ram[DRIVER]))
    return w


def kart(ram: bytes) -> np.ndarray:
    """The player's kart as a row of 37 numbers. The clock is 0 at the moment of GO."""
    u = lambda at: word(ram, KART_AT + at)
    s = lambda at: signed(u(at))
    long = lambda low, high: struct.unpack("<i", struct.pack("<HH", u(low), u(high)))[0]
    k = dict(x=long(0x16, 0x18), y=long(0x1A, 0x1C), vx=s(0x22), vy=s(0x24), vz=s(0x26), z=s(0x1F), v=long(0xE8, 0xEA), acc=long(0xEC, 0xEE),
             way=u(0xA2), head=u(0xA4), view=u(0x2A), slip=s(0xA8), turn=s(0xAA), steer=s(0xB2), skid=s(0xFA), charge=u(0xCA), keys=u(0xC4), held=word(ram, 0x20),
             grip=u(0x28), row=u(0xB0), tile=u(0x58), inwall=u(0x5A), side=u(0x56), touch=u(0x5C), pipe=u(0x5E), state=u(0xA6), mode=u(0xAC), air=u(0xA0), timer=u(0xFC),
             full=u(0xE2) >> 6 & 1, hit=u(0x10) >> 12 & 1, slow=u(0x10) >> 14 & 1, lap=ram[KART_AT + 0xC1], top=ram[KART_AT + 0xF9], dead=0, clock=0, began=0)
    return np.array([k[name] for name in KART], "i4")
