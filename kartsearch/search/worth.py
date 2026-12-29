"""What a kart still has at a place: its speed, the rest of a boost and its charge, as frames that it will save later.

An estimate, made from the speeds that the game's own tables give: a boost adds up to 192 to the limit, afterwards the speed falls back in three steps. The
search uses it to compare karts at the same place. Only the clock at the finish decides."""
from __future__ import annotations

from contextlib import nullcontext

import numpy as np

from kartsearch.engine.world import C

SIZE = (286, 96, 71)            # speed // 4, frames of boost left (48 and more: a second boost follows), charge // 2
SAVES = .66                     # a frame of the table saved so many frames in the lap that followed (24 flying laps on Mario Circuit 1)


def table(limit: int = 944, xp=np, work=nullcontext):
    """[speed // 4][boost][charge // 2] in frames, against a kart at the limit without a charge. engine/left.h finds the place of a kart in it.
    xp: numpy, or the arrays of the card (a second instead of a minute and a half). work: Card.work, so that the card also counts this and rests."""
    v, left, charge = (x.ravel().astype("f4") for x in xp.meshgrid(xp.arange(SIZE[0]) * 4 + 2, xp.arange(SIZE[1]), xp.arange(SIZE[2]) * 2, indexing="ij"))
    way, mean, wait = xp.zeros(len(v), "f4"), xp.zeros(len(v), "f8"), xp.full(len(v), 4, "f4")
    for part in range(0, 1200, 50):
        with work():
            for i in range(part, part + 50):
                on = left > 0
                slower = xp.where(v >= limit + 128, 15.5, xp.where(v >= limit + 64, 7.5, 1.5)).astype("f4")
                v = xp.where(on, xp.minimum(v + 2.5, limit + 192), xp.where(v < limit - .5, v + .5, v - slower)).astype("f4")
                left = left - on
                over = on & (left == 0)
                charge = xp.where(over, 0, xp.where(~on & (wait <= 0), charge + 2, charge)).astype("f4")
                wait = xp.where(over, 4, xp.where(~on, wait - 1, wait)).astype("f4")
                left = xp.where(~on & (charge >= 134), 94, left).astype("f4")
                way += v / 64
                if i >= 1030:
                    mean += way
    out = (mean / 170 / 16).reshape(SIZE)
    return (SAVES * (out - out[(limit - 1) // 4, 0, 0])).astype("f4")


def index(k: np.ndarray) -> np.ndarray:
    """Where each kart stands in the raveled table: left_at() of engine/left.h for rows of numbers."""
    boost = np.where(k[:, C["state"]] == 0x12, np.minimum(k[:, C["timer"]], 48), 0) + 47 * k[:, C["full"]]
    return (np.clip(k[:, C["v"]] >> 16, 0, 4 * SIZE[0] - 1) // 4 * SIZE[1] + boost) * SIZE[2] + np.clip(k[:, C["charge"]], 0, 140) // 2
