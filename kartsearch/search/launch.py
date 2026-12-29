"""The start timing: which buttons in the countdown give the best start?

The rules of our copy begin at GO, so the real game drives the countdown: one job of the emulator tries many patterns, and says for each how the kart is at GO. Patterns that leave
the same kart are one start. Then every start gets an island of the polisher, and all look for the best way through the beginning of the same finished run (Bench.compare): first for 208 frames, then the
best ones for 400. A first search from nothing cannot tell them apart: it misses the best lap 1 by 15 to 30 frames.
A start holds the countdown and the buttons of the first frames after GO: what is held over GO goes on, for example a charge that has begun.
The best few lie beside the map's countdown state in launches.json; new families would begin with them, but the search does not use any of this yet (PROVEN).

    find(starts, bench, "mc1", "dkjr", run) # [{countdown, opening, behind_208, behind_400, least, most, equal, usual}], the best first
    known(starts, "mc1", "dkjr")            # the same from the file, or None when nobody has looked yet"""
from __future__ import annotations

import time

import numpy as np

from kartsearch.core import maps, store
from kartsearch.core.runs import COUNTDOWN, STANDARD, packed, unpacked
from kartsearch.engine.track import STAND
from kartsearch.engine.world import KART_AT, kart

FORMAT = 2
COPIES = 6                              # so many times the usual start goes along then, to see what is only chance
BEGINNINGS = 3                          # of the last comparison
PROVEN = False                          # locked: good and bad starts are told apart, but equal ones were called worse by up to 0.1 frames. The rule with COPIES is meant to repair that and was never tried on the card
B, LEFT, RIGHT, HOP = 1, 4, 8, 16       # bits of a button byte
KEPT = 8                                # so many starts stay in the file
FINAL = 16                              # so many are compared once more, for longer
PAGE = 256                              # bytes of the kart in the console's memory


def press(gas: int, turn: int = 0, turn_at: int = COUNTDOWN, hop_at: int = COUNTDOWN, hop: int = HOP) -> bytes:
    """A pattern: B from frame `gas` on, a direction from `turn_at` on, a shoulder button from `hop_at` on."""
    p = np.zeros(COUNTDOWN, "u1")
    p[gas:] |= B
    p[turn_at:] |= turn
    p[hop_at:] |= hop
    return p.tobytes()


def gases() -> list[bytes]:
    """The first round: only B, from every frame on."""
    return sorted({STANDARD, *(press(g) for g in range(COUNTDOWN + 1))})


def turns(best: list[bytes], step: int = 8) -> list[bytes]:
    """The second round: the best ones of the first round, with a direction and a shoulder button that begin at different times."""
    out = set()
    for p in best:
        gas = p.find(B) if B in p else COUNTDOWN
        for turn in (0, LEFT, RIGHT):
            for turn_at in range(COUNTDOWN - 1, 60, -step) if turn else (COUNTDOWN,):
                for hop_at in (COUNTDOWN, *range(COUNTDOWN - 1, COUNTDOWN - 40, -step)):
                    out.add(press(gas, turn, turn_at, hop_at))
    return sorted(out)


def near(best: list[bytes], by: int = 5) -> list[bytes]:
    """The third round: every button of the best ones begins up to `by` frames earlier or later, the gas one frame."""
    out = set()
    for p in best:
        a = np.frombuffer(p, "u1")
        begin = {bit: int(np.argmax(a & bit > 0)) for bit in (B, LEFT, RIGHT, HOP) if (a & bit).any()}
        turn = next((t for t in (LEFT, RIGHT) if t in begin), 0)
        late = lambda bit, moves: [COUNTDOWN] if bit not in begin else [begin[bit] + m for m in moves if 0 <= begin[bit] + m < COUNTDOWN]
        out |= {press(gas, turn, turn_at, hop_at) for gas in late(B, (-1, 0, 1)) for turn_at in late(turn, range(-by + 1, by, 2)) for hop_at in late(HOP, range(-by, by + 1))}
    return sorted(out)


def karts(ram: bytes, patterns: list[bytes], pages: list[bytes]) -> np.ndarray:
    """The kart at GO after every pattern, as rows of numbers. ram: the memory at GO after any countdown, pages: the bytes of the kart after each pattern."""
    out = []
    for pattern, page in zip(patterns, pages):
        memory = bytearray(ram)
        memory[KART_AT:KART_AT + PAGE] = page[:PAGE]
        memory[0x20:0x22] = maps.buttons(pattern[-1]).to_bytes(2, "little")     # the buttons of the last frame
        out.append(kart(bytes(memory)))
    return np.array(out)


def distinct(rows: np.ndarray) -> list[int]:
    """The first of every group of equal karts."""
    return sorted(np.unique(rows, axis=0, return_index=True)[1].tolist())


def both(some: list[bytes]) -> tuple[list[int], list[bytes]]:
    """Every start with B alone after GO, and with what is held at GO: (number of the start, opening)."""
    out = [(i, o) for i, p in enumerate(some) for o in dict.fromkeys((bytes([B] * STAND), p[-1:] * STAND))]
    return [i for i, _ in out], [o for _, o in out]


