"""Decides what is tried next, hour after hour, and needs no help.

Every first run begins a family. A family climbs step by step, and every step polishes the whole race with twice the time of the step before. Only the best third
of a step climbs on. So weak beginnings cost little, and the good ones get most of the time. Every third job goes to the best run of all: one window that has not
already failed, aimed at the lap where another run is faster, with other settings and with pieces of the best runs of other families. A window that gains nothing
is not polished again, and a countdown that was tried stays tried after a stop.

    python -m kartsearch.search.director <project folder> [--parent PID]    # the page starts it like this; it talks through the project's files (core/store.py)

It can be ended at any moment. search.json says where it stands, and is written after every job; only the job that it was at is lost."""
from __future__ import annotations

import hashlib
import os
import queue
import sys
import time
import traceback
from math import ceil, log, sqrt
from pathlib import Path

import numpy as np

from kartsearch.core import store, times
from kartsearch.core.runs import STANDARD, Run, load
from kartsearch.engine.known import search_refusal
from kartsearch.engine.track import STAND
from kartsearch.engine.world import C
from kartsearch.search.court import Answer, Court, apart
from kartsearch.search.keeper import LOST, keep
from kartsearch.search.talk import Again, Stopped, Talk

STEPS = (0, .5, 1, 2, 4, 8)             # seconds of the card for a stretch, by step; step 0 is the first run
ONE_OF = 3                              # the best one of three climbs
EVERY = 3                               # every third job is for the best run
SOUND = 2                               # while a refused line goes on, every second job is only for lines that can count
GIVEN = 30                              # so many runs of somebody else begin a family when a search begins, the fastest ones
TROUBLES = 5                            # so many jobs in a row may fail before the search gives up
SAME = 300                              # seconds between two judgements of runs that are only a part of a frame faster
SPAN = 80                               # frames of one place on the best run: a place that gained nothing is left until the others have been tried
WAYS = ("mixture", "climb", "best")     # what it does: all, only climbing, only polishing the best run. The last two are for measurements
SEARCH_WAYS = (*WAYS, "learn", "adaptive")
WINDOW_STRIDE = 128
WINDOWS = ((208, 168, .65, .5, .08), (304, 240, .95, .8, .16), (448, 352, 1.4, 1.15, .25))


class Lost(Exception):
    """The graphics card has failed: only a new program can go on (keeper.py)."""


