"""Everything that the director lets the card do. Tests give the director another bench, which needs no card.

A race begins with its countdown, and with the frames that the menus were left alone: both decide how the console's memory looks at GO. So each has a track of its own."""
from __future__ import annotations

import numpy as np

from kartsearch.core.runs import STANDARD, Run
from kartsearch.engine.track import STAND, Track
from kartsearch.platform import card
from kartsearch.search import launch, shortcuts
from kartsearch.search.find import Finder
from kartsearch.search.polish import LIVES, Polisher


class Bench:
    """tries: how many drives were tried. worked: seconds that the card has worked."""

    def __init__(self, starts, rom: bytes, map_: str, driver: str, laps: int, share=1.0, seed: int = 1):
        self.starts, self.rom, self.map, self.driver, self.laps, self.share = starts, rom, map_, driver, laps, share
        self.tracks, self.polishers, self.finder, self.rng = {}, {}, None, np.random.default_rng(seed)
        self._rows: dict[str, np.ndarray] = {}
        self.learned = None                  # residual added to the worth table, or None until study()
        self.track(STANDARD, 0)

    def track(self, countdown: bytes, wait: int = 0) -> Track:
        key = countdown, wait
        if key not in self.tracks:
            ram = self.starts.memory(self.map, self.driver, countdown, wait) if wait else self.starts.memory(self.map, self.driver, countdown)
            self.tracks[key] = next(iter(self.tracks.values())).after(ram) if self.tracks else Track(ram, self.rom, share=self.share)
        return self.tracks[key]

    @property
    def worked(self) -> float:
        programs = {id(p): p for t in self.tracks.values() for p in t.programs.values()}
        return sum(p.worked for p in programs.values())

    @property
    def tries(self) -> int:
        return sum(p.tries for p in self.polishers.values()) + (self.finder.tries if self.finder else 0)

    def drive(self, countdown: bytes, wait: int, pads: bytes) -> tuple[np.ndarray, list[float]]:
        """The kart in every frame, and the exact frames in which the laps ended, as our copy of the rules has it."""
        t = self.track(countdown, wait)
        rows = t.drive(pads)
        return rows, t.crossings(rows)

    def compare(self, karts: np.ndarray, openings: list[bytes], run: Run, frames: int = 208, seconds: float = 2, beginnings: int = 1) -> np.ndarray:
        """[beginning][start]: by how many frames each of these karts at GO, with these buttons in the first frames after it, is ahead of a finished run after about so many frames. Each gets
        an island of the polisher, which looks for its best way through the beginning of that run. LIVES or less: it did not get through. Small differences are chance: `judge_starts`."""
        track, polisher, out = self.track(run.countdown, run.wait), self.polisher(run), []
        polisher.say = lambda *_: None
        starts = np.array([track.stand(k, o) for k, o in zip(karts, openings)])
        for _ in range(beginnings):
            leads = []
            for part in range(0, len(starts), 128):     # at least 256 chains for each
                some = starts[part:part + 128]
                leads += [lead for _, lead in polisher.improve([run.buttons] * len(some), start=STAND, window=frames, free=frames - 40, seconds=seconds, last=None, begin=some)]
            out.append(leads)
        return np.array(out)

    def launches(self, look: Run | None = None, say=lambda text: None) -> list[dict] | None:
        """The best start timings of this map with this driver, the best first (launch.py). None: nobody has looked yet. look: looks now, with the help of this finished run."""
        if not launch.PROVEN or not hasattr(self.starts.emulator, "run_job"):        # or an emulator that cannot try many countdowns
            return []
        return launch.find(self.starts, self, self.map, self.driver, look, say) if look else launch.known(self.starts, self.map, self.driver)

    def first(self, say, launch: dict | None = None, **how) -> bytes | None:
        """The buttons of a first run, from nothing. launch: with this start timing (launch.py) instead of the usual one."""
        self.finder = self.finder or Finder(self.track(STANDARD, 0))
        self.finder.say = say
        got = self.finder.run(laps=self.laps, start=self.begin(launch), **how)
        return (launch["opening"] if launch else b"") + got[0][1][STAND if launch else 0:] if got else None

    def places(self) -> list[dict]:
        """Where a shortcut might be on this map (shortcuts.py)."""
        return shortcuts.places(self.track(STANDARD, 0).world)

    def attempt(self, run: Run, place: dict) -> dict:
        """Tries one of them."""
        self.finder = self.finder or Finder(self.track(STANDARD, 0))
        self.finder.say = lambda *_: None
        return shortcuts.attempt(self.finder, run, self.track(run.countdown, run.wait).drive(run.buttons), place, worked=lambda: self.worked, seed=int(self.rng.integers(1 << 20)))

    def begin(self, launch: dict | None, wait: int = 0) -> np.ndarray | None:
        if launch is None:
            return None
        track = self.track(launch["countdown"], wait)
        return track.stand(track.at_go, launch["opening"])

    def rows_of(self, run: Run) -> np.ndarray:
        """The kart at every frame. A run's buttons never change, so a guest is driven once."""
        if run.id not in self._rows:
            self._rows[run.id] = self.track(run.countdown, run.wait).drive(run.buttons)
        return self._rows[run.id]

    def improve(self, run: Run, guests: list[Run], say, start: int = STAND, seconds: float = 1, launch: dict | None = None, more=(), **how) -> tuple[bytes, float]:
        """Polishes a run from frame `start` on. Gives the buttons, and by how many frames they are better (LIVES and less: nothing).
        launch: puts the run on another start timing (launch.py). The buttons that come out belong to its countdown.
        more: other drives that match this one up to `start`."""
        polisher = self.polisher(run)
        polisher.say = say
        others = [(g.buttons, self.rows_of(g)) for g in guests]
        (pads, lead), = polisher.improve([run.buttons], others, start=start, seconds=seconds, begin=self.begin(launch, run.wait), more=more, **how)
        if launch:
            pads = launch["opening"] + pads[STAND:]
        return pads, lead

    def line(self, run: Run, guests: list[Run]) -> tuple[bytes, float] | None:
        """One wider search along this run, for a different place to boost, hop or touch. None: nothing faster, or this card cannot."""
        from kartsearch.search.wide import Wide
        wide = Wide(self.track(run.countdown, run.wait), self.laps, seed=int(self.rng.integers(1 << 30)))
        got = wide.run(run.buttons, [(g.buttons, self.rows_of(g)) for g in guests], karts=60_000, hold=2, start=STAND)
        if not got or got[0] is None or got[0] >= run.exact - 1e-3:
            return None
        return got[1], float(run.exact - got[0])

    def study(self, run: Run, say, stop, n: int = 32) -> int:
        """Drives small changes of this run and fits a residual for the worth table. Gives how many of them finished."""
        from kartsearch.search.learn import perturb, residual
        track = self.track(run.countdown, run.wait)
        rows = track.drive(run.buttons)
        end = track.finish(rows, self.laps)
        finishes = []
        if end is not None:
            for i in range(n):
                stop()
                say(i, n)
                trial = track.drive(perturb(run.buttons, self.rng))
                got = track.finish(trial, self.laps)
                if got is not None:
                    finishes.append((trial, float(got)))
            self.learned = residual(rows, float(end), finishes)
        else:
            self.learned = None
        self.polishers.clear()
        return len(finishes)

    def polisher(self, run: Run) -> Polisher:
        key = run.countdown, run.wait
        made = key not in self.polishers
        if made:
            self.polishers[key] = Polisher(self.track(*key), self.laps, seed=int(self.rng.integers(1 << 30)))
            if self.learned is not None:
                self.polishers[key].add_value(self.learned)
        return self.polishers[key]

    def smaller(self, error: BaseException) -> bool:
        """The card's memory was too small: the next try uses less. False: that was not the reason, or it cannot get smaller."""
        if not card().full(error):
            return False
        card().give_back()
        for p in self.polishers.values():
            p.chains = max(p.chains // 2, 4096)
        return True

    @staticmethod
    def lost(error: BaseException) -> bool:
        """The card has failed, and only a new program can go on."""
        return card().lost(error)

    @staticmethod
    def rest() -> None:
        card().give_back()


__all__ = ["Bench", "LIVES", "STAND"]
