"""The time between two runs, place by place: not after the same number of frames, but at the same point of the way round.

A way is an array with the kart's x and y (quarter pixels) in every frame from GO on; crossings are the frames in which the laps ended."""
from __future__ import annotations

import numpy as np

from kartsearch.core import times

WINDOW = 90             # frames of run A that run B may gain within one of its own frames


def matching(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """For every frame of B: the frame of A (with its fraction) at which A was nearest to the same place. It only goes forward."""
    a, b = a[:, :2].astype("f8"), b[:, :2].astype("f8")
    out, at = np.zeros(len(b)), 0.0
    for j, p in enumerate(b):
        lo, hi = int(at), min(int(at) + WINDOW, len(a) - 1)
        i = lo + int(((a[lo:hi + 1] - p) ** 2).sum(1).argmin())
        best, where = None, float(i)
        for s in (i - 1, i):                    # between two frames: the nearest point of the piece of way before and after
            if 0 <= s < len(a) - 1:
                step = a[s + 1] - a[s]
                length = float((step ** 2).sum())
                t = float(np.clip((p - a[s]) @ step / length, 0, 1)) if length else 0.0
                far = float(((a[s] + t * step - p) ** 2).sum())
                if best is None or far < best:
                    best, where = far, s + t
        at = max(at, where)
        out[j] = at
    return out


def compare(a: np.ndarray, a_crossings, b: np.ndarray, b_crossings) -> dict:
    """gap: frames that B is behind A (below zero: ahead). One entry for every tenth of the way of every lap of A."""
    laps = min(len(a_crossings), len(b_crossings))
    a, b = a[:int(np.ceil(a_crossings[laps - 1])) + 1], b[:int(np.ceil(b_crossings[laps - 1])) + 1]
    reached = matching(a, b)
    frames_b = np.arange(len(b))
    keep = np.concatenate([[True], np.diff(reached) > 1e-9])            # when did B first get to each point of A?
    way = np.concatenate([[0], np.cumsum(np.minimum(np.hypot(*np.diff(a[:, :2].astype("f8"), axis=0).T), 64))])         # a lift back onto the track is not way
    index = np.arange(len(a), dtype="f8")
    out, before, start = [], 0.0, 0.0
    for lap in range(laps):
        end = float(a_crossings[lap])
        s0, s1 = np.interp([start, end], index, way)
        for tenth in range(1, 11):
            i = end if tenth == 10 else float(np.interp(s0 + (s1 - s0) * tenth / 10, way, index))
            if tenth == 10:
                gap = float(b_crossings[lap]) - end             # the end of a lap is known exactly from the game
            elif i <= reached[-1]:
                gap = float(np.interp(i, reached[keep], frames_b[keep])) - i
            else:
                gap = None
            change = None if gap is None or before is None else gap - before
            out.append(dict(lap=lap + 1, tenth=tenth, frame=round(i, 2), gap=_round(gap), seconds=_round(None if gap is None else gap * times.SECONDS),
                            change=_round(change), change_seconds=_round(None if change is None else change * times.SECONDS)))
            before = gap
        start = end
    total = float(b_crossings[laps - 1]) - float(a_crossings[laps - 1])
    mean = []
    for tenth in range(1, 11):          # the same tenth, added over all laps
        got = [p["change"] for p in out if p["tenth"] == tenth and p["change"] is not None]
        mean.append(dict(tenth=tenth, change=_round(sum(got)) if got else None, change_seconds=_round(sum(got) * times.SECONDS) if got else None))
    return dict(laps=laps, total=_round(total), total_seconds=_round(total * times.SECONDS), points=out, tenths=mean)


TOLD = 320              # quarter pixels: a run that is further from the best run than this at a place took another way there, so its time there says nothing about it


def pieces(a: np.ndarray, a_crossings, b: np.ndarray, b_crossings) -> list[float | None]:
    """The frames that B needed for every tenth of every lap of A, place by place. None where B cannot be told to be at that place."""
    got = compare(a, a_crossings, b, b_crossings)
    times_, ends = [0.0], [(0.0, 0.0)]
    for point in got["points"]:
        at = None if point["gap"] is None else point["frame"] + point["gap"]
        if at is not None and point["tenth"] != 10:         # the end of a lap comes from the game and needs no look at the place
            here = np.array([np.interp(point["frame"], np.arange(len(a)), a[:, i]) for i in (0, 1)])
            there = np.array([np.interp(at, np.arange(len(b)), b[:, i]) for i in (0, 1)])
            if np.hypot(*(here - there)) > TOLD:
                at = None
        times_.append(at)
    return [None if y is None or x is None or y <= x else y - x for x, y in zip(times_, times_[1:])]


def _round(v):
    return None if v is None else round(float(v), 3)
