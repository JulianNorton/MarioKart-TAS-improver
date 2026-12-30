"""The talk of a running search with the page: what the user wants (control.json), and what the search does (status.json).

A thread of its own looks at the user's wishes five times a second. When the search has to end, the work ends at its next look; if that takes too long, because the card program is
still being compiled for example, the whole program ends itself. Nothing is lost then but the job that it was at."""
from __future__ import annotations

import os
import threading
import time

from kartsearch.core import store
from kartsearch.platform import Parent

PATIENCE = 0.8                          # seconds that the work has to end by itself
TIDY = .4                               # seconds for stopping emulators and removing files at the end. What is left ends with this program, or is removed at the next start


KEPT = ("best", "best_verified", "uncounted", "families", "jobs", "tries", "session_tries", "spent", "restarts", "baseline")       # what a new start still shows until it knows better


class Stopped(Exception):
    """The search has to end. The text says why."""


class Again(Exception):
    """What the search builds on has changed: the job is given up, and the next one is chosen."""


def idle(status: dict) -> dict:
    """The status of a search that nobody works on: the time since its last word is a pause."""
    now = time.time()
    return status | dict(paused=float(status.get("paused", 0)) + max(0.0, now - float(status.get("at", now))), at=now)


class Talk:
    def __init__(self, project: store.Project, parent: int | None = None, leave=os._exit, again: bool = False):
        """parent: the search ends when this program is gone. leave: how the program ends itself in need. again: this is still the same search, after the card has failed."""
        self.project, self.leave, self.parent = project, leave, Parent(parent) if parent else None
        self.wants, self.shown, self.lock = project.control(), 0.0, threading.RLock()
        before = store.read(project.folder / "status.json", {})
        self.status = {k: before[k] for k in KEPT if k in before} | dict(state="starting", pid=os.getpid(), began=time.time(), job=None, lines=[], error=None, why=None)
        if not again:
            self.status.pop("baseline", None)
        if again and "began" in before:
            before = idle(before)
            self.status["began"] = before["began"]
        self.paused, self.rested, self.ended = float(before.get("paused", 0)) if again else 0.0, None, threading.Event()      # seconds of pause, since when it pauses, and the work has ended
        self.changed = threading.Event()                # somebody else has news for the work: give up the job
        self.on_leave, self.on_pause = [], []
        self.tell()

    def begin(self) -> None:
        threading.Thread(target=self.watch, daemon=True).start()

    # ---- what the user wants
    def look(self) -> None:
        file = self.project.folder / "control.json"
        new = store.read(file)
        if new is not None or not file.exists():        # a file that somebody is just writing changes nothing
            self.wants = dict(want="stop", share=self.wants["share"], until=None, minutes=None) | (new or {})

    def ran(self) -> float:
        """Seconds without pauses."""
        now = time.time()
        return now - self.status["began"] - self.paused - (now - self.rested if self.rested else 0)

    def over(self) -> str | None:
        """Why the search has to end, or None."""
        if self.parent and not self.parent.alive():
            return "The program that started the search has ended"
        if self.wants["want"] == "stop":
            return "Stopped by the user"
        if self.wants["want"] == "pause":               # its time does not run out while the user wants it to rest, also when the work has not noticed yet
            return None
        if self.wants.get("until") and time.time() > float(self.wants["until"]) or self.wants.get("minutes") and self.ran() > 60 * float(self.wants["minutes"]):
            return "The time that the user gave is over"
        return None

    def watch(self) -> None:
        while not self.ended.wait(.2):
            try:
                self.look()
                if why := self.over():
                    if not self.ended.wait(PATIENCE):
                        self.look()
                        if not (why := self.over()):    # the user has given it more time in the last moment
                            continue
                        self.finish(why)
                        self.leave(0)
                    return
            except Exception:                           # a full disk or the like: the work itself will say so
                continue

    def share(self) -> float:
        """Asked before and after every work of the card: how much of it may we use? It waits while the user wants a pause, and ends the job when they want a stop."""
        while True:
            if why := self.over():
                raise Stopped(why)
            if self.changed.is_set():
                self.changed.clear()
                raise Again
            if self.wants["want"] != "pause":
                break
            if self.rested is None:
                self.rested = time.time()
                for f in self.on_pause:
                    f()
                self.tell(state="paused")
            time.sleep(.2)
        if self.rested is not None:
            self.paused, self.rested = self.paused + time.time() - self.rested, None
        if self.status["state"] != "running":
            self.tell(state="running")
        elif time.time() - self.shown > 1:
            self.tell()
        return float(self.wants["share"])

    # ---- what the search does
    def tell(self, **news) -> None:
        with self.lock:
            if self.ended.is_set():
                return
            self.status |= news
            self.shown = time.time()
            resting = self.shown - self.rested if self.rested else 0            # a pause that still goes on is no time of work either
            store.write(self.project.folder / "status.json", self.status | dict(at=self.shown, share=self.wants["share"], paused=self.paused + resting))

    def finish(self, why: str, error: str | None = None) -> None:
        """The last word. Nothing is told after it."""
        self.tell(state="error" if error else "stopped", why=why, error=error, job=None, lines=[])
        self.leave_all()

    def leave_all(self) -> None:
        """Stops what still runs beside the work. Nothing is told after it."""
        self.ended.set()

        def tidy():
            for f in self.on_leave:
                try:
                    f()
                except Exception:
                    continue
        last = threading.Thread(target=tidy, daemon=True)
        last.start()
        last.join(TIDY)
