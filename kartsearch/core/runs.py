"""A run: a map, a driver and one byte of buttons for every frame. Everything else can be worked out from them again.

The file is JSON, so that people can read and share it. It holds inputs, and remarks about them: when the laps ended, where the run comes from. Remarks are never proof. Whether a run counts
stands in a verdict of the judge, never in here."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import time
import zlib
from dataclasses import asdict, dataclass, field
from math import ceil
from pathlib import Path

from kartsearch.core import maps, times

FORMAT = 1
LONGEST = 60000                 # frames
COUNTDOWN = 163                 # frames before GO in which a run's buttons begin
STANDARD = bytes([0] * 34 + [1] * 129)          # the usual start: nothing for 34 frames, then B


def packed(data: bytes) -> str:
    return base64.b64encode(zlib.compress(data, 9)).decode()


def unpacked(text: str) -> bytes:
    """Text back to bytes, never more than a run can hold: a small file from a stranger could blow up into gigabytes."""
    try:
        whole = zlib.decompressobj()
        data = whole.decompress(base64.b64decode(text, validate=True), LONGEST + 1)
    except (zlib.error, binascii.Error, TypeError) as error:
        raise ValueError(f"The buttons in this file cannot be read: {error}") from None
    if not whole.eof:
        raise ValueError("The buttons in this file are damaged or too many")
    return data


@dataclass
class Run:
    map: str
    driver: str
    laps: int
    countdown: bytes            # the buttons of the 163 frames before GO
    buttons: bytes              # one byte for every frame from GO on: B, Y, Left, Right, R, L, A, X from the lowest bit
    crossings: list[float] = field(default_factory=list)       # remark: the exact frames in which the laps ended, in the tool's own copy of the rules
    source: str = ""            # where it comes from, in words
    parent: str = ""            # the run that it was made from
    made: str = ""              # date and time
    wait: int = 0               # frames that the menus were left alone longer than usual: this changes the game's random numbers

    def __post_init__(self):
        if self.map not in maps.MAPS or self.driver not in maps.DRIVERS:
            raise ValueError("An unknown map or driver")
        if len(self.countdown) != COUNTDOWN or not 1 <= self.laps <= 5 or not 0 < len(self.buttons) < LONGEST or not 0 <= self.wait < 6000:
            raise ValueError("The run is not complete")
        self.crossings = [float(c) for c in self.crossings]
        self.made = self.made or time.strftime("%Y-%m-%d %H:%M:%S")

    @property
    def id(self) -> str:
        return hashlib.sha256(json.dumps([self.map, self.driver, self.laps, self.wait]).encode() + self.countdown + self.buttons).hexdigest()[:16]

    @property
    def exact(self) -> float:
        """The finish in frames, with its fraction."""
        return self.crossings[self.laps - 1] if len(self.crossings) >= self.laps else float("inf")

    @property
    def frames(self) -> int:
        """The finish as the game counts it."""
        return ceil(self.exact)

    @property
    def time(self) -> str:
        return times.total(self.frames)

    def words(self) -> list[int]:
        """The buttons as the game reads them, from the countdown on."""
        return [maps.buttons(p) for p in self.countdown + self.buttons]

    def save(self, folder: Path) -> Path:
        """Writes the run whole or not at all."""
        d = asdict(self) | dict(format=FORMAT, id=self.id, countdown=packed(self.countdown), buttons=packed(self.buttons), crossings=[float(c) for c in self.crossings])
        if self.crossings and len(self.crossings) >= self.laps:
            d |= dict(frames=self.frames, time=self.time, lap_times=times.laps(self.crossings))
        path = Path(folder) / f"{self.frames if self.exact < 1e9 else 'open'}-{self.id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(f".{os.getpid()}.part")
        part.write_text(json.dumps(d, indent=1), encoding="utf-8")
        os.replace(part, path)
        return path


def _run(text: str) -> tuple[dict, Run]:
    """The file's contents, and a run of its inputs alone."""
    try:
        d = json.loads(text)
        if not isinstance(d, dict) or d.get("format") != FORMAT:
            raise ValueError("This is not a run file of this tool")
        numbers = d["laps"], d.get("wait", 0)
        if not (isinstance(d["map"], str) and isinstance(d["driver"], str) and all(type(n) is int for n in numbers)):
            raise ValueError("The run file has values of the wrong kind")
        return d, Run(d["map"], d["driver"], d["laps"], unpacked(d["countdown"]), unpacked(d["buttons"]), wait=d.get("wait", 0))
    except KeyError as missing:
        raise ValueError(f"The run file has no {missing}") from None
    except RecursionError:
        raise ValueError("This is not a run file of this tool") from None


def load(path: Path) -> Run:
    """A run of our own data folder, with its remarks."""
    d, run = _run(Path(path).read_text(encoding="utf-8"))
    run.crossings, run.source, run.parent, run.made = [float(c) for c in d.get("crossings", [])], str(d.get("source", "")), str(d.get("parent", "")), str(d.get("made", ""))
    return run


def imported(text: str) -> Run:
    """A run from the text of a stranger's file: only its inputs count, all remarks are dropped. Raises ValueError with a sentence for people."""
    if len(text) > 1 << 20:
        raise ValueError("This file is too large for a run")
    return _run(text)[1]


def driven(map_: str, driver: str, laps: int, frames, wait: int = 0) -> Run | None:
    """What emulator.drive() gives, as a run: the buttons of the countdown and then up to the finish. None if the finish was not reached."""
    words, end = [w for w, _ in frames], next((i for i, (_, lap) in enumerate(frames) if i >= COUNTDOWN and lap >= 128 + laps), None)
    pads = bytes(maps.pad(w) for w in words[:end + 1]) if end is not None else b""
    return Run(map_, driver, laps, pads[:COUNTDOWN], pads[COUNTDOWN:], source="driven by hand", wait=wait) if pads else None
