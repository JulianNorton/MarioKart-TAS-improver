"""A map with its driver at the start line, on the card: what every search begins with, and what every drive is judged by.

    t = Track(ram, rom)                 # ram: the console's memory at GO
    rows = t.drive(pads)                # the kart after every frame; pads: one byte for each frame from GO on
    t.finish(rows, laps=5)              # the exact frame in which it finished, or None
    t.after(ram)                        # the same map after another countdown

The bits of a button byte are B, Y, Left, Right, R, L, A, X, from the lowest to the highest."""
from __future__ import annotations

import copy
from pathlib import Path

import numpy as np

from kartsearch.engine import obstacles
from kartsearch.engine.world import C, KART, kart, world
from kartsearch.platform import card as platform_card

HERE = Path(__file__).resolve().parent
STAND = 2               # frames after GO in which the kart is so slow that the rules do not cover how it turns (SLOW): the search keeps there what a given run does, and a first run holds B alone
SLOW = 0x80             # under this speed the game can turn a kart in ways that the rules do not know. They hold for a kart that gathers speed after GO
LAP_1 = 128             # the lap counter in lap 1


class Track:
    def __init__(self, ram: bytes, rom: bytes, share=1.0):
        """share: the part of the time that the card may work, 0 to 1, or a function that gives it."""
        self.rom, self.share, self.xp = rom, share, platform_card().Card.xp
        self.world, self.tables, self.programs = world(ram, rom), {}, {}
        self.plain = self.world.tobytes()               # the map as it was read, without the tables on the card
        card = self.program("drive.h")
        obstacles.prepare(card, ram)
        self.world, self.tables = card.world, card.tables
        card.keep = self.tables
        self._stand(ram)

    def _stand(self, ram: bytes) -> None:
        self.ram, self.at_go = ram, kart(ram)
        self.start = self.stand(self.at_go)

    def stand(self, at_go: np.ndarray, opening: bytes = bytes([1] * STAND)) -> np.ndarray:
        """The kart in frame STAND, after these buttons, when it was like this at GO."""
        other = copy.copy(self)
        other.at_go = at_go
        return other.drive(opening)[-1]

    def after(self, ram: bytes) -> "Track":
        """The same map after another countdown. The programs on the card are shared, unless the obstacles move differently."""
        if ram == self.ram:
            return self
        if world(ram, self.rom).tobytes() != self.plain or obstacles.number(ram) != obstacles.number(self.ram):
            return Track(ram, self.rom, share=self.share)
        other = copy.copy(self)
        other._stand(ram)
        return other

    def program(self, name: str, **more):
        """A program of this folder with this map, compiled once."""
        if name not in self.programs:
            card = platform_card().Card((HERE / name).read_text(encoding="utf-8"), self.world, share=self.share, **more)
            card.keep = self.tables                     # the map leads to these tables on the card, so they must stay
            self.programs[name] = card
        return self.programs[name]

    @property
    def worked(self) -> float:
        """Seconds that the card has worked for this map."""
        return sum(c.worked for c in self.programs.values())

    def _rows(self, start: np.ndarray, pads: np.ndarray) -> np.ndarray:
        xp, n = self.xp, len(pads)
        out = xp.empty((1, n + 1, len(KART)), "i4")
        self.program("drive.h").call("rows", 1, np.int32(1), xp.asarray(start[None].astype("i4")), xp.asarray(np.ascontiguousarray(pads)), np.int32(n), out)
        return out.get()[0]

    def drive(self, pads, start: np.ndarray | None = None) -> np.ndarray:
        """The kart at GO and after every button, as rows of numbers (world.KART). start: go on from this kart instead."""
        pads = np.frombuffer(bytes(pads), "u1")
        if start is not None:
            return self._rows(start, pads)
        rows = self._rows(self.at_go, pads)
        moves = steady(rows)
        if moves < len(rows) and rows[moves, C["dead"]] == 2:   # it only stood: that is no reason to give it up
            first = rows[moves].copy()
            first[C["dead"]] = 0
            rows = np.concatenate([rows[:moves], self._rows(first, pads[moves:])])
        rows[:moves, C["dead"]] = 0
        return rows

    def crossings(self, rows: np.ndarray) -> list[float]:
        """The exact frames in which laps were completed, as long as the kart lives."""
        dead = np.flatnonzero(rows[:, C["dead"]])
        rows = rows[:dead[0]] if len(dead) else rows
        lap, line, out = rows[:, C["lap"]], int(self.world["line"]) << 16, []
        for n in range(LAP_1 + 1, int(lap.max()) + 1):
            f = int(np.argmax(lap >= n)) - 1
            before, after = int(rows[f, C["y"]]), int(rows[f + 1, C["y"]])
            out.append(f + (before - line) / (before - after))
        return out

    def finish(self, rows: np.ndarray, laps: int = 5) -> float | None:
        out = self.crossings(rows)
        return out[laps - 1] if len(out) >= laps else None

    def finish_suffixes(self, start: np.ndarray, pads: np.ndarray, laps: int) -> np.ndarray:
        """Replay each row of buttons from the same checkpoint, returning frames from there to finish."""
        count, frames = pads.shape
        xp = self.xp
        out = xp.empty(count, "f8")
        self.program("drive.h").call("finishes", count, np.int32(count), xp.asarray(start), xp.asarray(np.ascontiguousarray(pads)),
                                     np.int32(frames), np.int32(LAP_1 + laps), out, group=32)
        ends = out.get()
        ends[ends < 0] = np.inf
        return ends


def steady(rows: np.ndarray) -> int:
    """The first frame from which on the kart drives after GO, so that the rules know all that it does."""
    fast = np.flatnonzero(rows[:, C["v"]] >> 16 >= SLOW)
    return max(int(fast[0]), STAND) if len(fast) else len(rows)
