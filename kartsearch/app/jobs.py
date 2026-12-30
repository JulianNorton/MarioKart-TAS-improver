"""Work that takes a while. Two kinds:

    Jobs       what needs the emulator: sample check, judging, the user's own drive, watching. One at a time.
    Searches   the search of a project, a program of its own (kartsearch.search.director). One at a time on the card."""
from __future__ import annotations

import itertools
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from kartsearch.core import store

TOOL = Path(__file__).resolve().parents[2]
KEPT = 100              # jobs that are remembered
WHAT = dict(sample="judging the sample run", check="judging a run", **{"check-all": "judging all runs"}, movie="reading a movie", drive="your own drive", watch="showing a run",
            **{"map-check": "checking a map", "gpu-check": "testing the graphics card"}, video="making a video")
FRESH = 15              # seconds: a status younger than this is a search that lives


class Problem(Exception):
    """Something that the user has to hear: a short code for programs, a sentence for people, a status for HTTP."""

    def __init__(self, code: str, text: str, status: int = 400, detail: dict | None = None):
        super().__init__(text)
        self.code, self.text, self.status, self.detail = code, text, status, detail


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, id_: str, kind: str, text: str, project: str | None, run: str | None, emulator):
        self.id, self.kind, self.text, self.project, self.run, self.emulator = id_, kind, text, project, run, emulator
        self.state, self.result, self.error, self.began, self.ended = "running", None, None, time.time(), None
        self.cancelled, self.done = threading.Event(), threading.Event()

    def say(self, text: str) -> None:
        """Where the work stands. It ends here when the user has asked for that."""
        if self.cancelled.is_set():
            raise Cancelled
        self.text = text

    def facts(self) -> dict:
        return dict(id=self.id, kind=self.kind, state=self.state, cancelling=self.state == "running" and self.cancelled.is_set(), text=self.text, project=self.project, run=self.run,
                    result=self.result, error=self.error, seconds=round((self.ended or time.time()) - self.began, 1))


class Jobs:
    def __init__(self):
        self.all: dict[str, Job] = {}
        self.lock, self.number = threading.Lock(), itertools.count(1)

    def running(self) -> Job | None:
        return next((j for j in list(self.all.values()) if j.state == "running"), None)

    def start(self, kind: str, work, text: str, project: str | None = None, run: str | None = None, emulator=None) -> Job:
        """work(job) gives the result. Only one job runs at a time, for there is one emulator."""
        with self.lock:
            other = self.running()
            if other:
                raise Problem("busy", f"The emulator is busy with another job ({WHAT.get(other.kind, other.kind)}). Wait until it is done, or cancel it", 409,
                              detail=dict(resource="emulator", recovery="view-job", active_job=other.id, active_kind=other.kind, active_project=other.project, href=f"/jobs/{other.id}"))
            job = Job(f"{int(time.time()):x}{next(self.number):02x}", kind, text, project, run, emulator)
            self.all[job.id] = job
            while len(self.all) > KEPT:
                del self.all[next(iter(self.all))]
        threading.Thread(target=self._do, args=(job, work), daemon=True).start()
        return job

    def _do(self, job: Job, work) -> None:
        state = "done"
        try:
            job.result = work(job)
        except Cancelled:
            state = "cancelled"
        except Problem as p:
            state, job.error = "error", dict(code=p.code, text=p.text)
        except Exception as error:                  # trouble: the emulator was closed, a file is missing ... It says nothing about a run.
            state, job.error = "error", dict(code="trouble", text=str(error) or type(error).__name__)
            if type(error).__name__ not in ("EmulatorError", "RuntimeError", "ValueError", "FileNotFoundError"):
                traceback.print_exc()
        if job.cancelled.is_set():
            state, job.error = "cancelled", None
        job.ended, job.state = time.time(), state
        job.done.set()

    def get(self, id_: str) -> Job:
        job = self.all.get(id_)
        if not job:
            raise Problem("unknown-job", "There is no such job (jobs are forgotten when the program is closed)", 404)
        return job

    def cancel(self, id_: str) -> Job:
        job = self.get(id_)
        if job.state == "running":
            job.cancelled.set()

            def end():                  # a job may start the emulator several times: it is ended until the job gives up
                while not job.done.is_set():
                    if job.emulator:
                        job.emulator.stop()
                    job.done.wait(.2)
            threading.Thread(target=end, daemon=True).start()
        return job

    def close(self) -> None:
        job = self.running()
        if job:
            self.cancel(job.id)
            job.done.wait(10)


