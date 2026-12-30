"""Where the Thwomps of a map stand and in which laps a race goes through them, for the map pictures. Not in engine/, so that the checks of the maps stay valid."""
from __future__ import annotations

import numpy as np

from kartsearch.core import maps
from kartsearch.engine import world

WITH_THWOMPS = ("bc1", "bc2", "bc3", "rr")
REACH = 4                               # pixels: a Thwomp can be touched in a square of 8 by 8 around its middle


def places(rom: bytes, map_: str) -> list[tuple[int, int]]:
    """Where the Thwomps of a map stand, in pixels, in the game's order. Empty for a map without them."""
    return world.obstacles(rom, maps.MAPS[map_].number) if map_ in WITH_THWOMPS else []


def laps_through(place: tuple[int, int], way: np.ndarray, crossings: list[float]) -> list[int]:
    """The laps in which a race goes through the square of a Thwomp, so that it would be touched if it were down. way: x, y in pixels for every frame from GO on.
    In lap 1 all Thwomps hang still."""
    x, y = np.floor(way[:, 0]), np.floor(way[:, 1])
    inside = np.flatnonzero((place[0] - REACH < x) & (x <= place[0] + REACH) & (place[1] - REACH < y) & (y <= place[1] + REACH))
    laps = 1 + np.searchsorted(np.asarray(crossings, "f8"), inside, side="right")
    return sorted({int(n) for n in laps if 1 < n <= len(crossings)})
