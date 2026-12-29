"""Looks for a better line along a known drive: hundreds of thousands of karts drive side by side with every button row, and with what known drives did at the same place.
Of karts that are all but the same only the one furthest ahead goes on. It finds other places for boosts, hops and touches; the fine work is for polish.py.

    w = Wide(track, laps=5)
    w.run(pads, karts=400_000)          # (exact frames, buttons) or None"""
from __future__ import annotations

import time

import numpy as np

from kartsearch.engine.track import LAP_1, STAND, Track
from kartsearch.engine.world import C, KART
from kartsearch.search import worth
from kartsearch.search.find import PADS

POINT = np.dtype([("x", "i4"), ("y", "i4"), ("way", "i4"), ("left", "f4")])
PLAN = np.dtype([(n, "i4") for n in "pads guides hold frame last pieces size fades".split()] + [(n, "f4") for n in "side way slip v charge steer far turned noise best".split()] + [("end", "i4"), ("mask", "u4"), ("off", "f4", 6)])
GO = len(KART) + 1                      # numbers of a kart with its lead
OFTEN = 50                              # so many steps, then the buttons of drives that did not go on are forgotten
CELLS = dict(side=.5, way=256., slip=512., v=4., charge=2., steer=256.)
BINS, NOBODY = 1 << 15, 2 ** 64 - 1