class Searches:
    """The search programs that this server has started. Each writes into the status.json of its project; what it prints goes to search.txt there."""

    def __init__(self, data: Path, command=None):
        """command(project folder) -> the program line of a search. Tests give their own."""
        self.data = Path(data)
        self.command = command or (lambda folder: [sys.executable, "-m", "kartsearch.search.director", str(folder), "--parent", str(os.getpid())])
        self.procs: dict[str, subprocess.Popen] = {}
        self.since: dict[str, float] = {}           # when each was started
        self.before: dict[str, float] = {}          # when the search before it began, as the status said then
        self.lock = threading.Lock()

    def alive(self, id_: str) -> bool:
        p = self.procs.get(id_)
        return bool(p) and p.poll() is None

    def output(self, project: store.Project, size: int = 4000) -> str:
        try:
            with open(project.folder / "search.txt", "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(f.tell() - size, 0))
                return f.read().decode("utf-8", "replace")
        except FileNotFoundError:
            return ""

    def mine(self, id_: str, status: dict) -> bool:
        """Is this status that of the search that we started? It is if that search began after the start. Its process id says nothing: in a .venv on Windows python.exe is a launcher, and
        the search is its child. The second of slack is for a clock that is set; the status that was there before the start is never ours, however fresh it is."""
        began = status.get("began", 0)
        return self.procs.get(id_) is not None and began >= self.since.get(id_, 0) - 1 and began != self.before.get(id_)

    def state(self, project: store.Project) -> dict:
        """state: stopped, starting, running, pausing, paused, stopping, error or died. With it everything that the search says about itself."""
        status, control = project.status(), project.control()
        said, proc = status.get("state"), self.procs.get(project.id)
        mine = self.mine(project.id, status)
        if proc and proc.poll() is None:
            state = said if mine and said else "starting"
            if control["want"] == "stop" and state != "stopped":
                state = "stopping"
            elif control["want"] == "pause" and state == "running":
                state = "pausing"
        elif said in ("running", "paused", "starting") and not proc and time.time() - status.get("at", 0) < FRESH:
            state = said            # a search that somebody else started
        elif proc and proc.returncode and control["want"] != "stop":
            state = "error" if mine and said == "error" else "died"
        else:
            state = "error" if said == "error" and (not proc or mine) else "stopped"
        if not mine and proc:
            status = {}             # the old status of an earlier search says nothing about this one
        job = status.get("job") if isinstance(status.get("job"), dict) else None
        startup = None
        if state == "starting":
            startup = dict(phase=(job or {}).get("phase") or "launching",
                           text=(job or {}).get("why") or "Starting search process",
                           since=(job or {}).get("since") or self.since.get(project.id) or status.get("began"))
        remaining_seconds = None
        if state in ("starting", "running", "pausing", "paused") and status.get("began"):
            now = time.time()
            limits = []
            if control.get("until") is not None:
                limits.append(max(0.0, float(control["until"]) - now))
            if control.get("minutes") is not None:
                paused = float(status.get("paused") or 0.0)
                ref = float(status.get("at") or now) if state == "paused" else now
                elapsed = max(0.0, ref - float(status["began"]) - paused)
                limits.append(max(0.0, 60.0 * float(control["minutes"]) - elapsed))
            if limits:
                remaining_seconds = round(min(limits), 1)
        can_resume = False
        if state in ("stopped", "error", "died"):
            saved = store.read(project.folder / "search.json")
            can_resume = isinstance(saved, dict) and bool(saved.get("jobs") or saved.get("families"))
        improvement = None
        baseline = status.get("baseline") if isinstance(status.get("baseline"), dict) else None
        if baseline is not None:
            def _gain(old, new):
                if isinstance(old, dict) and isinstance(new, dict) and isinstance(old.get("exact"), (int, float)) and isinstance(new.get("exact"), (int, float)):
                    return round(float(old["exact"]) - float(new["exact"]), 3)
                return None
            improvement = dict(
                baseline=baseline,
                latest_best=status.get("best"),
                latest_best_verified=status.get("best_verified"),
                gain_frames=_gain(baseline.get("best"), status.get("best")),
                gain_verified_frames=_gain(baseline.get("best_verified"), status.get("best_verified")),
            )
        out = dict(status, state=state, want=control["want"], way=control.get("way") or "mixture", share=control["share"], minutes=control["minutes"],
                   startup=startup, remaining_seconds=remaining_seconds, can_resume=can_resume, improvement=improvement)
        if state in ("died", "error"):
            out["output"] = self.output(project)
        return out

    def running(self) -> str | None:
        """The project whose search lives (also a paused one), if any."""
        mine = next((i for i in list(self.procs) if self.alive(i)), None)
        if mine:
            return mine
        for p in store.Project.all(self.data):
            s = p.status()
            if s.get("state") in ("running", "starting") and time.time() - s.get("at", 0) < FRESH and p.id not in self.procs:
                return p.id
        return None

    def wait_for_end(self, id_: str) -> None:
        """For a search that was told to stop. Told to go on in the last moment, it would end all the same."""
        if self.alive(id_):
            try:
                self.procs[id_].wait(15)
            except subprocess.TimeoutExpired:
                self.procs[id_].kill()
                self.procs[id_].wait(5)

    def start(self, project: store.Project) -> None:
        """The control file says already what the user wants."""
        with self.lock:
            if self.alive(project.id):
                said = project.status()
                if said.get("state") not in ("stopped", "error") or not self.mine(project.id, said):
                    return              # it lives and reads the control file. The last word of an earlier search says nothing about it
                self.wait_for_end(project.id)               # it is just ending
            other = self.running()
            if other and other != project.id:
                raise Problem("busy", f"The card is busy with the search of the project {other}. Stop that one first", 409,
                              detail=dict(resource="card", recovery="view-search", active_project=other, active_job=None, active_kind="search", href=f"/projects/{other}/improve"))
            if other == project.id and not self.alive(project.id):
                return                  # somebody else's search of this project: it reads the control file too
            env = dict(os.environ, KARTSEARCH_DATA=str(self.data), PYTHONPATH=str(TOOL) + os.pathsep + os.environ.get("PYTHONPATH", ""), PYTHONUTF8="1")
            self.before[project.id], self.since[project.id] = project.status().get("began"), time.time()
            with open(project.folder / "search.txt", "wb") as out:
                self.procs[project.id] = subprocess.Popen(self.command(project.folder), cwd=TOOL, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)

    def close(self, patience: float = 5) -> None:
        """Ends the searches that this server started: first by asking, then by force."""
        live = [(i, p) for i, p in self.procs.items() if p.poll() is None]
        for i, _ in live:
            try:
                store.Project(self.data / "projects" / i).ask(want="stop")
            except (OSError, FileNotFoundError):
                pass
        until = time.time() + patience
        for _, p in live:
            try:
                p.wait(max(until - time.time(), 0.1))
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(5)
