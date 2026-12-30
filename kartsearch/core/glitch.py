"""Glitch drivers: starts of races that the game does not offer. Buttons alone lead there, from power-on; nothing is changed in the game or in the emulator.

Player 2 crosses the start line backwards 138 times in a two-player race. The lap counter runs over and a lap time lands on player 1's driver number. After that the menu of the drivers reaches places
outside its list. What the game finds there it takes for a kart ("Mr. Barcode"). At one place the menu also writes to an address that a random number gives; at the right number it turns on a test switch
that was left in the game: then L, pressed once in the countdown, puts every kart into its last lap ("instant"). The long way is played once; its end is kept for all maps.
These races stand apart: the judge is not asked, and the search refuses them.
This lies beside starts.py because that file belongs to the judge: a change there would make every verdict old."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np

from kartsearch.core import maps, picture, starts
from kartsearch.core.runs import COUNTDOWN

SCRIPT = Path(__file__).resolve().parents[1] / "platform/windows/glitch.lua"
WHY = "A race with this driver uses a glitch of the menu, so it does not count beside the normal ones. The run is kept and can be watched"


def drive(run, starts_: "Starts") -> tuple:
    """The real game drives the run once, from the countdown. Gives the run with the frames in which its laps end, an answer in the shape of the judge's (never verified), and the way of the kart."""
    got = starts_.emulator.play(run.words() + [0] * 2, COUNTDOWN, state=starts_.get(run.map, run.driver, run.wait).state)
    if got.get("folder"):
        shutil.rmtree(got["folder"], ignore_errors=True)
    trace = got["trace"][:len(run.buttons)]
    laps = [next((row[0] for row in trace if row[5] >= 129 + i), None) for i in range(run.laps)]
    rows = np.asarray(got["trace"], "i8")[:len(run.buttons)]
    way = np.stack([rows[:, 1] << 2 | rows[:, 2] >> 14, rows[:, 3] << 2 | rows[:, 4] >> 14, rows[:, 7], rows[:, 9] == 0x12], 1).clip(0, 65535)
    way = np.concatenate([way[:1], way])            # row 0 is GO itself
    if run.driver == "instant":
        # The switch skips laps; only the transition to the game's finish is real.
        finish = next((row[0] for row in trace if row[5] >= 133), None)
        run = replace(run, crossings=[])
        if run.laps != 5 or finish is None:
            return run, dict(verdict="refused", kind="glitch", reason="No five-lap game finish was observed for this run. " + WHY, frame=None), way
        from kartsearch.core import times
        return run, dict(verdict="refused", kind="glitch", reason=f"The real game finishes it in {times.total(finish)} ({finish} frames). " + WHY, frame=finish), way
    if None in laps:
        return run, dict(verdict="refused", kind="glitch", reason="In the real game this run does not reach the finish. " + WHY, frame=None), way
    run = replace(run, crossings=[float(n) for n in laps])
    return run, dict(verdict="refused", kind="glitch", reason=f"The real game finishes it in {run.time} ({run.frames} frames). " + WHY, frame=None), way


class Starts(starts.Starts):
    def __init__(self, folder: Path, emulator, say=None):
        super().__init__(folder, emulator)
        self.say = say or (lambda text: None)

    def get(self, map_: str, driver: str, wait: int = 0) -> starts.Start:
        if driver in maps.KARTS and hasattr(self.emulator, "run_job"):
            self._make(map_, driver, wait)
        return super().get(map_, driver, wait)

    def _menu(self, name: str, words: list[int], text: str, before: Path | None = None) -> Path:
        """A state in the menus after these buttons. Its name says which buttons they are, so after a change of the buttons it is made again."""
        file = self.folder / self._key() / f"{name}-{hashlib.sha256(repr((before and before.name, words)).encode()).hexdigest()[:12]}.State"
        if not file.is_file():
            self.say(text)
            out = self.emulator.run_job("glitch", words, script=SCRIPT, menu=True, **(dict(files={"menu.State": before}, state="menu.State") if before else {}))
            _keep(out / "menu.State", file)
            shutil.rmtree(out, ignore_errors=True)
        return file

    def _make(self, map_: str, driver: str, wait: int) -> None:
        folder = self.folder / self._key() / (f"{map_}-{driver}" + (f"-w{wait}" if wait else ""))
        way, long = maps.way(map_, driver), len(maps.glitch_opening())
        kart = long + len(maps.glitch_presses(driver))
        way = way[:-2] + [0] * wait + way[-2:]
        made = hashlib.sha256(repr(way).encode()).hexdigest()
        if (folder / "start.json").is_file():
            if json.loads((folder / "start.json").read_text(encoding="utf-8")).get("way") == made:
                return
            shutil.rmtree(folder)
        slow = "The first time with a glitch driver: the emulator plays about an hour of menus and races from power-on. That takes some minutes"
        menu = self._menu(f"glitch-{driver}", way[long:kart], slow, self._menu("glitch-menu", way[:long], slow))
        out = self.emulator.run_job("glitch", way[kart:], script=SCRIPT, files={"menu.State": menu}, state="menu.State", countdown=COUNTDOWN)
        try:
            frames, number, chosen = map(int, (out / "start.txt").read_text().split())
            if (number, chosen) != (maps.MAPS[map_].number, maps.KARTS[driver]["kart"]):
                raise RuntimeError("The menus led to another map or driver")
            part = folder.with_name(folder.name + f".{os.getpid()}.part")
            shutil.rmtree(part, ignore_errors=True)
            part.mkdir(parents=True)
            shutil.copy(out / "countdown.State", part)
            (part / "map.png").write_bytes(picture.png(picture.track((out / "vram.bin").read_bytes(), (out / "cgram.bin").read_bytes())))
            (part / "start.json").write_text(json.dumps(dict(frames=frames, way=made)), encoding="utf-8")
            if not folder.exists():
                os.replace(part, folder)
        finally:
            shutil.rmtree(out, ignore_errors=True)


def _keep(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(f".{os.getpid()}.part")
    shutil.copy(source, part)
    os.replace(part, target)
