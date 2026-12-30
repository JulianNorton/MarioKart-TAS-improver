"""A first run without any known drive: many karts drive side by side, with every button row, and the best of every small cell go on.

    f = Finder(track)
    f.run(laps=5, karts=100_000)            # [(exact frames, buttons from GO on)], the fastest first

It knows the map (field.py), what a kart is worth (worth.py), and the rules. Nothing else: no driving line, no technique."""
from __future__ import annotations

import time

import numpy as np

from kartsearch.engine.track import LAP_1, STAND, Track
from kartsearch.engine.world import C, KART
from kartsearch.platform import card
from kartsearch.search import field, worth

PADS = np.array([1, 5, 9, 17, 21, 25, 33, 37, 41, 0, 4, 8, 20, 24, 36, 40, 6, 10], "u1")       # B alone and with directions and shoulder buttons, and the same without B, and two with the brake
PLAN = np.dtype([(n, "i4") for n in ("pads", "hold", "frame", "last")] + [(n, "f4") for n in ("lap", "pace", "fear", "noise")] + [("seed", "i4")])
NEVER = 1e8
HOPE = 60                               # frames: a first run stops when its best kart already hopes to finish later than the best run by this much
ROOM = 9000                             # bytes of the card's memory for a kart that goes on, with all its children and the sorting (measured with 1.6 million)
FIELD_CACHE = 5                         # 256 KiB per field; covers the usual and shortcut hop ranges


def behind(frame: int, worth: float, bound: float, slack: float = HOPE) -> bool:
    """The best kart hopes to finish at `frame - worth`. True when that is already slower than `bound` by more than `slack` frames."""
    return frame - worth > bound + slack


def prune(before: list) -> None:
    """Forgets the karts of earlier steps from which nobody comes any more. before: (parent, buttons) of the karts of every step."""
    for s in range(len(before) - 1, 0, -1):
        used, who = np.unique(before[s][0], return_inverse=True)
        if len(used) == len(before[s - 1][0]):
            return                      # further back it was done before
        before[s], before[s - 1] = (who.astype("i4").reshape(-1), before[s][1]), (before[s - 1][0][used], before[s - 1][1][used])


class Finder:
    def __init__(self, track: Track, say=None):
        """say(what, numbers): is told about the progress."""
        self.track, self.world, self.xp, self.say, self.card = track, track.world, track.xp, say or (lambda *_: None), track.program("find.h")
        self.card.put("PADS", np.concatenate([PADS, np.zeros(32 - len(PADS), "u1")]))
        self.card.put("LEFT", worth.table(int(self.world["limit"]), self.xp, self.card.work).get())
        self.reach, self.tries, self.fields = None, 0, {}

    def look(self, reach: float) -> None:
        """How far it is to the line from everywhere, when a hop goes `reach` pixels."""
        if reach == self.reach:
            return
        squares = int(reach // 4)
        cached = self.fields.pop(squares, None)
        if cached is None:
            far = field.field(self.track.program("field.h"), reach)
            round_ = field.lap(self.world, far)
            if not round_:
                raise ValueError("No way round this map is known")
            cached = far, round_[0]
        self.fields[squares] = cached
        if len(self.fields) > FIELD_CACHE:
            del self.fields[next(iter(self.fields))]
        self.far, self.lap = cached
        self.card.put("FIELD", self.far)
        self.reach = reach

    def run(self, laps: int = 5, karts: int = 100_000, hold: int = 4, fear: float = 1, reach: float = 66, noise: float = 0, seed: int = 0, longest: int = 2500, enough: int = 60,
            stop=lambda: False, start: np.ndarray | None = None, frame: int = STAND, far: np.ndarray | None = None, bound: float | None = None) -> list[tuple[float, bytes]]:
        """karts: how many go on after each step. hold: frames that a button row is held. fear: frames that a place counts less from which the kart soon falls if it just goes on.
        reach: pixels that it trusts a hop to go over a gap. noise: frames by which small cells are judged wrongly, at random: another seed gives another line. longest: frames that a lap may take.
        start: another kart to begin with, in frame `frame` of the race; the buttons that come out begin there. far: another field than the usual one (shortcuts.py).
        bound: finish of the best run so far, in frames. The search stops when every kart already hopes to finish later than this."""
        if far is None:
            self.look(reach)
            lap = self.lap
        else:
            lap = field.lap(self.world, far)[0]
            self.card.put("FIELD", far.astype("f4"))
            self.reach = None                   # the next one needs its own field again
        karts = max(min(karts, int(card().free() * .6) // ROOM), 5000)
        xp, call, n_pads, stand = self.xp, self.card.call, len(PADS), STAND if frame == STAND else 0
        start = self.track.start if start is None else start
        now, before, done, began = xp.asarray(start[None].astype("i4")), [], [], time.time()
        plan = np.zeros(1, PLAN)
        plan[0] = n_pads, hold, frame, LAP_1 + laps, lap, int(self.world["limit"]) / 256 * 1.08, fear, noise, seed
        while plan["frame"][0] < longest * laps and not stop():
            count = len(now) * n_pads
            value, key, ends = xp.empty(count, "f4"), xp.empty(count, "u8"), xp.empty(count, "f4")
            call("grow", count, np.int32(count), xp.asarray(plan.view("u1").copy()), now, value, key, ends)
            self.tries += count
            if float(ends.min()) < NEVER:
                for i in xp.argsort(ends)[:20].get():
                    if float(ends[int(i)]) < NEVER:
                        done.append((float(ends[int(i)]), self.way_to(before, int(i), hold, stand)))
                if len(done) >= enough:
                    break
            with self.card.work("cells"):       # the best kart of every cell, and of those the best ones
                which = xp.flatnonzero(value > -NEVER)
                if len(which):
                    k = key[which]
                    order = xp.argsort(k)       # stable: tied scores keep the earlier child
                    child = which[order].astype("i4")
                    winners = xp.empty(len(child), "i4")
                    self.card.enqueue("cell_winners", len(child), np.int32(len(child)), k[order], child, value, winners)
                    which = winners[winners >= 0]
                    if len(which) > karts:
                        which = which[xp.argpartition(-value[which], karts)[:karts]]
                    who, what = (which // n_pads).astype("i4"), xp.asarray(PADS)[which % n_pads]
            if not len(which):
                break
            if bound is not None and behind(int(plan["frame"][0]) + hold, float(value[which].max()), bound):
                break
            new = xp.empty((len(which), len(KART)), "i4")
            call("keep", len(which), np.int32(len(which)), np.int32(hold), now, who, what, new)
            before.append((who.get(), what.get()))
            now = new
            plan["frame"] += hold
            if len(before) % 25 == 0:
                prune(before)
                best = now[int(value[which].argmax())].get()
                self.say("first run", dict(frame=int(plan["frame"][0]), karts=len(which), lap=int(best[C["lap"]]) - LAP_1 + 1, x=int(best[0]) >> 16, y=int(best[1]) >> 16, seconds=time.time() - began))
        return sorted(done)

    @staticmethod
    def way_to(before: list, i: int, hold: int, stand: int = STAND) -> bytes:
        """The buttons of child i of the karts of the last step, after so many frames with B alone."""
        pads = [int(PADS[i % len(PADS)])] * hold
        i //= len(PADS)
        for who, what in reversed(before):
            pads += [int(what[i])] * hold
            i = who[i]
        return bytes([1] * stand) + bytes(pads[::-1])
