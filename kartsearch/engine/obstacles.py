"""When a Thwomp can be touched.

A map has up to 16 obstacles in groups of four. The checkpoint that the kart is in decides which group is loaded; the four keep their heights when the
group changes.

Thwomps hang still until the kart passes the first checkpoint of lap 2. From then on each of the four waits, falls, lies, rises and waits again.
How long it waits comes from the game's random numbers. Those advance once in every frame and once for every wait that is drawn, whatever the player does.
So one number decides everything: the frame in which the Thwomps began. The card works out every possible beginning in advance (thwomps() in drive.h)."""
from __future__ import annotations

import numpy as np

from kartsearch.engine.world import word

PIPES, THWOMPS = 0, 1
KIND = {6: THWOMPS, 7: THWOMPS}         # by the theme of the map. The others are treated as pipes; moles and fish are not known yet
THEME, RANDOM = 0xE30, 0x1F26           # where they are in the console's memory


def kind(ram: bytes) -> int:
    return KIND.get(word(ram, THEME) // 2, PIPES)


def number(ram: bytes) -> int:
    """The game's random number, if this map needs it: it decides when the obstacles move."""
    return word(ram, RANDOM) if kind(ram) == THWOMPS else 0


def prepare(card, ram: bytes, first: int = 600, starts: int = 2048, frames: int = 8192) -> None:
    """Gives the map on the card its Thwomps. ram: the console's memory at GO. first, starts: the frames in which they can begin. frames: how long a race lasts after that."""
    if kind(ram) != THWOMPS:
        return
    out, part = card.xp.empty((starts, frames), "u1"), 256
    for at in range(0, starts, part):           # in parts, so that no call takes long on a slow card
        card.call("thwomps", part, np.int32(part), np.int32(first + at), np.int32(number(ram)), np.int32(frames), out[at:])
    card.table("low", out, kind=THWOMPS, first=first, starts=starts, frames=frames)
