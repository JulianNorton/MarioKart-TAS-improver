"""Asks the judge about new best runs while the search goes on. Only the newest one of a line counts: whoever is overtaken while waiting is never asked about.

The game is always right. When it drives a run differently from our copy of its rules, the run is kept with the game's times, and the search does not build on it."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import numpy as np

from kartsearch.core import store
from kartsearch.core.runs import Run
from kartsearch.engine.world import C

UNKNOWN = "unknown memory"               # the kind of refusal that says only: this memory was never seen to change in an honest race
AGAIN = (60, 120, 300, 900, 1800)       # seconds until the next try after trouble with the emulator


@dataclass
class Answer:
    run: Run
    verdict: dict
    parted: int | None                  # the first frame in which our copy was wrong

    @property
    def good(self) -> bool:
        return self.verdict["verdict"] == "verified" and self.parted is None

    @property
    def odd(self) -> bool:
        """Refused only because of unknown memory, although the game drove it to the finish exactly like our copy. It does not count, but the search may go on from it."""
        theirs, ours = self.verdict.get("crossings") or [], self.run.crossings
        return self.verdict["verdict"] == "refused" and self.verdict.get("kind") == UNKNOWN and self.parted is None and len(theirs) == len(ours) > 0 and max(abs(a - b) for a, b in zip(theirs, ours)) < .01


def apart(rows: np.ndarray, trace, frames: int) -> int | None:
    """The first frame in which the game (rows of Judge.trace: frame, x, y, lap ...) and our copy (rows of Track.drive) are not the same. It looks at the first `frames` frames, and only as
    long as the kart drives in our copy: after a fall our copy means nothing."""
    if trace is None or not len(trace):
        return None
    t, over = np.asarray(trace), np.flatnonzero(rows[:, C["dead"]])
    t = t[t[:, 0] < min(frames, len(rows), *over[:1])]  # after the finish the game drives alone
    k, whole = rows[t[:, 0]], 0xFFFFFFFF
    wrong = ((k[:, C["x"]].astype("i8") ^ t[:, 1]) | (k[:, C["y"]].astype("i8") ^ t[:, 2])) & whole | (k[:, C["lap"]] ^ t[:, 3])
    return int(t[np.argmax(wrong != 0), 0]) if (wrong != 0).any() else None


class Court:
    def __init__(self, judge, folder, news=lambda answer: None, trouble=lambda text: None):
        """judge: core.judge.Judge. news(answer): called with every verdict, in the thread of the court. trouble(text): the emulator did not do its work."""
        self.judge, self.folder, self.news, self.trouble = judge, folder, news, trouble
        self.next, self.now, self.last, self.troubles, self.not_before = {}, None, 0.0, 0, 0.0
        self.waiting, self.one = threading.Condition(), threading.Lock()

    def begin(self) -> None:
        threading.Thread(target=self.sit, daemon=True).start()

    def ask(self, run: Run, rows: np.ndarray, line: int = 0) -> None:
        """line: 0 is asked first. A newer run of the same line takes the place of the one that waits."""
        with self.waiting:
            self.next[line] = run, rows
            self.waiting.notify()

    @property
    def idle(self) -> bool:
        return not self.next and self.now is None

    def decide(self, run: Run, rows: np.ndarray) -> Answer | None:
        """Waits for the verdict. None: trouble, and nothing is known."""
        with self.one:
            try:
                said = self.judge.check(run, picture=self.folder / "results" / f"{run.id}.png")
            except Exception as error:
                store.record_attempt(self.folder, run.id, dict(verdict="trouble", reason=str(error) or type(error).__name__))
                raise
            self.last = time.time()
            store.record_attempt(self.folder, run.id, said)
            if said["verdict"] not in ("verified", "refused"):
                raise RuntimeError(said.get("reason") or "no reason given")
            return Answer(run, said, apart(rows, self.judge.trace(run), run.frames))

    def sit(self) -> None:
        while True:
            with self.waiting:
                while not self.next or time.time() < self.not_before:
                    self.waiting.wait(1)
                line = min(self.next)
                self.now = self.next.pop(line)
            try:
                self.news(self.decide(*self.now))
                self.troubles, self.not_before = 0, 0.0
            except Exception as error:                  # the emulator did not start, was closed ...: this says nothing about the run, so it is asked again later
                self.not_before = time.time() + AGAIN[min(self.troubles, len(AGAIN) - 1)]
                self.troubles += 1
                self.trouble(f"The judge could not do its work: {error}")
                with self.waiting:
                    self.next.setdefault(line, self.now)
            finally:
                self.now = None