class Wide:
    """tries: how many it has made."""

    def __init__(self, track: Track, laps: int = 5, say=None):
        self.track, self.laps, self.xp, self.say, self.card, self.tries = track, laps, track.xp, say or (lambda *_: None), track.program("wide.h"), 0
        self.card.put("PADS", np.concatenate([PADS, np.zeros(32 - len(PADS), "u1")]))
        table = worth.table(int(track.world["limit"]), self.xp)
        self.card.put("LEFT", table.get())
        self.values = table.ravel().get()

    def run(self, pads: bytes, guides=(), karts: int = 400_000, hold: int = 2, far: float = .03, turned: float = .03, window: float = 4, noise: float = 0, fades: int = 100, seed: int = 0, start: int = STAND, slots: int = 22,
            **cells) -> tuple[float, bytes] | None:
        """pads: the known drive. guides: other finished drives, whose buttons are tried too, as (buttons, rows). karts: how many go on after each step. hold: frames that a row is held.
        window: frames that a kart may be behind the best one; the cells grow until all these karts have room.
        far, turned: frames that a pixel beside the known drive costs, and a degree of another direction. noise: frames by which small cells are judged wrongly, at random."""
        xp, rng, call, track = self.xp, np.random.default_rng(seed), self.card.call, self.track
        k = track.drive(pads)
        end = track.finish(k, self.laps)
        k, start = k[:int(end) + 2], max(start, STAND)
        yard = np.zeros(len(k), POINT)
        yard["x"], yard["y"], yard["way"], yard["left"] = k[:, C["x"]], k[:, C["y"]], k[:, C["way"]], self.values[worth.index(k)]
        # what is tried besides the fixed button rows: this drive, the same place in its other laps, and other drives
        size, lap = len(k) + 60, k[:, C["lap"]]
        rows = [(np.frombuffer(bytes(pads), "u1"), k)] + [(np.frombuffer(bytes(p), "u1"), q) for p, q in guides]
        table = np.ones((len(rows) + self.laps, size), "u1")
        for g, (p, _) in enumerate(rows):
            table[g, :min(len(p), size)] = p[:size]
        table[len(rows):] = table[0]
        Y, now = xp.asarray(yard.view("u1").reshape(-1)), xp.asarray(np.append(k[start], 0)[None].astype("i4"))
        plan, n, before, best, began = np.zeros(1, PLAN), 1, [], 0.0, time.time()
        begins = [int(np.argmax(lap >= LAP_1 + i)) for i in range(self.laps)]
        for name, value in dict(pads=len(PADS), guides=len(table), hold=hold, frame=start, last=LAP_1 + self.laps, pieces=len(k) - 1, size=size, fades=fades, far=far, turned=turned, noise=noise, end=int(end),
                                mask=(1 << slots) - 1, **(CELLS | cells)).items():
            plan[name] = value
        all_, shift, T = len(PADS) + len(table), np.zeros(len(table), "i4"), xp.asarray(table.ravel())
        scale, sizes, me = 1.0, CELLS | cells, 0
        cells_, bins = xp.empty(1 << slots, "u8"), xp.empty(BINS, "u4")
        while plan["frame"][0] < end + 40:
            f = int(plan["frame"][0]) + int(best)
            here = max(sum(b <= f for b in begins) - 1, 0)
            for i in range(self.laps):
                shift[len(rows) + i] = begins[i] - begins[here]
            for g, (_, q) in enumerate(rows[1:], 1):    # where is another drive when it is at the place of this one?
                at = min(f, len(k) - 1)
                lo, hi = max(at + shift[g] - 60, 0), min(at + shift[g] + 60, len(q))
                off = np.hypot(*((q[lo:hi, c] - k[at, c]) / 65536 for c in (0, 1))) if lo < hi else np.array([1e9])
                shift[g] = lo + int(off.argmin()) - at if off.min() < 60 else shift[g]
            plan["off"], plan["best"] = rng.random(6), best
            for name, value in sizes.items():
                plan[name] = value * scale
            P, S = xp.asarray(plan.view("u1").copy()), xp.asarray(shift)
            with self.card.work():
                cells_.fill(0), bins.fill(0)
                done, m = xp.full(1, NOBODY, "u8"), xp.zeros(1, "u4")
            call("grow", n * all_, np.int32(n * all_), P, now, Y, T, S, cells_, done)
            self.tries += n * all_
            over = int(done[0])
            if over != NOBODY:
                who = over & 0xFFFFFFFF
                pressed = xp.empty((1, hold), "u1")
                call("keep", 1, np.int32(1), P, now, Y, T, S, xp.asarray(np.array([who], "u4")), xp.empty((1, GO), "i4"), xp.empty(1, "f4"), pressed)
                out, i = [pressed.get()[0]], who // all_
                for parents, what in before[::-1]:
                    out.append(what[i].get() if hasattr(what, "get") else what[i])
                    i = int(parents[i])
                drive = bytes(pads[:start]) + b"".join(p.tobytes() for p in out[::-1]) + b"\1" * 40
                return track.finish(track.drive(drive), self.laps), drive
            call("sorted", 1 << slots, np.int32(1 << slots), cells_, bins)
            most = np.cumsum(bins.get()[::-1])          # karts of at least a worth, from the best bin on
            if not most[-1]:
                return None
            bin_ = max(int(np.searchsorted(most, karts, side="right")) - 1, int(np.argmax(most > 0)))
            near = int(np.argmax(most > 0)) + int(16 * window)
            wanted, bin_ = int(most[min(near, BINS - 1)]), min(bin_, near)
            scale = float(np.clip(scale * np.clip((wanted / (.7 * karts)) ** .25, .8, 1.3), .1, 20))
            room = min(int(most[bin_]), 2 * karts)
            who = xp.empty(room, "u4")
            call("take", 1 << slots, np.int32(1 << slots), cells_, np.uint32(BINS - 1 - bin_), np.uint32(room), m, who)
            with self.card.work():
                who = xp.unique(xp.append(who, xp.uint32(me * all_ + len(PADS))))      # in a fixed order, so that a seed always gives the same drive. The known drive itself always goes on
                me = int((who < me * all_ + len(PADS)).sum())
            n = len(who)
            new, value, pressed = xp.empty((n, GO), "i4"), xp.empty(n, "f4"), xp.empty((n, hold), "u1")
            call("keep", n, np.int32(n), P, now, Y, T, S, who, new, value, pressed)
            before.append(((who // all_).astype("i4"), pressed))
            now, best = new, float(value.max())
            plan["frame"] += hold
            if len(before) % OFTEN == 0:
                with self.card.work():
                    self.forget(before)
                q = now[int(value.argmax())].get()
                self.say("wide", dict(frame=int(plan["frame"][0]), karts=n, lead=best, scale=scale, x=int(q[0]) >> 16, y=int(q[1]) >> 16, end=float(end), seconds=time.time() - began))
        return None

    def forget(self, before: list) -> None:
        """Keeps of all steps only what leads to a drive that still goes on, and moves older steps out of the card's memory."""
        xp = self.xp
        for i in range(len(before) - 1, 0, -1):
            who, what = (xp.asarray(a) for a in before[i])
            old = [xp.asarray(a) for a in before[i - 1]]
            used = xp.zeros(len(old[0]), bool)
            used[who] = True
            if bool(used.all()):
                break
            before[i] = (xp.cumsum(used) - 1).astype("i4")[who], what
            before[i - 1] = old[0][used], old[1][used]
        for i in range(max(len(before) - 2 * OFTEN, 0), max(len(before) - OFTEN, 0)):
            before[i] = tuple(a.get() if hasattr(a, "get") else a for a in before[i])
