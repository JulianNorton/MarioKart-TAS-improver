"""The start of a race on every map with every driver: the emulator makes it once, from power-on, and the files stay on this computer.

    s = Starts(folder, emulator)
    s.get("rr", "dkjr")                     # the countdown state, the map's picture and the way there
    s.memory("rr", "dkjr", countdown)       # the console's memory at GO after these buttons in the countdown"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from kartsearch.core import maps, picture
from kartsearch.core.runs import COUNTDOWN, STANDARD

VERSION = 2


@dataclass
class Start:
    folder: Path
    way: list[int]          # the buttons from power-on until the countdown state
    map: int
    driver: int

    @property
    def state(self) -> tuple[Path, int, int]:
        """As the emulator wants it."""
        return self.folder / "countdown.State", self.map, self.driver

    @property
    def picture(self) -> Path:
        return self.folder / "map.png"


class Starts:
    def __init__(self, folder, emulator):
        self.folder, self.emulator = Path(folder).resolve(), emulator

    def _key(self) -> str:
        """The files hold for this ROM and this emulator only."""
        h = hashlib.sha256(f"{VERSION}".encode())
        for p in (self.emulator.rom, self.emulator.core):
            h.update(self.emulator.sha256(p).encode())
        return h.hexdigest()[:12]

    def get(self, map_: str, driver: str, wait: int = 0) -> Start:
        """wait: frames that the last menu is left alone longer than usual. The game's random numbers go on meanwhile."""
        folder = self.folder / self._key() / (f"{map_}-{driver}" + (f"-w{wait}" if wait else ""))
        way = maps.way(map_, driver)
        way = way[:-2] + [0] * wait + way[-2:]
        info = folder / "start.json"
        if not info.is_file():
            got = self.emulator.start(way)
            if got["map"] != maps.MAPS[map_].number or got["driver"] != maps.DRIVERS[driver].number:
                raise RuntimeError("The menus led to another map or driver")
            part = folder.with_name(folder.name + f".{os.getpid()}.part")
            shutil.rmtree(part, ignore_errors=True)
            part.mkdir(parents=True)
            shutil.copy(got["state"], part / "countdown.State")
            (part / "map.png").write_bytes(picture.png(picture.track(got["vram"].read_bytes(), got["cgram"].read_bytes())))
            (part / "start.json").write_text(json.dumps(dict(frames=got["frames"])), encoding="utf-8")
            shutil.rmtree(got["folder"], ignore_errors=True)
            if not folder.exists():
                os.replace(part, folder)
        frames = json.loads(info.read_text(encoding="utf-8"))["frames"]
        return Start(folder, way + [0] * (frames - COUNTDOWN), maps.MAPS[map_].number, maps.DRIVERS[driver].number)

    def memory(self, map_: str, driver: str, countdown: bytes = STANDARD, wait: int = 0) -> bytes:
        start = self.get(map_, driver, wait)
        file = start.folder / f"go-{hashlib.sha256(countdown).hexdigest()[:12]}.ram"
        if not file.is_file():
            got = self.emulator.play([maps.buttons(p) for p in countdown], COUNTDOWN, state=start.state)
            shutil.rmtree(got["folder"], ignore_errors=True)
            if (got["ram"][0x124], got["ram"][0x1012]) != (maps.MAPS[map_].number, maps.DRIVERS[driver].number):
                raise RuntimeError("The emulator did not reach the start of this race")
            part = file.with_suffix(f".{os.getpid()}.part")
            part.write_bytes(got["ram"])
            os.replace(part, file)
        return file.read_bytes()