def judge_starts(leads: np.ndarray, copies: int = 0, lost: float = -1e8) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """What several beginnings of Bench.compare say: how far each start is behind the best one (the middle, the least, the most of the beginnings), and the noise.
    copies: the last ones are the same start again and again. By as much as they ever differ in one beginning, any two starts can differ by chance: that is the noise. A start is worse only
    when even the least is above it. 1e9: it did not get through in one of the beginnings."""
    bad, n = (leads <= lost).any(0), leads.shape[1] - copies
    same = leads[:, n:][(leads[:, n:] > lost).all(1)] if copies else np.zeros((0, 1))
    noise = float((same.max(1) - same.min(1)).max()) if len(same) else 0.0
    best = int(np.where(bad, -np.inf, np.median(np.where(leads <= lost, -1e9, leads), 0))[:n].argmax())
    behind = leads[:, best:best + 1] - leads
    return *(np.where(bad, 1e9, f(behind, axis=0))[:n] for f in (np.median, np.min, np.max)), noise


def find(starts, bench, map_: str, driver: str, run, say=lambda text: None, play_all=None) -> list[dict]:
    """Tries the patterns, writes launches.json and gives what stands in it. run: any finished run of this map with this driver. play_all(emulator, state, patterns): the job of the emulator."""
    if play_all is None:
        from kartsearch.platform.windows.search_jobs import at_go as play_all
    start, began = starts.get(map_, driver), time.time()
    ram, tried = starts.memory(map_, driver, STANDARD), [STANDARD]
    rows = kart(ram)[None]

    def play(patterns: list[bytes]) -> None:
        nonlocal rows
        new = [p for p in patterns if p not in tried]
        if new:
            pages = [page for page, _ in play_all(starts.emulator, start.state, [[maps.buttons(b) for b in p] for p in new])]
            rows = np.concatenate([rows, karts(ram, new, pages)])
            tried.extend(new)
        fresh = distinct(rows)
        say(f"{len(tried)} patterns of the countdown give {len(fresh)} different starts")

    def race(frames: int, seconds: float, of: list[tuple[int, bytes]] | None = None, beginnings: int = 1) -> tuple:
        if of is None:
            some = distinct(rows)
            which, openings = both([tried[i] for i in some])
            of = [(some[i], o) for i, o in zip(which, openings)]
        copies = [(0, bytes([B] * STAND))] * (COPIES * (beginnings > 1))
        return of, *judge_starts(bench.compare(rows[[i for i, _ in of + copies]], [o for _, o in of + copies], run, frames=frames, seconds=seconds, beginnings=beginnings), len(copies))
    play(gases())
    of, behind, *_ = race(208, 3)
    play(turns(list(dict.fromkeys(tried[of[i][0]] for i in np.argsort(behind) if behind[i] < 1e8))[:4] or [STANDARD]))
    of, behind, *_ = race(208, 3)
    play(near(list(dict.fromkeys(tried[of[i][0]] for i in np.argsort(behind) if behind[i] < 1e8))[:4]))
    of, behind, *_ = race(208, 3)
    order = [int(i) for i in np.argsort(behind, kind="stable") if behind[i] < 1e8]
    plain = bytes([B] * STAND)
    if (usual := next((n for n, (i, o) in enumerate(of) if (rows[i] == rows[0]).all() and o == plain), None)) is not None and usual not in order[:FINAL]:
        order = [*order[:FINAL - 1], usual]             # the usual start always goes along, as the measure
    order = order[:FINAL]
    _, lap, least, most, noise = race(400, 4, [of[i] for i in order], BEGINNINGS)
    out = [dict(countdown=packed(tried[of[i][0]]), opening=list(of[i][1]), behind_208=round(float(behind[i]), 2), behind_400=round(float(l), 2) if l < 1e8 else None,
                least=round(float(a), 2) if l < 1e8 else None, most=round(float(b), 2) if l < 1e8 else None, equal=bool(a <= noise), usual=bool(i == usual)) for i, l, a, b in zip(order, lap, least, most)]
    out.sort(key=lambda d: (d["behind_400"] is None, d["behind_400"] or 0, d["behind_208"]))
    kept = out[:KEPT] + [d for d in out[KEPT:] if d["usual"]]
    store.write(start.folder / "launches.json", dict(format=FORMAT, patterns=len(tried), different=len(distinct(rows)), seconds=round(time.time() - began, 1), noise=round(noise, 2), launches=kept))
    return known(starts, map_, driver)


def known(starts, map_: str, driver: str) -> list[dict] | None:
    """None: nobody has looked yet."""
    try:
        said = store.read(starts.get(map_, driver).folder / "launches.json", {})
        return [d | dict(countdown=unpacked(d["countdown"]), opening=bytes(d["opening"])) for d in said["launches"]] if said.get("format") == FORMAT else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
