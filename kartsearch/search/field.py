"""How far it is to the finish line from every place of a map, and which shortcuts there are.

Nothing about the map is known beforehand. The way is measured backwards from the line, over ground that holds a kart, and over gaps that a hop can cross.
A loop that is much shorter than the normal lap is a shortcut: the page shows it, and the search for a first run may try it."""
from __future__ import annotations

import numpy as np

SIDE, FAR = 256, 1e9                    # squares of 4 pixels
FLIGHT = 18                             # frames from a hop to the next frame on the ground
ROAD, SLOW = 0x40, 0x10                 # least ground number: only what holds a kart; also shallow water and the like


def field(card, reach: float = 66, hop: float = 4, least: int = ROAD, air: bool = True) -> np.ndarray:
    """[y][x] in pixels to the line, 1e9 where there is no way. reach: pixels that a hop goes (0: no hops). hop: pixels that a hop costs besides its length."""
    xp = card.xp
    now, new = xp.full(SIDE * SIDE, FAR, "f4"), xp.empty(SIDE * SIDE, "f4")
    changed, squares = xp.zeros(1, "i4"), int(reach // 4)
    for turn in range(4000):
        if turn % 8 == 0:
            changed[:] = 0
        card.call("relax", SIDE * SIDE, now, new, np.int32(least), np.int32(squares), np.float32(hop), np.int32(0), changed)
        now, new = new, now
        if turn % 8 == 7 and not int(changed[0]):
            break
    if air and squares:                 # karts in the air: to the best ground that they can still reach
        card.call("relax", SIDE * SIDE, now, new, np.int32(least), np.int32(squares), np.float32(hop), np.int32(1), changed)
        now = new
    return now.get().reshape(SIDE, SIDE)


def lap(world: np.ndarray, far: np.ndarray) -> tuple[float, int] | None:
    """The shortest way round, in pixels, and the x where it begins. None: there is no way back to the line."""
    y = int(world["line"]) // 4 - 1
    marked = np.repeat(world["zone"][y // 4] >> 7, 4).astype(bool)
    ways = np.where(marked, far[y], FAR)
    x = int(ways.argmin())
    return None if ways[x] >= FAR / 2 else (float(ways[x]), 4 * x)


def path(world: np.ndarray, far: np.ndarray, x: int, reach: float = 66) -> list[tuple[int, int]]:
    """The shortest way as points, from the line round to the line, for the page."""
    y = int(world["line"]) // 4 - 1
    x, out, r = x // 4, [], int(reach // 4)
    for _ in range(4000):
        out.append((4 * x + 2, 4 * y + 2))
        if far[y, x] <= 0:
            break
        best = None
        for b in range(-r, r + 1):
            for a in range(-r, r + 1):
                u, v = x + a, y + b
                if (a or b) and 0 <= u < SIDE and 0 <= v < SIDE and far[v, u] < far[y, x]:
                    miss = abs(far[y, x] - far[v, u] - 4 * (a * a + b * b) ** .5)
                    if (best is None or miss < best[0] - .02) and miss < 5:
                        best = miss, u, v
        if best is None:
            break
        _, x, y = best
    return out
