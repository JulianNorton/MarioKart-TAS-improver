"""Does our copy of the rules drive a map exactly like the real game?

    check(starts, rom, "gv1", "dkjr")       # {"equal": ..., "first": ..., ...}; it also lies in data/maps/<map>.json

Several drives go round on their own; others follow one of them for a while and then press buttons at random, so that karts also get to walls, slow ground and edges. The real game
drives the same buttons, and every frame is compared: place, speed, direction, state and lap. A drive is compared as long as our copy says that the kart drives: after a fall, or in a
state that it does not know, it means nothing. "equal" says only that these drives were equal. The kinds of ground that none of them touched stand beside it."""
from __future__ import annotations

import hashlib
import shutil
import time
from collections import Counter
from pathlib import Path

import numpy as np

from kartsearch.core import maps, store
from kartsearch.core.runs import COUNTDOWN, STANDARD
from kartsearch.engine.track import Track
from kartsearch.engine.world import C

FORMAT = 1
VALUES = {"x": 0xFFFFFFFF, "y": 0xFFFFFFFF, "lap": 0xFF, "speed": 0xFFFF, "direction": 0xFFFF, "state": 0xFFFF}
OVER = {1: "it fell off the road", 2: "a state that our copy does not know", 3: "it was hit"}
WILD = 400                              # frames with buttons at random


def version() -> str:
    """A hash of the rules: a result holds only for them."""
    h, here = hashlib.sha256(), Path(__file__).resolve().parents[1] / "engine"
    for p in sorted([*here.glob("*.h"), *here.glob("*.py")]):
        h.update(p.name.encode() + p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:12]


def of_game(rows) -> dict[str, np.ndarray]:
    """The values of the emulator's trace (player.lua, row): frame, x high and low, y high and low, lap, -, speed, direction, state."""
    t = np.asarray(rows, "i8").reshape(-1, 10)
    return dict(frame=t[:, 0], x=t[:, 1] << 16 | t[:, 2], y=t[:, 3] << 16 | t[:, 4], lap=t[:, 5], speed=t[:, 7], direction=t[:, 8], state=t[:, 9])


def of_copy(rows: np.ndarray) -> dict[str, np.ndarray]:
    k = rows.astype("i8")
    return dict(x=k[:, C["x"]], y=k[:, C["y"]], lap=k[:, C["lap"]], speed=k[:, C["v"]] >> 16, direction=k[:, C["way"]], state=k[:, C["state"]])


def compare(rows: np.ndarray, trace) -> tuple[int, dict | None]:
    """Frames that were compared, and the first difference: frame, value, game, copy."""
    game, ours = of_game(trace), of_copy(rows)
    over = np.flatnonzero(rows[:, C["dead"]])
    last = min([len(rows), *over[:1]])
    use = game["frame"] < last
    at = game["frame"][use]
    first = None
    for name, whole in VALUES.items():
        wrong = np.flatnonzero((game[name][use] ^ ours[name][at]) & whole)
        if len(wrong) and (first is None or at[wrong[0]] < first["frame"]):
            first = dict(frame=int(at[wrong[0]]), value=name, game=int(game[name][use][wrong[0]]) & whole, copy=int(ours[name][at[wrong[0]]]) & whole)
    return int(use.sum()), first


def wild(rng: np.random.Generator, frames: int = WILD) -> bytes:
    """Buttons at random, each row held for a while. Mostly with gas, or the kart would only stand."""
    out = b""
    while len(out) < frames:
        pad = int(rng.random() < .85) | int(rng.choice([0, 4, 8])) | int(rng.choice([0, 0, 16, 32])) | 2 * int(rng.random() < .06)
        out += bytes([pad]) * int(rng.integers(2, 40))
    return out[:frames]


def grounds(world: np.ndarray, rows: np.ndarray) -> Counter:
    """On which kinds of ground a drive was."""
    x, y = rows[:, C["x"]] >> 19, rows[:, C["y"]] >> 19
    on = (rows[:, C["dead"]] == 0) & (rows[:, C["air"]] == 0) & (x >= 0) & (x < 128) & (y >= 0) & (y < 128)
    return Counter(np.asarray(world["ground"]).reshape(-1)[y[on] * 128 + x[on]].tolist())


def drives(track: Track, count: int, seed: int, finder=None) -> list[tuple[str, bytes]]:
    """(what it is, buttons): some that go round, and others that leave them at a place further on each time."""
    from kartsearch.search.find import Finder
    if count <= 0:
        return []
    rng, finder, good = np.random.default_rng(seed), finder or Finder(track), []
    for n in range(min(3, count)):
        got = finder.run(laps=2, karts=20_000, fear=2, noise=n * 2, seed=seed + n)
        if got:
            good.append(got[0][1])
    if not good:
        return []
    out = [(f"goes round, line {n + 1}", p) for n, p in enumerate(good)][:count]
    extra = count - len(out)
    for n in range(extra):
        line = good[n % len(good)]
        at = int(len(line) * (n + rng.random()) / extra)
        out.append((f"follows line {n % len(good) + 1} for {at} frames, then buttons at random", line[:at] + wild(rng)))
    return out


def check(starts, rom: bytes, map_: str, driver: str = "dkjr", count: int = 12, seed: int = 1, folder: Path | None = None, say=lambda text: None, share=1.0) -> dict:
    """Compares, and writes data/maps/<map>.json."""
    began, start = time.time(), starts.get(map_, driver)
    track = Track(starts.memory(map_, driver, STANDARD), rom, share=share)
    out = dict(format=FORMAT, map=map_, driver=driver, rules=version(), made=time.strftime("%Y-%m-%d %H:%M:%S"), equal=None, drives=[], frames=0, first=None)
    seen = Counter()
    try:
        todo = drives(track, count, seed)
    except ValueError as error:
        todo, out["why"] = [], str(error)
    for idx, (what, pads) in enumerate(todo, 1):
        say(f"Running drive {idx} of {len(todo)}: {what}")
        rows = track.drive(pads)
        got = starts.emulator.play([maps.buttons(p) for p in STANDARD + pads], COUNTDOWN, state=start.state)
        frames, first = compare(rows, got["trace"])
        if got.get("folder"):
            shutil.rmtree(got["folder"], ignore_errors=True)
        over = np.flatnonzero(rows[:, C["dead"]])
        end = OVER.get(int(rows[over[0], C["dead"]]), "?") if len(over) else "it drove to the end"
        seen += grounds(track.world, rows)
        out["drives"].append(dict(what=what, compared=frames, end=end, first=first))
        out["frames"] += frames
        if first and (out["first"] is None or first["frame"] < out["first"]["frame"]):
            out["first"] = first | dict(drive=len(out["drives"]))
        first_note = f"first difference in frame {first['frame']}: {first['value']}" if first else "all equal"
        say(f"{len(out['drives'])} of {len(todo)}: {what}: {frames} frames compared, {first_note}; {end}")
    there = Counter(np.asarray(track.world["ground"]).reshape(-1).tolist())
    out["ground"] = dict(touched={f"{g:#04x}": n for g, n in sorted(seen.items())}, never_touched=[f"{g:#04x}" for g in sorted(there) if g not in seen and not g & 0x80])
    if out["drives"]:
        out["equal"] = out["first"] is None
    elif "why" not in out:
        out["why"] = "Our copy found no way round, so nothing was compared"
    out["seconds"] = round(time.time() - began, 1)
    store.write((folder or store.folder()) / "maps" / f"{map_}.json", out)
    return out
