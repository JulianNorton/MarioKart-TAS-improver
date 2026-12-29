"""Keeps a search going when the graphics card fails under it.

After some errors of the card or its driver nothing works any more in the program that met them, but a new program is fine. So the search is a child of this small one, which never
touches the card: it starts the search again, and says so. When that does not help, the search ends with an error in plain words.
Everything is in the project's files, so a new start loses only the job that the search was at."""
from __future__ import annotations

import subprocess
import time

from kartsearch.core import store
from kartsearch.platform import Parent
from kartsearch.search.talk import idle

LOST = 3                                # the exit code of a search that has lost the card
WAITS = (2, 10, 30, 60, 120)            # seconds before each new start. When it fails once more than that without a finished job in between, it gives up
ADVICE = "Close other programs that use the card, restart the computer, or install a newer driver of the card, and start the search again. Nothing is lost"


def crashed(code: int) -> bool:
    """Did the search lose the card, or did Windows end it for a fault in a driver or the like (0xC0000005 ...)?"""
    return code == LOST or code & 0xFFFFFFFF >= 0xC0000000


def keep(command: list[str], project: store.Project, parent: int | None = None, waits=WAITS, **more) -> int:
    """Runs the search until it ends by itself. command: its program line; the word --again is put behind it for every new start. Gives the exit code."""
    parent_, failures, restarts = Parent(parent) if parent else None, 0, 0
    jobs = lambda: store.read(project.folder / "search.json", {}).get("jobs", 0)
    done = jobs()
    gone = lambda: parent_ is not None and not parent_.alive()
    while True:
        child = subprocess.Popen(command + ["--again"] * (restarts > 0), **more)
        while child.poll() is None:
            if gone():                  # the search sees that we have ended, and ends too
                return 0
            time.sleep(.1)
        if not crashed(child.returncode):
            return child.returncode
        failures, done = 1 if jobs() > done else failures + 1, jobs()           # only failures without a finished job between them count together
        if failures > len(waits):
            project.log("trouble", f"The graphics card or its driver failed {failures} times, and no job was finished in between. The search gives up. It was started again {restarts} times")
            error = f"The graphics card or its driver failed {failures} times, and no job was finished in between. {ADVICE}"
            store.write(project.folder / "status.json", idle(project.status()) | dict(state="error", why="The graphics card failed again and again", error=error, job=None, lines=[]))
            return 1
        wait, restarts = waits[failures - 1], restarts + 1
        words = f"The graphics card or its driver has failed. The search starts again and goes on where it was (restart {restarts})"
        project.log("trouble", words, code=f"{child.returncode & 0xFFFFFFFF:#x}", wait=wait, restarts=restarts)
        store.write(project.folder / "status.json", idle(project.status()) | dict(state="starting", why=words, restarts=restarts, job=None, lines=[]))
        end = time.time() + wait
        while time.time() < end:
            if gone():
                return 0
            if project.control()["want"] == "stop":
                store.write(project.folder / "status.json", idle(project.status()) | dict(state="stopped", why="Stopped by the user"))
                return 0
            time.sleep(.1)
