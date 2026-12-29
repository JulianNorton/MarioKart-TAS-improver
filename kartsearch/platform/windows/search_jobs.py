"""Jobs of the emulator that only the search needs. They stand apart from emulator.py and player.lua because those belong to the judge's version: a change there voids all verdicts, a change here none.

    at_go(emulator, start.state, patterns)     # the kart's memory at GO for many countdowns"""
from __future__ import annotations

import shutil
from pathlib import Path

from kartsearch.platform.windows.emulator import COUNTDOWN, EmulatorError, _state

HERE = Path(__file__).resolve().parent
KART, HASH = 256, 32


def _common(a, b) -> int:
    """How many frames two patterns begin with in common."""
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def plan(patterns: list[list[int]]) -> list[tuple[int, list[int]]]:
    """For every pattern: the frame from which it has to be played, because all before is like the one before it, and the frames at which a state must be kept for those after it."""
    shared, out = [_common(a, b) for a, b in zip(patterns, patterns[1:])] + [0], []
    for i in range(len(patterns)):
        begin, keep, least = shared[i - 1] if i else 0, [], COUNTDOWN + 1
        for later in shared[i:]:
            if later <= begin:              # that state is there already, and nobody later needs a deeper one
                break
            if later < least:
                least = later
                keep.append(later)
        out.append((begin, keep))
    return out


def at_go(emulator, state, patterns) -> list[tuple[bytes, bytes]]:
    """patterns: the buttons (words as for play()) of all frames of the countdown. Gives for each, in their order, the kart's memory at GO ($1000 to $10FF) and the hash (SHA-256) of the whole
    work RAM. That is the moment of play()'s go.ram. Sorted patterns are quicker, because what neighbours have in common is played once."""
    patterns = [list(map(int, p)) for p in patterns]
    if any(len(p) != COUNTDOWN for p in patterns):
        raise ValueError(f"A countdown has {COUNTDOWN} frames")
    if not patterns:
        return []
    file, how = emulator.work / f"plan-{id(patterns)}.txt", _state(state)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("".join(f"{begin};{','.join(map(str, keep))};{','.join(map(str, p[begin:]))}\n" for (begin, keep), p in zip(plan(patterns), patterns)))
    try:
        out = emulator.run_job("at_go", [], script=HERE / "search_jobs.lua", seconds=120 + len(patterns), **how | dict(files={**how["files"], "plan.txt": file}))
    finally:
        file.unlink()
    try:
        raw = (out / "go.bin").read_bytes() if (out / "status.txt").exists() else b""
        if len(raw) != len(patterns) * (KART + HASH):
            raise EmulatorError("BizHawk did not finish the countdowns")
        return [(raw[i:i + KART], raw[i + KART:i + KART + HASH]) for i in range(0, len(raw), KART + HASH)]
    finally:
        shutil.rmtree(out, ignore_errors=True)