class Director:
    def __init__(self, project: store.Project, bench, talk: Talk, judge=None, seed: int | None = None, way: str = "mixture", fresh: bool = True):
        """bench: what the card does (search/bench.py). judge: core.judge.Judge; without one nothing is asked of the real game."""
        self.project, self.info, self.bench, self.talk, self.way = project, project.info, bench, talk, way
        known = store.read(project.folder / "search.json", {})
        self.families, self.jobs, self.spent = known.get("families", []), known.get("jobs", 0), known.get("spent", 0.0)
        saved = int(known.get("tries", 0) or 0)
        shown = self.talk.status.get("tries", saved) if self.talk is not None else saved
        try:
            shown = int(shown or 0)
        except (TypeError, ValueError):
            shown = saved
        self.tries = max(saved, shown)               # a count the page already showed is kept, even if the stop came before search.json
        if self.talk is not None and (fresh or "session_tries" not in self.talk.status):
            self.talk.status["session_tries"] = self.tries          # drives before this search; a card restart keeps the earlier mark
        self.rng = np.random.default_rng(seed if seed is not None else [self.jobs, time.time_ns() % 2 ** 32])
        self.bad = set(known.get("bad", []))            # runs on which nothing may be built: refused, or driven differently by the game
        self.odd = dict(known.get("odd", {}))           # {run: why}: refused because of unknown memory only, although the game drove them exactly like our copy. They never count, but the search may go on from them
        self.made_from_odd = set(known.get("made_from_odd", []))        # what came out of those since. It counts only when the judge has verified it itself
        self.marks = [tuple(m) for m in known.get("marks", [])]         # where our copy was wrong: the frame, and a hash of the kart before it with its buttons
        self.tried_starts = {(i, bytes(s)) for i, s in known.get("starts", [])}       # (run, countdown) already polished, also after a stop
        self.barren = {(i, int(b)) for i, b in known.get("barren", [])}               # (run, place): a window there gained nothing
        self.widened = set(known.get("widened", []))                 # runs whose windows are used up, so a wider search was tried once
        self.window_results = known.get("window_results", {})        # frame window: [attempts, total bounded frame gain]
        self.places = store.read(project.folder / "shortcuts.json")             # where a shortcut might be, and what came of it. None: nobody has looked yet
        self.launches = bench.launches()                # start timings, the best first. None: nobody has looked yet
        self.answers, self.judge, self.sure = queue.Queue(), judge, None           # sure: the fastest run that the judge has verified
        files = project.files()
        self.seen = set(known["seen"]) if "seen" in known else {store.run_id(p) for p in files[GIVEN:]} if not self.families else {store.run_id(p) for p in files}
        void = {i for i in self.bad if project.said(i) == "refused" and not project.refused(i)}      # an older judge refused them, which means nothing any more
        self.bad, self.seen = self.bad - void, self.seen - void
        for p in files:
            if judge and (run := self.read(p)) and (said := judge.verdict(run)) and said["verdict"] == "verified":
                self.sure = run
                break
        self.champion = self.fastest()                  # the best run that may be built on
        if self.talk.status.get("baseline") is None:
            base_best = self.fastest(counts=True)
            self.talk.tell(baseline=dict(
                best=self.describe(base_best) if base_best else None,
                best_verified=self.describe(self.sure) if self.sure else None,
                at=time.strftime("%Y-%m-%d %H:%M:%S"),
            ))
        self.court = Court(judge, project.folder, self.said, lambda text: project.log("trouble", text)) if judge else None
        self.show()
        if self.court:
            self.court.begin()
        self.note()

    # ---- what is known
    @staticmethod
    def read(path: Path) -> Run | None:
        try:
            return load(path)
        except (OSError, ValueError, KeyError):
            return None

    def find(self, id_: str) -> Run | None:
        try:
            return self.project.find(id_)[1]
        except (OSError, ValueError, KeyError):
            return None

    def fastest(self, counts: bool = False) -> Run | None:
        """The fastest run that may be built on. counts: only of those that can count: not refused, and not made from a refused one without being verified itself."""
        heads = set() if counts else {f["run"] for f in self.families if not self.waits(f)}
        same, first = [], None
        for p in self.project.files():
            id_, frames = store.run_id(p), p.name.split("-")[0]
            if same and frames != first:
                break
            if id_ in self.bad or (id_ not in heads if id_ in self.odd or id_ in self.made_from_odd else self.project.refused(id_)):
                continue
            if (run := self.read(p)) and run.exact < 1e9:
                same.append(run)
                first = frames
        return min(same, key=lambda r: r.exact) if same else None

    def waits(self, family: dict) -> bool:
        """An older judge refused something in this line. Nothing is built on it before the judge as it is now has looked at it again."""
        return bool(family.get("odd")) and self.judge is not None and family["odd"] != self.judge.version

    def show(self) -> None:
        """best: the fastest run that can count. best_verified: the fastest one that the judge has verified. uncounted: a faster line that a refusal stands against, with the reason."""
        best, c = self.fastest(counts=True), self.champion
        faster = c is not None and (best is None or self.ahead(c, best))
        why = next((self.odd[i] for f in self.families if f["run"] == c.id for i in reversed(self.chain(f)) if i in self.odd), "It comes from a refused run") if faster else None
        self.talk.tell(best=self.describe(best) if best else None, best_verified=self.describe(self.sure) if self.sure else None,
                       uncounted=self.describe(c) | dict(reason=why, judged=c.id in self.odd) if faster else None)

    @staticmethod
    def ahead(one: Run, other: Run) -> bool:
        return one.exact < other.exact - 1e-6

    def describe(self, run: Run) -> dict:
        said = self.judge.verdict(run) if self.judge else None
        return dict(id=run.id, frames=run.frames, exact=run.exact, time=run.time, laps=times.laps(run.crossings), source=run.source, verified=said["verdict"] == "verified" if said else None)

    def note(self) -> None:
        """Where the search stands, for the next time."""
        store.write(self.project.folder / "search.json", dict(
            families=self.families, jobs=self.jobs, spent=self.spent, tries=self.tries, bad=sorted(self.bad), odd=self.odd,
            made_from_odd=sorted(self.made_from_odd), marks=self.marks, seen=sorted(self.seen),
            starts=[[i, list(s)] for i, s in sorted(self.tried_starts)], barren=[[i, b] for i, b in sorted(self.barren)], widened=sorted(self.widened),
            window_results=self.window_results))
        self.talk.tell(families=[{k: f[k] for k in ("id", "step", "exact", "how")} | dict(refused=bool(f.get("odd"))) for f in sorted(self.families, key=lambda f: f["exact"])[:30]], jobs=self.jobs, tries=self.tries, spent=self.spent)

    def number(self) -> int:
        return max((f["id"] for f in self.families), default=0) + 1

    def family_of(self, run: Run) -> dict:
        """The family of a run. One that came from elsewhere, an upload for example, begins a new one."""
        family = next((f for f in self.families if f["run"] == run.id), None)
        if family is None:
            family = dict(id=self.number(), step=1, exact=run.exact, run=run.id, how=dict(source=run.source), results=[run.exact] * 2, before=[])
            self.families.append(family)
        return family

    def fetch(self) -> None:
        """Runs that the judge has verified, but that a program which ended too early has not filed."""
        for path in self.project.held() if self.judge else ():
            if self.project.said(store.run_id(path)) == "verified" and (run := self.read(path)) and (said := self.judge.verdict(run)) and said["verdict"] == "verified":
                run.crossings = [float(c) for c in said["crossings"]][:run.laps]
                self.project.add(run)

    def look(self) -> None:
        """Takes in runs that others have put there since the last look: uploads, or drives of the user."""
        for path in self.project.files():
            id_ = store.run_id(path)
            if id_ in self.seen:
                continue
            self.seen.add(id_)
            run = self.read(path)
            if run is None or self.project.refused(id_) and id_ not in self.odd:
                continue
            rows, crossings = self.bench.drive(run.countdown, run.wait, run.buttons)
            if len(crossings) < run.laps:
                self.bad.add(id_)
                self.project.log("unknown", f"Our copy of the rules cannot follow the run {run.time} to the finish, so the search does not build on it. It counts all the same", id=id_)
                if self.champion and self.champion.id == id_:
                    self.champion = self.fastest()
                continue
            run.crossings = crossings[:run.laps]
            said = self.judge.verdict(run) if self.judge else None
            if said and said["verdict"] == "verified" and (f := apart(rows, self.judge.trace(run), run.frames)):
                self.drop(Answer(run, said, f))         # the game drives it differently from our copy: it counts, but nothing is built on it
                continue
            family = self.family_of(run)
            self.project.log("given", f"Family {family['id']} begins with a given run of {run.time} ({run.frames} frames)", frames=run.frames, id=id_)
            if self.champion is None or self.ahead(run, self.champion) or self.champion.id == id_:
                self.champion = run
                self.show()

    # ---- the judge
    def said(self, answer: Answer) -> None:
        """In the thread of the court: the news go to the work, which ends its job at once if the run was wrong."""
        self.answers.put(answer)
        if answer.good:
            self.confirm(answer)
        elif not answer.odd:
            self.talk.changed.set()

    def confirm(self, answer: Answer) -> None:
        run = answer.run
        if self.sure is None or self.ahead(run, self.sure):
            self.sure = run
        self.project.log("verified", f"The real game drove {run.time} twice, once from power-on", frames=run.frames, id=run.id)
        shown = self.talk.status.get("best")
        self.talk.tell(best_verified=self.describe(self.sure), **(dict(best=self.describe(run)) if shown and shown["id"] == run.id else {}))

    @staticmethod
    def chain(family: dict) -> list[str]:
        """The runs of a line, the newest one last."""
        return [b[0] for b in family.get("before") or []] + [family["run"]]

    def kin(self, one: str, other: str) -> bool:
        """Are both of the same line?"""
        return any({one, other} <= set(self.chain(f)) for f in self.families)

    def clear(self, run: Run) -> None:
        """A verified run counts, and what comes from it can count too, unless something later in its line was refused."""
        self.odd.pop(run.id, None)
        self.made_from_odd.discard(run.id)
        for family in self.families:
            line = self.chain(family)
            if family.get("odd") and run.id in line and not any(i in self.odd for i in line[line.index(run.id):]):
                family["odd"] = None
                self.made_from_odd -= set(line[line.index(run.id):])
        self.show()

    def hear(self) -> None:
        """What the judge has said since the last job."""
        while not self.answers.empty():
            answer = self.answers.get()
            if answer.good:
                self.clear(answer.run)
            elif answer.odd:
                self.doubt(answer)
            else:
                self.drop(answer)
            self.note()

    def doubt(self, answer: Answer) -> None:
        """Our copy was right, so what comes out of this run can still be a good one. But neither it nor its line counts, and only a part of the jobs may go on with it (choose)."""
        run, why = answer.run, answer.verdict.get("reason") or "no reason given"
        self.odd[run.id] = why
        self.project.log("refused", f"The judge refuses {run.time}: {why}. The game drove it exactly like our copy, so a part of the search goes on from it, but it does not count", id=run.id, frame=answer.verdict.get("frame"))
        for family in self.families:
            line = self.chain(family)
            if run.id in line:
                family["odd"] = self.judge.version
                self.made_from_odd |= set(line[line.index(run.id) + 1:])
        self.made_from_odd.discard(run.id)
        self.champion = self.fastest()
        self.show()

    def drop(self, answer: Answer) -> None:
        """The game is right, and our copy was wrong somewhere: nothing is built on this run any more."""
        run, said, f = answer.run, answer.verdict, answer.parted
        self.bad.add(run.id)
        self.odd.pop(run.id, None)
        if f:
            rows, _ = self.bench.drive(run.countdown, run.wait, run.buttons)
            self.marks.append((f, self.mark(rows, run.buttons, f)))
        if said["verdict"] == "verified":               # the race counts, with the times of the game
            run.crossings = [float(c) for c in said["crossings"]][:run.laps]
            self.project.add(run)
            self.project.log("parted", f"Our copy of the rules was wrong in frame {f}: the real game drives this run in {run.time}. It counts with the game's times, and nothing is built on it",
                             frames=run.frames, id=run.id, frame=f)
        else:
            self.project.log("refused", f"The judge refuses a run: {said.get('reason')}" + (f". Our copy of the rules parts from the game in frame {f}" if f else ""), id=run.id, frame=f or said.get("frame"))
        for family in self.families:                    # back to what it was before
            while family["run"] in self.bad and family.get("before"):
                family["run"], family["exact"] = family["before"].pop()
        self.families = [f for f in self.families if f["run"] not in self.bad]
        self.champion = self.fastest()
        self.show()

    @staticmethod
    def mark(rows: np.ndarray, pads: bytes, f: int) -> str:
        """The kart one frame before our copy was wrong, and the buttons."""
        k = rows[f - 1].copy()
        k[[C["clock"], C["began"]]] = 0
        return hashlib.sha256(k.astype("<i4").tobytes() + bytes(pads[f - 1:f])).hexdigest()[:16]

    def ask(self, run: Run, rows: np.ndarray, odd: bool = False) -> None:
        if self.court and (self.sure is None or run.frames < self.sure.frames):
            self.court.ask(run, rows, int(odd))

    def quiet(self) -> None:
        """When the judge has nothing to do, it looks again at what an older one refused, and at a best run that is only a part of a frame faster than the last one that it saw."""
        if self.court and self.court.idle:
            for f in self.families:
                if self.waits(f) and (run := self.find(f["run"])):
                    if said := self.judge.verdict(run):         # judged as it is now, but the search was killed before it heard that
                        rows = self.bench.drive(run.countdown, run.wait, run.buttons)[0]
                        answer = Answer(run, said, apart(rows, self.judge.trace(run), run.frames))
                        if answer.good:
                            self.confirm(answer)
                        self.answers.put(answer)
                        return self.hear()
                    return self.court.ask(run, self.bench.drive(run.countdown, run.wait, run.buttons)[0])
        c = self.fastest(counts=True) if self.court and time.time() - self.court.last > SAME else None
        if self.court and c and self.court.idle and time.time() - self.court.last > SAME and self.judge.verdict(c) is None:
            self.court.ask(c, self.bench.drive(c.countdown, c.wait, c.buttons)[0])

    # ---- runs
    def found(self, pads: bytes, source: str, like: Run | None = None, odd: bool = False, countdown: bytes | None = None) -> Run | None:
        """Drives new buttons, keeps the run if it finishes, and makes it the best one if it is. like: the run that it was made from. odd: that is of a line that was refused."""
        countdown, wait = countdown or (like.countdown if like else STANDARD), like.wait if like else 0
        rows, crossings = self.bench.drive(countdown, wait, pads)
        laps = self.info["laps"]
        if len(crossings) < laps:
            return None
        run = Run(self.info["map"], self.info["driver"], laps, countdown, bytes(pads[:ceil(crossings[laps - 1]) + 3]), crossings[:laps], source, like.id if like else "", wait=wait)
        if run.id in self.bad or any(f < run.frames and self.mark(rows, pads, f) == mark for f, mark in self.marks):
            return None                                 # the same kart at the same place as where our copy was wrong
        rival = self.champion if odd else self.fastest(counts=True)
        better = rival is None or self.ahead(run, rival)
        answer = None
        if better and self.marks and self.court:        # our copy has been wrong here before: the game is asked first
            if run.id not in [store.run_id(f) for f in self.project.files()]:
                self.project.hold(run)                  # whatever happens to the emulator or to this program meanwhile, the run is on the disk
            try:
                answer = self.court.decide(run, rows)
            except Exception as error:
                self.project.log("trouble", f"The judge could not do its work: {error}. The run {run.id} ({run.time}) is kept, and nothing is built on it. Judge it on the Results page", id=run.id)
                return None
            if not answer.good:
                self.seen.add(run.id)
                self.project.add(run, rows)
                if not answer.odd:
                    self.drop(answer)
                    return None
            else:
                self.confirm(answer)
            self.answers.put(answer)                    # the line of this run is known when the job is done
        self.seen.add(run.id)
        self.project.add(run, rows)
        if odd:
            self.made_from_odd.add(run.id)
        if better:
            if self.champion is None or self.ahead(run, self.champion):
                self.champion = run
            won = f", {times.gap(rival.exact - run.exact)} faster" if rival else ""
            if rival is None or run.frames < rival.frames:
                self.project.log("not counted" if odd else "best", f"{run.time} ({run.frames} frames{won}): {source}" + (". It comes from a refused run, so it does not count unless the judge verifies it" if odd else ""),
                                 frames=run.frames, exact=run.exact, id=run.id, laps=times.laps(run.crossings))
            if answer is None:
                self.ask(run, rows, odd)
        return run

    # ---- jobs
    def first_run(self) -> None:
        r, number = self.rng, self.number()
        how = dict(karts=int(r.choice([60, 100, 100, 200])) * 1000, hold=int(r.choice([3, 4, 4, 5, 6])), fear=float(r.choice([0, 1, 2, 3, 4])), reach=float(r.choice([60, 66, 72])),
                   noise=float(r.choice([0, 1, 2, 4])), seed=int(r.integers(1 << 30))) if self.jobs > 1 else dict(karts=100_000, hold=4, fear=3.0, reach=66.0, noise=1.0, seed=int(r.integers(1 << 30)))
        longest, launch = 2500 * self.info["laps"], self.launch() if self.families else None         # the very first run begins as people usually do
        before = self.bench.tries

        def say(_, q):
            self.talk.tell(job=self.talk.status["job"] | dict(base=q["frame"], lap=q["lap"], at=[q["x"], q["y"]], part=min(q["frame"] / (self.champion.exact if self.champion else longest / 2), 1)),
                           tries=self.tries + self.bench.tries - before)
        self.talk.tell(job=dict(what="first run", family=number, why="Looking for a new line from nothing" if self.families else "Looking for a first run", how=how, since=time.time()), lines=[])
        bound = None if self.champion is None else self.champion.exact
        pads = self.bench.first(say, **how, **(dict(launch=launch) if launch else {}), bound=bound)
        run = self.found(pads, f"first run {number}", countdown=launch and launch["countdown"]) if pads else None
        if run is None:
            self.project.log("nothing", "A search for a first run found " + ("nothing that the search can go on from" if pads else "no way to the finish"), how=how)
            return
        self.families.append(dict(id=number, step=0, exact=run.exact, run=run.id, how=how, results=[run.exact], before=[]))
        self.show()
        self.project.log("first run", f"Family {number} begins with {run.time} ({run.frames} frames)", frames=run.frames, id=run.id)

    def guests(self, family: dict, most: int = 3) -> list[Run]:
        """The best runs of other families. Nothing of a refused line gets into one that counts."""
        others = sorted((f for f in self.families if f["id"] != family["id"] and not self.waits(f) and (family.get("odd") or not f.get("odd")) and f["step"] >= max(family["step"] - 1, 1)), key=lambda f: f["exact"])[:most]
        return [run for f in others if (run := self.find(f["run"]))]

    def continuations(self, run: Run, start: int, most: int = 4) -> list[bytes]:
        """Drives that already match this one up to `start` and differ afterwards. The stretch begins from them instead of discovering them again."""
        if start < 40:
            return []
        prefix, out = run.buttons[:start], []
        for path in self.project.files()[:80]:
            other = self.read(path)
            if other is None or other.id == run.id or other.countdown != run.countdown or other.wait != run.wait or len(other.buttons) <= start:
                continue
            if other.buttons[:start] == prefix and other.buttons[start:] != run.buttons[start:]:
                out.append(other.buttons)
                if len(out) >= most:
                    break
        return out

    def polish(self, family: dict, seconds: float, why: str, start: int = 0, guests=(), source: str = "", launch: dict | None = None, rest: bool = True, **how) -> Run | None:
        given = self.find(family["run"])
        if given is None:
            raise FileNotFoundError(f"The run of family {family['id']} is gone")
        before = self.bench.tries

        def say(_, q):
            lead = q["leads"][0]
            self.talk.tell(job=self.talk.status["job"] | dict(base=q["base"], frames=q["frames"], lead=lead if lead > -1e5 else None, end=q["end"], alive=q["alive"],
                                                              part=min(max((q["base"] + q["frames"] - start) / (q["end"] - start), 0), 1)), lines=q["lines"], tries=self.tries + self.bench.tries - before)
        self.talk.tell(job=dict(what="polish", family=family["id"], step=family["step"], why=why, seconds=seconds, start=start, since=time.time(), given=given.exact, how=how), lines=[])
        pads, lead = self.bench.improve(given, guests, say, start=start, seconds=seconds, last=2 * seconds if rest else None, more=self.continuations(given, start), **how, **(dict(launch=launch) if launch else {}))
        if lead <= 0:
            return None
        run = self.found(pads, source or f"family {family['id']}, step {family['step'] + 1}", given, bool(family.get("odd")), launch and launch["countdown"])
        if run and run.exact < family["exact"] and family in self.families:
            family["before"] = (family.get("before") or [])[-29:] + [[family["run"], family["exact"]]]
            family["exact"], family["run"] = run.exact, run.id
            self.show()
            return run
        return None

    def climb(self, family: dict) -> None:
        step = family["step"] + 1
        self.polish(family, STEPS[step], f"Family {family['id']} climbs to step {step}: the whole race again, {STEPS[step]:g} s for every stretch", guests=self.guests(family) if step > 2 else ())
        family["step"] = step
        family["results"].append(family["exact"])

    def lap_losses(self, run: Run) -> list[tuple[float, int]]:
        """Where this run loses a lap to another one: (frames lost, frame to start from), the worst lap first."""
        others = [o for f in self.families if f["run"] != run.id and not f.get("odd") and (o := self.find(f["run"])) and len(o.crossings) >= run.laps]
        if not others or len(run.crossings) < run.laps:
            return []
        edges = [0.0, *run.crossings[:run.laps]]
        lost = []
        for i in range(run.laps):
            mine = edges[i + 1] - edges[i]
            best = min(o.crossings[i] - (o.crossings[i - 1] if i else 0.0) for o in others)
            if mine - best > 0.05:
                lost.append((mine - best, max(STAND, int(edges[i]) - 24)))
        lost.sort(reverse=True)
        return lost

    def pick_start(self, run: Run) -> int | None:
        """The next window of this run. None: every window has already gained nothing."""
        barred = {b for i, b in self.barren if i == run.id}
        for _, start in self.lap_losses(run):
            if start // SPAN not in barred:
                return start
        last = max(int(run.exact) - 600, STAND + 1)
        for start in range(STAND, last, SPAN):
            if start // SPAN not in barred:
                return start
        return None

    def widen(self, champion: Run) -> bool:
        """One search for a different line, once the windows of this run are used up. False: it was already done, or this bench cannot."""
        if champion.id in self.widened or not hasattr(self.bench, "line"):
            return False
        self.widened.add(champion.id)
        family = self.family_of(champion)
        self.talk.tell(job=dict(what="line", family=family["id"], why="The windows of this run have been polished. Looking for another line.", since=time.time()), lines=[])
        got = self.bench.line(champion, self.guests(family))
        if got:
            self.found(got[0], "another line", champion, bool(family.get("odd")))
        return True

    def again(self, champion: Run) -> None:
        """The best run once more: one window, not the whole race again, at the lap it is losing or at the next place that has not failed."""
        r = self.rng
        family = self.family_of(champion)
        window, free = [(208, 168), (208, 168), (304, 250), (160, 120), (400, 330)][int(r.integers(5))]
        start = self.pick_start(champion)
        if start is None:
            if self.widen(champion):
                return
            self.barren = {b for b in self.barren if b[0] != champion.id}
            start = self.pick_start(champion)
        if start is None:
            return
        seconds = float(r.choice([1, 2, 2, 4])) * free / 168
        got = self.polish(family, seconds, f"The best run again from frame {start} on, one window, with other settings and pieces of other runs", start=start,
                          guests=self.guests(family, int(r.integers(4))), source=f"the best run again, from frame {start} on", window=window, free=free,
                          heat=float(r.choice([.3, .6, .6, 1])), big=float(r.choice([.05, .1, .2])), rest=False, near=240)
        if got is None:
            self.barren.add((champion.id, int(start) // SPAN))

    def adaptive_window(self) -> None:
        """Explore overlapping windows and spend repeat visits where full-race replays saved time."""
        run = self.fastest(counts=True)
        if run is None:
            self.first_run()
            return
        starts = range(STAND, max(STAND + 1, int(run.exact) - 40), WINDOW_STRIDE)
        visits = 1 + sum(count for count, gain in self.window_results.values())

        def priority(start):
            count, gain = self.window_results.get(str(start), (0, 0))
            return gain / count + sqrt(2 * log(visits) / count) if count else float("inf")

        best = max(map(priority, starts))
        start = int(self.rng.choice([start for start in starts if priority(start) == best]))
        count, gain = self.window_results.get(str(start), (0, 0))
        window, free, seconds, heat, big = WINDOWS[count % len(WINDOWS)]
        family = self.family_of(run)
        improved = self.polish(family, seconds, f"Adaptive windows: replay finalists from frame {start} to the finish", start=start,
                               guests=self.guests(family), source=f"adaptive window from frame {start}", window=window, free=free, rest=False,
                               heat=heat, big=big, near=180, finalists=32)
        reward = min(1.0, (run.exact - improved.exact) / 3) if improved else 0
        self.window_results[str(start)] = [count + 1, gain + reward]

    def launch(self) -> dict | None:
        """The start timing for a new line: mostly one of those that are not clearly worse than the best one, now and then the usual one."""
        good = [d for d in self.launches or [] if d["equal"]]
        return good[int(self.rng.integers(len(good)))] if good and self.rng.random() < .8 else None

    def look_at_starts(self) -> None:
        """Which buttons in the countdown give the best start? It is done once for a map with a driver."""
        self.talk.tell(job=dict(what="start timing", family=None, why="Which buttons in the countdown give the best start?", since=time.time()), lines=[])
        try:
            self.launches = self.bench.launches(look=self.champion, say=lambda text: self.talk.tell(job=self.talk.status["job"] | dict(said=text)))
        except Exception as error:
            if isinstance(error, Stopped) or self.bench.lost(error):
                raise
            self.launches = []                          # the search goes on without it
            self.project.log("trouble", f"The search for the best start timing failed: {error}")
            return
        usual = next((d["behind_400"] for d in self.launches if d["usual"]), None)
        self.project.log("starts", f"{len(self.launches)} start timings are kept" + (f". After 400 frames the best one is {times.gap(usual)} ahead of the usual one" if usual else ""))

    SAID = {"too far": "is wider than the longest hop, so it was not tried", "already driven": "is a way that the best run already takes", "worked": "works", "slower": "can be driven, but is slower",
            "not found": "was not found"}

    def look_at_places(self) -> None:
        """Where are places that are near each other, but far apart along the road? Done once in a project."""
        self.talk.tell(job=dict(what="shortcuts", family=None, why="Where might a shortcut be?", since=time.time()), lines=[])
        try:
            self.places = self.bench.places()
        except Exception as error:
            if isinstance(error, Stopped) or self.bench.lost(error):
                raise
            self.places = []
            self.project.log("trouble", f"The search for shortcuts failed: {error}")
        store.write(self.project.folder / "shortcuts.json", self.places)
        self.project.log("shortcuts", f"{len(self.places)} places might be shortcuts, {sum(p['possible'] for p in self.places)} of them near enough to try")

    def attempt(self, place: dict, best: Run) -> None:
        """Tries one of them. What works begins a family."""
        self.talk.tell(job=dict(what="shortcuts", family=None, why=f"Can the kart go from {place['at']} to {place['to']}? That would save {place['saves']} pixels of road", since=time.time()), lines=[])
        got = self.bench.attempt(best, place)
        place["said"], place["won"], place["with"] = got["said"], round(float(got["won"]), 1) if abs(got["won"]) < 1e4 else None, best.id
        place["searches"], place["seconds"] = got["searches"], got["seconds"]
        run = self.found(got["pads"], "a shortcut", best) if got["pads"] else None
        if run:
            self.family_of(run)["how"]["shortcut"] = place["at"] + place["to"]
        store.write(self.project.folder / "shortcuts.json", self.places)
        won = f" in {2 * got['searches']} short searches ({got['seconds']:.0f} s of the card)" if got["searches"] else ""
        won += f". In that lap it was {times.gap(got['won'])} faster than the best drive that goes round" if got["said"] == "worked" and abs(got["won"]) < 1e4 else ""
        self.project.log("shortcut", f"The way from {place['at']} to {place['to']} {self.SAID[got['said']]}{won}")

    def other_start(self, champion: Run, launch: dict) -> None:
        """The best run with another start timing, the whole race."""
        self.tried_starts.add((champion.id, launch["countdown"]))
        self.polish(self.family_of(champion), 1, "The best run with another start timing: the whole race", source="the best run with another start timing", launch=launch)

    def choose(self):
        """The next job: a function to call."""
        top, best = len(STEPS) - 1, self.champion
        if best:
            self.family_of(best)
        families, turn = [f for f in self.families if not self.waits(f)], self.jobs
        if any(f.get("odd") for f in families) and self.jobs % SOUND == 0:              # this job is only for lines that can count: a refused line never takes over the whole search
            families, best = [f for f in families if not f.get("odd")], self.fastest(counts=True)
            if best and not any(f["run"] == best.id for f in families):         # it was verified, but its line went on to a run that was refused: it begins a line of its own
                families.append(self.family_of(best))
            turn //= SOUND
        if not families:
            return self.first_run
        if len(families) == 1 and families[0]["step"] < 3:                      # the first family goes on at once, so that there is a good run soon
            return lambda: self.climb(families[0])
        if self.launches is None and best and self.way == "mixture":
            return self.look_at_starts
        if self.places is None and self.way == "mixture":
            return self.look_at_places
        if best and self.way == "mixture" and turn % EVERY == 2 and (place := next((p for p in self.places if "said" not in p), None)):
            return lambda: self.attempt(place, best)
        if best and self.way == "mixture" and turn % EVERY == 1:
            for d in [d for d in self.launches or [] if d["equal"]][:3]:
                if d["countdown"] == best.countdown:    # those behind it are worse
                    break
                if (best.id, d["countdown"]) not in self.tried_starts and not any(s == d["countdown"] and self.kin(best.id, i) for i, s in self.tried_starts):
                    return lambda d=d: self.other_start(best, d)
        if best and self.way != "climb" and (turn % EVERY == 0 or self.way == "best"):
            return lambda: self.again(best)
        for step in range(top - 1, -1, -1):
            there = sorted((f for f in families if len(f["results"]) > step), key=lambda f: f["results"][step])
            for f in there[:len(there) // ONE_OF]:
                if f["step"] == step:
                    return lambda f=f: self.climb(f)
        return self.first_run

    def turn(self) -> None:
        """One job."""
        self.talk.share()
        self.hear()
        self.look()
        self.quiet()
        job = self.adaptive_window if self.way == "adaptive" else self.choose()
        worked, tried = self.bench.worked, self.bench.tries
        self.jobs += 1
        try:
            job()
        finally:
            self.spent, self.tries = self.spent + self.bench.worked - worked, self.tries + self.bench.tries - tried
        self.note()

    def seed_run(self) -> Run | None:
        """The 49\"66 sample when this project is that race, otherwise the best run already here."""
        from kartsearch.search.learn import record_run
        sample = record_run()
        info = self.info
        if sample and sample.map == info["map"] and sample.driver == info["driver"] and int(sample.laps) == int(info["laps"]):
            self.project.add(sample)
            self.seen.add(sample.id)
            return sample
        return self.champion

    def prepare_learn(self) -> None:
        """Fits the residual, then the loop polishes with it. The game still decides whether a time counts."""
        seed = self.seed_run()
        if seed is None:
            self.talk.finish("There is no run to learn from")
            raise Stopped("There is no run to learn from")
        if self.champion is None or seed.exact < self.champion.exact:
            self.champion = seed
        self.learn_seed = seed
        self.family_of(seed)
        self.project.log("learn", f"Learning from {seed.time} ({seed.exact:.3f} frames) by driving small changes and fitting which states had less time left. "
                         "The game is the judge.")

        def say(i, n):
            self.talk.tell(job=dict(what="learn", why=f"Driving perturbation {i + 1} of {n}", since=time.time()))

        n = self.bench.study(seed, say, self.talk.share)
        changed = int(np.count_nonzero(self.bench.learned)) if getattr(self.bench, "learned", None) is not None else 0
        if n == 0:
            self.project.log("learn", "No perturbation finished, so the value is unchanged and this search is ordinary polishing.")
        else:
            self.project.log("learn", f"{n} perturbations finished. {changed} kart states got a learned value.")

    def learn_line(self) -> Run:
        """The run to polish: the learned seed, or a run that has already beaten it."""
        seed = self.learn_seed
        best = self.champion
        if best is not None and best.exact < seed.exact:
            return best
        return seed

    def say_record(self, run: Run) -> None:
        gain = times.gap(self.learn_seed.exact - run.exact)
        self.project.log("learn", f"The tool's clock reads {run.time} ({run.exact:.3f} frames), {gain} faster than the training run. The game still has to confirm it.")

    def learn_turn(self) -> None:
        """One polish of the whole race with the learned value, looking a little further off the line."""
        self.talk.share()
        self.hear()
        line = self.learn_line()
        family = self.family_of(line)
        before = self.champion.id if self.champion else None
        worked, tried = self.bench.worked, self.bench.tries
        self.jobs += 1
        try:
            self.polish(family, 4, "Learned value: the whole race, a little further off the line", guests=self.guests(family), near=240, heat=1.0)
        finally:
            self.spent, self.tries = self.spent + self.bench.worked - worked, self.tries + self.bench.tries - tried
        self.note()
        now = self.champion
        if now and now.id != before:
            self.say_record(now)

    def run(self) -> None:
        """Until the user, a limit or trouble ends it."""
        self.fetch()
        troubles = 0
        if self.way == "learn":
            try:
                self.prepare_learn()
            except Stopped as why:
                self.note()
                self.talk.finish(str(why))
                return
        while True:
            try:
                if self.way == "learn":
                    self.learn_turn()
                else:
                    self.turn()
                troubles = 0
            except Stopped as why:
                self.note()
                self.talk.finish(str(why))
                return
            except Again:
                continue
            except Exception as error:
                if self.bench.lost(error):
                    self.jobs -= 1      # this job was not done
                    raise Lost(f"{type(error).__name__}: {error}") from error
                smaller, troubles = self.bench.smaller(error), troubles + 1
                self.project.log("trouble", "The memory of the card was too small. The next job uses less" if smaller else f"{type(error).__name__}: {error}", where=traceback.format_exc()[-1500:])
                if troubles >= TROUBLES:
                    self.talk.finish("Too many jobs in a row have failed", f"{type(error).__name__}: {error}")
                    raise


def main() -> int:
    """The keeper, which starts the search as its child."""
    from kartsearch.platform import only_one
    folder = Path(sys.argv[1]).resolve()
    os.environ["KARTSEARCH_DATA"] = str(folder.parents[1])
    project = store.Project(folder)
    if "--search" in sys.argv:
        return search(project, int(sys.argv[sys.argv.index("--search") + 1]), "--again" in sys.argv)
    alone = only_one(folder / "search.lock")
    if not alone:
        print("Another search is running for this project", file=sys.stderr)
        return 2
    parent = int(sys.argv[sys.argv.index("--parent") + 1]) if "--parent" in sys.argv else None
    return keep([sys.executable, "-m", "kartsearch.search.director", str(folder), "--search", str(os.getpid())], project, parent)


def search(project: store.Project, keeper: int, again: bool) -> int:
    folder = project.folder
    talk = Talk(project, keeper, again=again)
    if why := search_refusal(project.info["driver"], project.info["map"]):
        project.log("trouble", why)
        talk.finish("This driver cannot be searched yet", why)
        return 1
    talk.begin()
    try:
        talk.tell(job=dict(what="start", phase="loading-start", why="Getting the start of the race from the game", since=time.time()))
        from kartsearch.core import files
        from kartsearch.core.judge import Judge
        from kartsearch.core.starts import Starts
        from kartsearch.search.bench import Bench
        for_search, for_judge = files.emulator(folder.parents[1]), files.emulator(folder.parents[1])
        talk.on_leave += [for_search.stop, for_judge.stop, for_search.clean]
        talk.on_pause.append(Bench.rest)
        talk.tell(job=dict(what="start", phase="compiling", why="Compiling programs for the graphics card", since=time.time()))
        bench = Bench(Starts(folder.parents[1] / "starts", for_search), files.rom(), project.info["map"], project.info["driver"], project.info["laps"], talk.share, time.time_ns() % 2 ** 31)
        way = project.control().get("way") or "mixture"
        if way not in SEARCH_WAYS:
            way = "mixture"
        director = Director(project, bench, talk, Judge(folder, Starts(folder.parents[1] / "starts", for_judge)), way=way, fresh=not again)
    except Stopped as why:
        talk.finish(str(why))
        return 0
    except Exception as error:
        project.log("trouble", f"{type(error).__name__}: {error}", where=traceback.format_exc()[-1500:])
        if type(error).__module__.startswith("cupy") and Bench.lost(error):
            talk.leave_all()
            return LOST
        talk.finish("The search could not start", f"{type(error).__name__}: {error}")
        return 1
    try:
        director.run()
    except Lost as error:
        director.note()
        project.log("trouble", str(error), where=traceback.format_exc()[-1500:])
        talk.leave_all()
        return LOST
    return 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except Exception:
        traceback.print_exc()
    sys.stdout.flush(), sys.stderr.flush()
    os._exit(code)                      # the threads of the judge and of the talk have nothing more to say
