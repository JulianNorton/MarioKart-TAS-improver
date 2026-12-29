"""Shortcuts: places that are near each other on the map, but far apart along the road.

    places(world)                           # where they are, and how much way each of them would save
    attempt(finder, run, rows, place)       # the same short searches with and without it, from the same karts of a run

Nothing about a map is known beforehand. Whether a place can be driven only shows when somebody drives there: `places` is a list of questions, not of answers."""
from __future__ import annotations

import heapq
import time
from math import hypot

import numpy as np

from kartsearch.engine.track import LAP_1
from kartsearch.engine.world import C
from kartsearch.search import field

SIDE, FAR = field.SIDE, field.FAR
SLOWER = 0x14                           # ground whose number ends with this or more brakes the kart
LONGEST = 300                           # pixels of the longest way across that is asked about
WORTH = 40                              # pixels that a place has to save
MOVES = [(a, b, 4 * hypot(a, b)) for a in range(-2, 3) for b in range(-2, 3) if max(abs(a), abs(b)) == 1 or abs(a) + abs(b) == 3]


def squares(world: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For every square of 4 pixels: is it a wall, does it hold a kart, and is it good road?"""
    g = np.repeat(np.repeat(np.asarray(world["ground"]).reshape(128, 128), 2, 0), 2, 1)
    wall = (g & 0x80) > 0
    holds = ~wall & (g >= field.ROAD) & ((g & 0xF0) != 0x20)
    return wall, holds, holds & ((g & 0x1E) < SLOWER)


def distances(world: np.ndarray, may: np.ndarray, aims: list[tuple[int, int, float]] | None = None) -> np.ndarray:
    """[y][x]: how far it is over the squares `may` to the line, or to `aims` (x, y, what is left from there). Nobody goes over the line where laps count."""
    line, out = int(world["line"]) // 4, np.full((SIDE, SIDE), FAR)
    marked = np.repeat(np.repeat(np.asarray(world["zone"]) >> 7, 4, 0), 4, 1).astype(bool)
    todo = [(0.0, int(x), line) for x in np.flatnonzero(marked[line] & may[line])] if aims is None else [(float(d), x, y) for x, y, d in aims]
    for d, x, y in todo:
        out[y, x] = min(out[y, x], d)
    heapq.heapify(todo)
    while todo:
        d, x, y = heapq.heappop(todo)
        if d > out[y, x]:
            continue
        for a, b, far in MOVES:
            u, v = x + a, y + b
            if 0 <= u < SIDE and 0 <= v < SIDE and may[v, u] and d + far < out[v, u] - 1e-6 and not ((y < line) != (v < line) and (marked[y, x] or marked[v, u])):
                out[v, u] = d + far
                heapq.heappush(todo, (d + far, u, v))
    return out


def hop(world: np.ndarray) -> float:
    """Pixels that the longest hop goes: at the limit with a full boost, as long as it is in the air."""
    return field.FLIGHT * (int(world["limit"]) + 192) / 256


def places(world: np.ndarray, most: int = 12) -> list[dict]:
    """The places, the one that saves most first: from and to in pixels, the pixels between them, the pixels of road that they save, the longest stretch with nothing under the kart, and
    whether a hop goes that far."""
    wall, holds, road = squares(world)
    along, line = distances(world, road), int(world["line"]) // 4
    marked = np.repeat(np.repeat(np.asarray(world["zone"]) >> 7, 4, 0), 4, 1).astype(bool)
    edge = road & (along < FAR / 2) & ~(np.roll(road, 1, 0) & np.roll(road, -1, 0) & np.roll(road, 1, 1) & np.roll(road, -1, 1))
    y, x = np.nonzero(edge)
    found = []
    for n in range(48):                         # from every edge of the road in this direction, all at once
        a, b, on = np.cos(n * np.pi / 24), np.sin(n * np.pi / 24), np.ones(len(x), bool)
        left, empty, worst = np.zeros(len(x), bool), np.zeros(len(x), int), np.zeros(len(x), int)
        for step in range(1, LONGEST // 4 + 1):
            u, v = np.round(x + a * step).astype(int), np.round(y + b * step).astype(int)
            on &= (u >= 0) & (u < SIDE) & (v >= 0) & (v < SIDE)
            u, v = np.where(on, u, 0), np.where(on, v, 0)
            on &= ~wall[v, u] & ~(((y < line) != (v < line)) & (marked[y, x] | marked[v, u]))
            there = on & road[v, u]
            saves = along[y, x] - along[v, u] - 4 * step
            for i in np.flatnonzero(there & left & (saves >= WORTH) & (along[v, u] < FAR / 2)):
                found.append((float(saves[i]), int(x[i]), int(y[i]), int(u[i]), int(v[i]), 4 * step, 4 * int(worst[i])))
            on &= ~(there & left)               # good road again: this line is over
            left |= on & ~road[v, u]
            empty = np.where(on & ~holds[v, u], empty + 1, 0)
            worst = np.maximum(worst, empty)
    out = []
    for f in sorted(found, reverse=True):
        if all(hypot(f[1] - o[1], f[2] - o[2]) > 26 or hypot(f[3] - o[3], f[4] - o[4]) > 26 for o in out):          # one of a group that lies together
            out.append(f)
    pace, reach = int(world["limit"]) / 256, hop(world)
    near = [f for f in out if f[6] <= reach][:most]                             # these can be tried; of the others only the best few, so that nobody has to ask about them
    keep = sorted(near + [f for f in out if f[6] > reach][:4], reverse=True)
    return [dict(at=[4 * x + 2, 4 * y + 2], to=[4 * u + 2, 4 * v + 2], pixels=far, saves=round(saves), frames=round(saves / pace, 1), nothing=gap, possible=gap <= reach) for saves, x, y, u, v, far, gap in keep]


def way_through(world: np.ndarray, far: np.ndarray, place: dict) -> np.ndarray:
    """The field of a map (field.py) for somebody who trusts this place: before it the way to it, over it the way across, elsewhere as before."""
    _, holds, _ = squares(world)
    (x, y), (u, v) = ([int(p) // 4 for p in place[k]] for k in ("at", "to"))
    after, out = float(far[v, u]), far.copy()
    out = np.minimum(out, distances(world, holds, [(x, y, after + place["pixels"])]))
    for step in np.arange(0, place["pixels"] / 4 + .1, .5):                     # a strip of 20 pixels across
        s = step / (place["pixels"] / 4)
        for a in range(-2, 3):
            for b in range(-2, 3):
                p, q = int(round(x + (u - x) * s)) + a, int(round(y + (v - y) * s)) + b
                if 0 <= p < SIDE and 0 <= q < SIDE:
                    out[q, p] = min(out[q, p], after + (1 - s) * place["pixels"] + 4 * hypot(a, b))
    return out.astype("f4")


def used(rows: np.ndarray, place: dict, near: float = 36, frames: int = 90) -> bool:
    """Does a drive go from the one end of the place to the other, and not round on the road?"""
    way = rows[:, [C["x"], C["y"]]] / 65536.
    ends = [np.hypot(*(way - place[k]).T) < near for k in ("at", "to")]
    first = np.flatnonzero(ends[0])
    return bool(len(first)) and any(ends[1][f:f + frames].any() for f in first)


def attempt(finder, run, rows: np.ndarray, place: dict, seconds: float = 20, worked=time.monotonic, seed: int = 1) -> dict:
    """Tries a place in lap 2 of a run that finishes, again and again from other beginnings: from its kart some frames before the place, each time the same search as always and with the
    way through. worked(): the seconds of the card so far; it ends after `seconds` of them.

    Gives said ("too far", "already driven", "worked", "slower", "not found"), won: the frames until the end of the lap that the best drive over the place is ahead of the best one that goes
    round, the number of pairs of searches, their seconds, and the buttons of a race when it worked. "not found" says only that these searches did not find a way."""
    if not place["possible"]:
        return dict(said="too far", won=0.0, pads=None, searches=0, seconds=0.0)
    if used(rows, place):
        return dict(said="already driven", won=0.0, pads=None, searches=0, seconds=0.0)
    lap = np.flatnonzero(rows[:, C["lap"]] == LAP_1 + 1)
    way = rows[lap][:, [C["x"], C["y"]]] / 65536.
    near = int(lap[0]) + int(np.hypot(*(way - place["at"]).T).argmin())
    rng, began, n, without, through, fields = np.random.default_rng(seed), worked(), 0, [], [], {}
    while n < 3 or worked() - began < seconds:
        reach = float(rng.choice([48, 72, 100]))
        if reach not in fields:
            finder.look(reach)
            fields[reach] = finder.far, way_through(finder.world, finder.far, place)
        start = max(int(lap[0]), near - int(rng.integers(60, 301)))
        how = dict(laps=2, karts=int(rng.choice([10_000, 30_000])), hold=int(rng.choice([2, 4])), start=rows[start], frame=start, reach=reach, fear=0, noise=float(rng.choice([0, 2, 4])), seed=seed * 1000 + n, enough=1)
        for far in fields[reach]:               # the usual search may go there on its own, and the other one may still go round: only what was driven counts
            if got := finder.run(**how, far=far):
                there = used(np.concatenate([rows[start:start + 1], finder.track.drive(got[0][1], start=rows[start])]), place)
                (through if there else without).append((got[0][0], start, how, got[0][1]))
        n += 1
    out = dict(said="not found", won=0.0, pads=None, searches=n, seconds=round(worked() - began, 1))
    if not through:
        return out
    end, start, how, pads = min(through, key=lambda t: t[0])
    won = min(t[0] for t in without) - end if without else FAR
    if won <= 0:
        return out | dict(said="slower", won=won)
    for far in (fields[how["reach"]][1], fields[how["reach"]][0]):              # the rest of the race: with the way through in every lap, or else only in this one
        if got := finder.run(**how | dict(laps=run.laps), far=far):
            break
    return out | dict(said="worked", won=won, pads=run.buttons[:start] + got[0][1] if got else None)
