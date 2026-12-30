"""The search without a card: what the director chooses, how it ends, and how it goes on. A false card finds runs that get a little faster with every polish."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from kartsearch.core import store
from kartsearch.core.runs import STANDARD, Run
from kartsearch.engine.world import C, KART
from kartsearch.search import court as courts
from kartsearch.search.court import Court, apart
from kartsearch.search.director import EVERY, Director, Lost
from kartsearch.search.keeper import keep
from kartsearch.search.talk import Again, Stopped, Talk

TOOL = Path(__file__).resolve().parents[1]


def drive_of(frames: float, salt: int = 0) -> bytes:
    """Buttons whose finish the false card reads from them: this many hundredths of a frame."""
    n = int(round(frames * 100))
    return bytes([n >> 16 & 255, n >> 8 & 255, n & 255, salt & 255]) + bytes(int(frames) + 5)


class FakeBench:
    """A card that needs none. Every polish wins `step` frames, until `floor`."""

    def __init__(self, first=3200.0, step=10.0, floor=2990.0, share=lambda: 1.0, slow=0.0):
        self.at, self.step, self.floor, self.share, self.slow = first, step, floor, share, slow
        self.worked, self.tries, self.did, self.n = 0.0, 0, [], 0

    def drive(self, countdown, wait, pads):
        exact = (pads[0] << 16 | pads[1] << 8 | pads[2]) / 100
        rows = np.zeros((len(pads) + 1, len(KART)), "i4")
        rows[:, C["x"]] = np.arange(len(rows)) * 65536 + pads[3]
        return rows, [exact * i / 5 for i in range(1, 6)] if exact else []

    def work(self, seconds):
        for _ in range(int(self.slow * 20) or 1):
            self.share()
            time.sleep(self.slow and .05)
        self.worked, self.tries = self.worked + seconds, self.tries + 1000

    starts_known, starts_found = [], []
    ways, answers = [], {}

    def places(self):
        self.did.append(("places",))
        return [dict(p) for p in self.ways]

    def attempt(self, run, place):
        self.did.append(("attempt", place["saves"]))
        self.work(1)
        return self.answers[place["saves"]]

    def launches(self, look=None, say=None):
        if look:
            self.did.append(("starts",))
            return self.starts_found
        return self.starts_known

    def first(self, say, **how):
        self.did.append(("first", how))
        say("first run", dict(frame=100, lap=1, x=1, y=2))
        self.work(1)
        self.n += 1
        return drive_of(self.at + 7 * (self.n % 5), self.n)

    def improve(self, run, guests, say, start=0, seconds=1, **how):
        self.did.append(("improve", run.id, start, seconds, len(guests)))
        say("stretch", dict(base=10, frames=208, leads=[.5], end=run.exact, alive=1.0, lines=[]))
        self.work(seconds)
        new = max(run.exact - self.step, self.floor)
        return drive_of(new, run.buttons[3]), run.exact - new

    def smaller(self, error):
        return isinstance(error, MemoryError)

    def lost(self, error):
        return isinstance(error, SystemError)


class FakeJudge:
    """Says what it is told to say."""

    def __init__(self, says=lambda run: dict(verdict="verified"), trace=lambda run: None):
        self.says, self.traces, self.asked, self.kept, self.version = says, trace, [], {}, "fake"

    def check(self, run, picture=None):
        self.asked.append(run.frames)
        said = self.says(run)
        if isinstance(said, Exception):
            raise said
        if said["verdict"] != "trouble":
            self.kept[run.id] = said
        return said

    def verdict(self, run):
        return self.kept.get(run.id)

    def trace(self, run):
        return self.traces(run)


@pytest.fixture
def project(data):
    p = store.Project.make("mc1", "dkjr", 5, data)
    p.ask(want="run", share=1)
    return p


def make(project, bench=None, judge=None, seed=1, **more):
    talk = Talk(project, leave=lambda code: None, **more)
    bench = bench or FakeBench()
    return Director(project, bench, talk, judge, seed)


def test_first_run_then_climbs_then_every_third_job_for_the_best(project):
    d = make(project)
    for _ in range(4):
        d.turn()
    assert [x[0] for x in d.bench.did] == ["first", "improve", "improve", "improve"]
    assert [x[3] for x in d.bench.did[1:]] == [.5, 1, 2]                    # every step has twice the time of the one before
    for _ in range(20):
        d.turn()
    assert sum(x[0] == "first" for x in d.bench.did) > 3                    # it keeps looking for new lines
    best = [x for x in d.bench.did[4:] if x[0] == "improve"]
    assert len(best) >= 20 // EVERY
    assert d.champion.exact < 3150 and d.project.best().id == d.champion.id


def test_only_the_best_third_climbs(project):
    d = make(project)
    d.places = []                               # somebody has looked for shortcuts already
    d.families = [dict(id=i, step=1, exact=3000.0 + i, run=Run("mc1", "dkjr", 5, STANDARD, drive_of(3000 + i)).id, how={}, results=[3100, 3000.0 + i], before=[]) for i in range(6)]
    d.jobs = 1
    d.climb = lambda f: d.bench.did.append(("climb", f["id"]))
    for _ in range(2):
        d.choose()()
    assert d.bench.did == [("climb", 0), ("climb", 0)]
    d.families[0]["step"] = 2
    d.families[0]["results"].append(2990.0)
    d.choose()()
    assert d.bench.did[-1] == ("climb", 1)
    d.families[1]["step"] = 2
    d.families[1]["results"].append(2991.0)
    assert d.choose() == d.first_run                                        # the third best of six waits for more families


def test_status_has_what_the_page_reads(project):
    d = make(project)
    d.turn(), d.turn()
    s = project.status()
    for key in "state pid began at share job lines best families jobs tries spent error why".split():
        assert key in s, key
    assert s["state"] == "running" and s["best"]["frames"] == d.champion.frames and s["best"]["time"] == d.champion.time
    for key in "what family step why seconds start since given base frames lead end part".split():
        assert key in s["job"], key


def test_goes_on_after_a_stop(project):
    d = make(project)
    for _ in range(9):
        d.turn()
    e = make(project, FakeBench(), seed=None)
    assert (e.families, e.jobs, e.spent, e.tries, e.seen) == (d.families, d.jobs, d.spent, d.tries, d.seen)
    assert e.champion.id == d.champion.id
    e.turn()
    assert e.jobs == d.jobs + 1 and not any(f["how"].get("source") for f in e.families)       # own runs do not begin families again


def test_a_run_that_was_written_but_not_noted_is_no_loss(project):
    """Killed between the run file and search.json: the run is there, and it begins a family of its own."""
    d = make(project)
    for _ in range(3):
        d.turn()
    before = (project.folder / "search.json").read_bytes()
    assert Talk(project, leave=lambda code: None).status["jobs"] == d.jobs          # a new start shows what was known, before the first job
    d.turn()
    (project.folder / "search.json").write_bytes(before)
    e = make(project, FakeBench())
    assert e.champion.id == d.champion.id
    e.turn()
    assert any(f["run"] == d.champion.id or d.champion.id in [b[0] for b in f["before"]] for f in e.families)


def test_a_stop_in_the_middle_of_a_job(project):
    talk = Talk(project, leave=lambda code: None)
    d = Director(project, FakeBench(share=talk.share, slow=30), talk, None, 1)
    talk.begin()
    t = threading.Thread(target=d.run)
    t.start()
    time.sleep(.6)
    assert project.status()["state"] == "running"
    began = time.time()
    project.ask(want="stop")
    t.join(5)
    assert not t.is_alive() and time.time() - began < 2
    s = project.status()
    assert s["state"] == "stopped" and s["job"] is None and s["why"] == "Stopped by the user" and s["spent"] == 0 and s["error"] is None


def test_pause_and_go_on(project):
    talk = Talk(project, leave=lambda code: None)
    d = Director(project, FakeBench(share=talk.share, slow=.2), talk, None, 1)
    talk.begin()
    t = threading.Thread(target=d.run)
    t.start()
    project.ask(want="pause")
    time.sleep(1)
    jobs = project.status()
    assert jobs["state"] == "paused"
    time.sleep(.6)
    assert project.status()["jobs"] == jobs["jobs"]
    project.ask(want="run")
    time.sleep(1)
    assert project.status()["state"] == "running" and project.status()["jobs"] > jobs["jobs"]
    project.ask(want="stop")
    t.join(5)
    assert not t.is_alive() and talk.paused > .5


@pytest.mark.parametrize("limit", [dict(minutes=.01), dict(until=0)])
def test_limits(project, limit):
    limit = {k: time.time() + .5 if k == "until" else v for k, v in limit.items()}
    project.ask(**limit)
    talk = Talk(project, leave=lambda code: None)
    d = Director(project, FakeBench(share=talk.share, slow=30), talk, None, 1)
    began = time.time()
    d.run()
    assert time.time() - began < 3 and project.status()["why"] == "The time that the user gave is over"


def test_work_that_does_not_look_is_ended(project):
    """A program that is still being compiled looks at nothing. Then the whole program ends itself."""
    left = threading.Event()
    talk = Talk(project, leave=lambda code: left.set())
    talk.begin()
    began = time.time()
    project.ask(want="stop")
    assert left.wait(3) and time.time() - began < 2.2
    assert project.status()["state"] == "stopped"
    talk.tell(state="running")                                              # a late word changes nothing
    assert project.status()["state"] == "stopped"


def test_an_emulator_that_does_not_end_holds_nobody_up(project):
    talk = Talk(project, leave=lambda code: None)
    talk.on_leave.append(lambda: time.sleep(30))
    began = time.time()
    talk.finish("Stopped by the user")
    assert time.time() - began < 1 and project.status()["state"] == "stopped"


def test_ends_when_its_parent_is_gone(project):
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    talk = Talk(project, parent.pid, leave=lambda code: None)
    assert talk.over() is None and talk.share() == 1
    parent.kill()
    parent.wait()
    assert talk.over() == "The program that started the search has ended"
    with pytest.raises(Stopped):
        talk.share()


def test_a_given_run_begins_a_family_and_keeps_its_start(project):
    countdown = bytes([0] * 30 + [5] * 133)
    given = Run("mc1", "dkjr", 5, countdown, bytes([1, 2, 3, 4]) + bytes(2000), wait=0)
    given.crossings = [100.0 * i for i in range(1, 6)]
    project.add(given)
    d = make(project)
    d.turn()
    family = d.families[0]
    assert family["how"] == dict(source="") and family["step"] >= 1
    assert d.champion.countdown == countdown                                # what comes out has the given start


def test_a_new_file_is_taken_in_between_two_jobs(project):
    d = make(project)
    d.turn()
    run = Run("mc1", "dkjr", 5, STANDARD, drive_of(3001, 9), source="upload")
    run.crossings = d.bench.drive(STANDARD, 0, run.buttons)[1]
    project.add(run)
    d.turn()
    assert any(f["how"] == dict(source="upload") for f in d.families) and d.champion.exact <= 3001
    assert "given" in [x["what"] for x in project.lines()]


def test_a_run_that_our_copy_cannot_drive_is_left_alone(project):
    run = Run("mc1", "dkjr", 5, STANDARD, bytes(2100), [400.0, 800, 1200, 1600, 2000], "upload")
    project.add(run)
    d = make(project)
    d.turn()
    assert run.id in d.bad and d.champion.id != run.id and project.find(run.id)[1].exact == 2000      # the file stays
    assert [f["how"].get("source") for f in d.families] == [None]


# ---- the judge
def wait_for(what, seconds=3):
    end = time.time() + seconds
    while not what() and time.time() < end:
        time.sleep(.01)
    assert what()


def test_new_bests_are_judged_beside_the_work(project):
    judge = FakeJudge()
    d = make(project, judge=judge)
    for _ in range(3):
        d.turn()
        wait_for(lambda: d.court.idle)
    assert judge.asked == sorted(judge.asked, reverse=True) and d.sure and d.sure.id == d.champion.id
    wait_for(lambda: project.status()["best"]["verified"] is True)


def test_the_game_is_right_when_our_copy_parts(project):
    """The game drives the second run differently from frame 50 on: it counts with the game's times, and the family goes back to the run before."""
    wrong = []

    def says(run):
        if len(d.families) and run.id != d.families[0]["run"] or not wrong and d.jobs >= 2:
            wrong.append(run.id)
            return dict(verdict="verified", crossings=[640.5, 1281, 1921.5, 2562, 3210.25])
        return dict(verdict="verified", crossings=run.crossings)

    def trace(run):
        rows = d.bench.drive(run.countdown, run.wait, run.buttons)[0]
        t = np.stack([np.arange(len(rows)), rows[:, C["x"]], rows[:, C["y"]], rows[:, C["lap"]]], 1).astype("i8")
        if run.id in wrong:
            t[50:, 1] += 3
        return t
    d = make(project, judge=FakeJudge(says, trace))
    d.turn()
    wait_for(lambda: d.court.idle)
    first = d.champion.id
    d.turn()
    wait_for(lambda: d.court.idle and wrong)
    with pytest.raises(Again):                                              # the job that builds on it is given up at once
        d.talk.share()
    d.hear()
    assert d.champion.id == first and d.families[0]["run"] == first and wrong[0] in d.bad
    assert project.find(wrong[0])[1].exact == 3210.25 and len(list((project.folder / "runs").glob(f"*-{wrong[0]}.json"))) == 1
    assert d.marks and d.marks[0][0] == 50
    assert [x for x in project.lines() if x["what"] == "parted"][0]["frame"] == 50
    assert d.found(project.find(wrong[0])[1].buttons, "again") is None      # the same thing is not taken twice


def test_a_refused_run_is_no_base(project):
    d = make(project, judge=FakeJudge(lambda run: dict(verdict="refused", reason="no", frame=7) if run.frames < 3200 else dict(verdict="verified")))
    d.turn()
    wait_for(lambda: d.court.idle)
    first = d.champion.id
    d.turn()
    wait_for(lambda: d.court.idle)
    d.talk.changed.clear()
    d.hear()
    assert d.champion.id == first and "refused" in [x["what"] for x in project.lines()]
    e = make(project, FakeBench())
    assert e.bad == d.bad and e.champion.id == first                        # also after a new start


UNKNOWN = dict(verdict="refused", kind="unknown memory", reason="$7E0001 changed", frame=7)


def quick(d, turns):
    """Jobs, each with its verdict heard before the next one."""
    for _ in range(turns):
        d.turn()
        wait_for(lambda: d.court.idle)
    d.hear()


@pytest.mark.parametrize("wrong", [dict(kind="critical memory"), dict(kind="clocked"), dict(kind=None), dict(crossings=[1.0, 2, 3, 4, 5])])
def test_other_refusals_drop_the_run(project, wrong):
    """Critical memory, any other rule, no kind given, or other crossings."""
    d = make(project, judge=FakeJudge(lambda run: UNKNOWN | dict(crossings=run.crossings) | wrong))
    d.turn()
    wait_for(lambda: d.court.idle)
    d.talk.changed.clear()
    d.hear()
    assert d.bad and not d.odd and not d.families and d.champion is None


def test_a_refused_line_goes_on_but_never_counts(project):
    """The judge always refuses the first line. It gets better and better, and still the search ends with a verified best run from another one."""
    d = make(project, FakeBench(step=5), FakeJudge(lambda run: UNKNOWN | dict(crossings=run.crossings) if run.buttons[3] == 1 else dict(verdict="verified", crossings=run.crossings)))
    d.bench.first = lambda say, **how: (d.bench.work(1), setattr(d.bench, "n", d.bench.n + 1), drive_of(3100 if d.bench.n == 1 else 3300 + 7 * (d.bench.n % 5), d.bench.n))[-1]
    d.turn()
    quick(d, 40)
    s = project.status()
    refused = [f for f in d.families if f.get("odd")]
    assert len(refused) == 1 and d.champion.buttons[3] == 1                 # the fastest line of all is the refused one, and it went on
    assert s["uncounted"]["id"] == d.champion.id and "$7E0001" in s["uncounted"]["reason"] and s["uncounted"]["exact"] < s["best"]["exact"]
    assert s["best"]["verified"] is True and s["best"]["id"] == s["best_verified"]["id"] == d.sure.id and d.sure.buttons[3] != 1
    assert d.sure.exact < 3300                                              # and the others were not only begun, they got better
    for id_ in d.odd:                                                       # nothing of the refused line in any word about a best run after it was refused
        assert id_ not in [x.get("id") for x in project.lines() if x["what"] == "best"][1:]
    assert not any(g for f in d.families if not f.get("odd") for g in d.guests(f, 9) if g.buttons[3] == 1)
    e = make(project, FakeBench(), FakeJudge())
    assert e.odd == d.odd and e.made_from_odd == d.made_from_odd and e.fastest(counts=True).id == d.sure.id


def test_half_of_the_jobs_are_for_lines_that_count(project):
    d = make(project, judge=FakeJudge())
    d.places = []                               # somebody has looked for shortcuts already
    line = lambda i, **k: dict(id=i, step=5, exact=3000.0 + i, run=Run("mc1", "dkjr", 5, STANDARD, drive_of(3000 + i)).id, how={}, results=[3000.0 + i] * 6, before=[], **k)
    for i in range(3):
        run = Run("mc1", "dkjr", 5, STANDARD, drive_of(3000 + i), [600.0 * k for k in range(1, 5)] + [3000.0 + i])
        project.add(run), d.seen.add(run.id)
        if i == 0:
            d.odd[run.id] = "why"
    d.families, d.champion = [line(0, odd="fake"), line(1), line(2)], d.find(line(0)["run"])
    went = []
    d.again = lambda run: went.append(run.exact)
    d.first_run = lambda: went.append("new")
    for d.jobs in range(12):
        d.choose()()
    assert set(went[::2]) == {3001.0, "new"} and 3000.0 in went[1::2]


def test_a_new_judge_looks_at_refused_lines_before_they_go_on(project):
    judge = FakeJudge(lambda run: UNKNOWN | dict(crossings=run.crossings))
    d = make(project, judge=judge)
    d.turn()
    quick(d, 6)
    line = d.families[0]["run"]
    assert line in d.odd or line in d.made_from_odd
    newer = FakeJudge(lambda run: dict(verdict="verified", crossings=run.crossings))
    newer.version = "newer"
    e = make(project, FakeBench(), newer)
    assert e.waits(e.families[0]) and (e.champion is None or e.champion.id not in [f["run"] for f in e.families if f.get("odd")])
    e.quiet()                                                               # asks for the heads of the lines, one after the other
    wait_for(lambda: e.court.idle and newer.asked)
    e.hear()
    assert not e.waits(e.families[0]) and not e.families[0]["odd"] and e.sure is not None
    assert not any(f["run"] in e.odd for f in e.families if not e.waits(f))


def test_trouble_of_the_judge_stops_nothing(project, monkeypatch):
    monkeypatch.setattr(courts, "AGAIN", (.05,))
    says = [RuntimeError("closed"), dict(verdict="trouble", reason="no window")]
    d = make(project, judge=FakeJudge(lambda run: says.pop(0) if says else dict(verdict="verified")))
    d.turn()
    wait_for(lambda: d.sure and d.sure.id == d.champion.id, 5)                    # asked again until there is an answer
    assert len([x for x in project.lines() if x["what"] == "trouble"]) == 2 and not d.bad
    d.turn()


def test_only_the_newest_run_waits(tmp_path):
    went, gate = [], threading.Event()

    class Slow(FakeJudge):
        def check(self, run, picture=None):
            went.append(run)
            gate.wait(3)
            return dict(verdict="verified")
    c = Court(Slow(), tmp_path, lambda a: None)
    c.begin()
    a, b, last = (SimpleNamespace(id=i, frames=9) for i in "abc")
    c.ask(a, None)
    wait_for(lambda: went)
    c.ask(b, None), c.ask(last, None)
    c.decide = lambda run, rows: went.append(run)
    gate.set()
    wait_for(lambda: c.idle)
    assert went == [a, last]


def test_apart_finds_the_first_wrong_frame():
    rows = np.zeros((10, len(KART)), "i4")
    rows[:, C["x"]] = np.arange(10)
    t = np.zeros((10, 8), "i8")
    t[:, 0] = t[:, 1] = np.arange(10)
    assert apart(rows, t, 10) is None
    t[6:, 2] = 1
    assert apart(rows, t, 10) == 6 and apart(rows, t, 6) is None and apart(rows, None, 10) is None
    rows[5:, C["dead"]] = 1                                                 # it fell before: what comes then is no difference
    assert apart(rows, t, 10) is None


# ---- trouble
def test_too_many_failures_end_the_search_with_an_error(project):
    d = make(project)
    d.bench.first = lambda say, **how: 1 / 0
    with pytest.raises(ZeroDivisionError):
        d.run()
    s = project.status()
    assert s["state"] == "error" and "ZeroDivisionError" in s["error"]
    assert len([x for x in project.lines() if x["what"] == "trouble"]) == 5


def test_broken_files_do_not_matter(project):
    d = make(project)
    for _ in range(4):
        d.turn()
    (project.folder / "runs" / "100-0123456789abcdef.json").write_text("{half")
    e = make(project, FakeBench())
    e.turn()
    assert e.champion.exact <= d.champion.exact


# ---- the program itself
def director(project, *more):
    return subprocess.Popen([sys.executable, "-m", "kartsearch.search.director", str(project.folder), *more], cwd=TOOL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_a_driver_that_the_rules_do_not_know_ends_with_a_clear_word(data, monkeypatch):
    from kartsearch.engine import known
    from kartsearch.search import director as program
    monkeypatch.setattr(known, "DRIVERS", {"toad": "the game drives this kart differently"})
    p = store.Project.make("mc1", "toad", 5, data)
    p.ask(want="run")
    assert program.search(p, os.getpid(), False) == 1
    assert p.status()["state"] == "error" and p.status()["error"] == known.search_refusal("toad")


def test_a_second_director_does_nothing(project):
    from kartsearch.platform import only_one
    held = only_one(project.folder / "search.lock")
    d = director(project)
    out = d.communicate(timeout=30)
    assert d.returncode == 2 and "Another search" in out[1] and not project.status()
    held.close()


def test_a_missing_setup_is_an_error_in_words(project):
    d = director(project)
    assert d.wait(60) == 1
    s = project.status()
    assert s["state"] == "error" and "setup" in s["error"]


# ---- the card fails
def test_a_lost_card_ends_the_program_at_once_and_loses_nothing(project):
    d = make(project)
    for _ in range(3):
        d.turn()

    def broken(*a, **k):
        raise SystemError("launch failure")
    d.bench.improve = d.bench.first = broken
    with pytest.raises(Lost, match="launch failure"):
        d.run()
    assert project.status()["state"] == "running"                           # the keeper says what comes next, not the search
    assert make(project, FakeBench()).champion.id == d.champion.id


CHILD = """
import sys
from pathlib import Path
n = Path(sys.argv[1]); left = int(n.read_text()); n.write_text(str(left - 1))
if n.with_name("works").exists():
    Path(n.with_name("works").read_text()).write_text('{"jobs": %d}' % (100 - left))       # a job is finished before each failure
Path(sys.argv[1] + ".words").open("a").write(" ".join(sys.argv[2:]) + ";")
sys.exit(3221225477 if left == 1 else 3 if left > 0 else 0)
"""


@pytest.mark.parametrize("failures, code, state", [(2, 0, "starting"), (9, 1, "error")])
def test_the_keeper_starts_the_search_again(project, tmp_path, failures, code, state):
    """The card fails twice, once with a fault of Windows: the search starts again. It fails for ever: there is an error in plain words."""
    (tmp_path / "child.py").write_text(CHILD)
    (tmp_path / "n").write_text(str(failures))
    assert keep([sys.executable, str(tmp_path / "child.py"), str(tmp_path / "n")], project, waits=(.1, .1, .1)) == code
    s, words = project.status(), (tmp_path / "n.words").read_text().split(";")
    assert s["state"] == state and words[:3] == ["", "--again", "--again"] and words[-1] == ""
    assert len([x for x in project.lines() if x["what"] == "trouble"]) == (2 if code == 0 else 4)
    if code:
        assert "graphics card" in s["error"] and "Nothing is lost" in s["error"]
    said = [x for x in project.lines() if x["what"] == "trouble" and "starts again" in x["text"]]
    assert s["restarts"] == len(said) == (2 if code == 0 else 3) and f"restart {len(said)}" in said[0]["text"] + said[-1]["text"]
    assert Talk(project, leave=lambda code: None).status["restarts"] == len(said)            # the page still sees it while the search runs


def test_failures_with_finished_jobs_between_them_do_not_add_up(project, tmp_path):
    (tmp_path / "child.py").write_text(CHILD)
    (tmp_path / "n").write_text("3")
    (tmp_path / "works").write_text(str(project.folder / "search.json"))
    assert keep([sys.executable, str(tmp_path / "child.py"), str(tmp_path / "n")], project, waits=(.05,)) == 0          # without the jobs the second failure would be the last
    assert project.status()["restarts"] == 3


def test_the_keeper_ends_with_its_parent(project):
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    out = []
    t = threading.Thread(target=lambda: out.append(keep([sys.executable, "-c", "import time; time.sleep(5)"], project, parent.pid)))
    t.start()
    time.sleep(.5)
    parent.kill()
    t.join(2)
    assert not t.is_alive() and out == [0]


def test_the_time_goes_on_after_a_new_start(project):
    first = Talk(project, leave=lambda code: None)
    first.status["began"] -= 100
    first.paused = 40.0
    first.tell(state="running")
    assert 59 < Talk(project, leave=lambda code: None, again=True).ran() < 62
    assert Talk(project, leave=lambda code: None).ran() < 2


OTHER = bytes([0] * 40 + [1] * 123)


def test_start_timings_are_looked_for_once_and_used(project, monkeypatch):
    bench = FakeBench()
    bench.starts_known, bench.starts_found = None, [dict(countdown=OTHER, opening=b"\1\1", behind_208=0, behind_400=0, equal=True, usual=False), dict(countdown=STANDARD, opening=b"\1\1", behind_208=5, behind_400=6, equal=False, usual=True)]
    d = Director(project, bench, Talk(project, leave=lambda code: None), None, 1)
    for _ in range(30):
        d.turn()
    kinds = [x[0] for x in bench.did]
    assert kinds.count("starts") == 1 and kinds[:4] == ["first", "improve", "improve", "improve"]        # first a good run, then this
    assert OTHER in {(x[1].get("launch") or {}).get("countdown") for x in bench.did if x[0] == "first"} <= {None, OTHER, STANDARD}
    assert any("6" in x["text"] and "ahead of the usual one" in x["text"] for x in project.lines() if x["what"] == "starts")
    runs = [d.read(p) for p in project.files()]
    moved = [r for r in runs if r.source == "the best run with another start timing"]
    assert moved and all(r.countdown == OTHER for r in moved) and len(moved) == len({r.parent for r in moved})


def test_a_failed_look_at_the_starts_does_not_end_the_search(project, monkeypatch):
    bench = FakeBench()
    bench.starts_known = None
    known = bench.launches
    monkeypatch.setattr(bench, "launches", lambda look=None, say=None: (_ for _ in ()).throw(RuntimeError("BizHawk did not start")) if look else known())
    d = Director(project, bench, Talk(project, leave=lambda code: None), None, 1)
    for _ in range(8):
        d.turn()
    assert d.launches == [] and any("start timing failed" in x["text"] for x in project.lines())


def test_every_place_is_tried_once_and_what_works_begins_a_family(project):
    way = lambda saves, possible=True: dict(at=[10, 10], to=[50, 10], pixels=40, saves=saves, frames=saves / 4, nothing=40, possible=possible)
    bench = FakeBench()
    bench.ways = [way(300), way(200), way(100, False)]
    bench.answers = {300: dict(said="worked", won=12.0, pads=drive_of(3050.0, 9), searches=9, seconds=20.0), 200: dict(said="not found", won=0.0, pads=None, searches=11, seconds=20.4), 100: dict(said="too far", won=0.0, pads=None, searches=0, seconds=0.0)}
    for turns in (12, 12):                      # also after a new start
        d = Director(project, bench, Talk(project, leave=lambda code: None), None, 1)
        for _ in range(turns):
            d.turn()
    did = [x for x in bench.did if x[0] in ("places", "attempt")]
    assert did == [("places",), ("attempt", 300), ("attempt", 200), ("attempt", 100)]
    assert [p["said"] for p in store.read(project.folder / "shortcuts.json")] == ["worked", "not found", "too far"]
    assert any(f["how"].get("shortcut") == [10, 10, 50, 10] for f in d.families)
    said = [x["text"] for x in project.lines() if x["what"] == "shortcut"]
    assert "works" in said[0] and "(12 frames)" in said[0] and "was not found in 22 short searches (20 s of the card)" in said[1] and "wider than the longest hop" in said[2]


def test_a_pause_that_goes_on_is_no_time_of_work(project):
    from kartsearch.search.talk import Talk
    talk = Talk(project)
    talk.rested = time.time() - 100
    talk.finish("Stopped by the user")
    assert 99 < project.status()["paused"] < 105


def test_a_faster_run_is_kept_when_the_emulator_has_trouble(project):
    """Our copy was wrong here before, so the game is asked first. It cannot answer: the run must not be lost."""
    d = make(project, judge=FakeJudge())
    d.marks.append((1, "another place"))

    def closed(run, rows):
        raise RuntimeError("closed")
    d.court.decide = closed
    assert d.found(drive_of(3100.0), "test") is None
    assert not project.files() and len(project.held()) == 1
    said = [x for x in project.lines() if x["what"] == "trouble"]
    assert len(said) == 1 and said[0]["id"] in project.held()[0].name


def test_more_time_in_the_last_moment_counts(project, monkeypatch):
    from kartsearch.search import talk as module
    monkeypatch.setattr(module, "PATIENCE", .8)
    left = threading.Event()
    project.ask(want="run", until=time.time() + .3)
    talk = Talk(project, leave=lambda code: left.set())
    talk.begin()
    time.sleep(.6)
    project.ask(want="run", until=None, minutes=5)
    assert not left.wait(1.5) and not talk.ended.is_set()
    talk.ended.set()


def test_no_time_runs_out_during_a_pause(project):
    project.ask(want="pause", minutes=.001)
    talk = Talk(project, leave=lambda code: None)
    talk.status["began"] -= 100
    assert talk.over() is None
    project.ask(want="stop")
    talk.look()
    assert talk.over() == "Stopped by the user"


def test_a_pause_in_which_the_card_fails_is_no_time_of_work(project):
    now = time.time()
    store.write(project.folder / "status.json", dict(state="paused", began=now - 100, at=now - 90, paused=0.0))
    assert 9 < Talk(project, leave=lambda code: None, again=True).ran() < 12


def test_a_run_judged_by_others_is_no_base_when_our_copy_parts(project):
    rows = FakeBench().drive(None, 0, drive_of(3100.0))[0]
    trace = np.stack([rows[1:, 0] * 0 + np.arange(1, len(rows)), rows[1:, C["x"]], rows[1:, C["y"]], rows[1:, C["lap"]]], 1).astype("i8")
    trace[49, 1] += 1
    judge = FakeJudge(trace=lambda run: trace)
    d = make(project, judge=judge)
    run = given(3100.0)
    judge.kept[run.id] = dict(verdict="verified", crossings=[c + 100 for c in run.crossings])
    project.add(run)
    d.look()
    assert run.id in d.bad and d.marks and not any(f["run"] == run.id for f in d.families)
    assert len(project.files()) == 1


def test_a_verified_run_that_was_not_filed_is_fetched(project):
    judge, run = FakeJudge(), given(3100.0)
    judge.kept[run.id] = said = dict(verdict="verified", crossings=run.crossings)
    project.hold(run)
    store.write(project.folder / "verdicts" / f"{run.id}.json", said)
    make(project, judge=judge).fetch()
    assert not project.held() and len(project.files()) == 1


def test_a_known_run_stays_where_it_is_when_the_emulator_has_trouble(project):
    d = make(project, judge=FakeJudge())
    d.marks.append((1, "another place"))
    run = given(3100.0)
    project.add(run)

    def closed(run, rows):
        raise RuntimeError("closed")
    d.court.decide = closed
    d.fastest = lambda counts=False: None               # it does not count yet: it was made from a refused line
    d.found(run.buttons, "test")
    assert [x["what"] for x in project.lines()] == ["trouble"]
    assert len(project.files()) == 1 and not project.held()


def given(frames: float):
    from kartsearch.core.runs import Run, STANDARD
    pads = drive_of(frames)
    crossings = FakeBench().drive(STANDARD, 0, pads)[1]
    return Run("mc1", "dkjr", 5, STANDARD, bytes(pads[:int(np.ceil(crossings[4])) + 3]), crossings[:5], "test")


class Quiet(FakeBench):
    """Records the stretch it was asked for and does not improve the run."""

    def improve(self, run, guests, say, start=0, seconds=1, **how):
        self.did.append(("improve", start, how.get("last"), how.get("more"), how.get("near")))
        say("stretch", dict(base=start, frames=208, leads=[0], end=run.exact, alive=1.0, lines=[]))
        self.work(seconds)
        return run.buttons, 0.0


class Low:
    """The lowest legal draw, every time. A search that ignores what it already tried then repeats the same frame."""

    def random(self):
        return 0.95

    def integers(self, low, high=None, size=None):
        if size is not None:
            return np.zeros(size, int)
        return 0 if high is None else low

    def choice(self, options):
        return options[0]


def test_a_window_that_gained_nothing_is_not_polished_next(project):
    """Two looks at the best run, with a card that never finds a faster drive. The second look has to move on."""
    run = given(3100.0)
    project.add(run)
    bench = Quiet()
    d = make(project, bench)
    d.rng = Low()
    d.again(run)
    d.again(run)
    starts = [x[1] for x in bench.did if x[0] == "improve"]
    assert len(starts) == 2 and starts[0] != starts[1]
    assert all(x[2] is None for x in bench.did if x[0] == "improve")


def test_a_start_timing_that_was_tried_stays_tried(project):
    """Stopping and starting the search again must not spend another job on a countdown that already failed to help."""
    run = given(3100.0)
    project.add(run)
    store.write(project.folder / "shortcuts.json", [])
    other = bytes([2] * 163)
    d = make(project, Quiet())
    d.families = [dict(id=1, step=3, exact=run.exact, run=run.id, how={}, results=[run.exact] * 4, before=[])]
    d.champion = run
    d.places = []
    d.launches = [dict(countdown=other, opening=b"\1\1", equal=True, usual=False),
                  dict(countdown=STANDARD, opening=b"\1", equal=True, usual=True)]
    d.jobs = 1
    d.choose()()
    d.note()
    e = make(project, Quiet())
    e.launches = d.launches
    called = []
    e.other_start = lambda champ, launch: called.append(bytes(launch["countdown"]))
    e.choose()()
    assert other not in called


def test_a_later_first_run_is_told_the_time_it_has_to_beat(project):
    d = make(project)
    for _ in range(6):
        d.turn()
    firsts = [x[1] for x in d.bench.did if x[0] == "first"]
    assert len(firsts) >= 2
    assert firsts[0].get("bound") is None
    assert firsts[-1].get("bound") == d.champion.exact


def test_a_stretch_starts_from_drives_that_already_share_its_opening(project):
    run = given(3100.0)
    pads = bytearray(run.buttons)
    pads[500] ^= 4
    other = given(3100.0)
    other.buttons = bytes(pads)
    project.add(run)
    project.add(other)
    bench = Quiet()
    d = make(project, bench)
    family = dict(id=1, step=3, exact=run.exact, run=run.id, how={}, results=[run.exact] * 4, before=[])
    d.families = [family]
    d.polish(family, 1, "one window", start=400)
    more = [x[3] for x in bench.did if x[0] == "improve"][-1]
    assert other.buttons in more


def test_when_every_window_has_failed_another_line_is_tried(project):
    from kartsearch.engine.track import STAND
    from kartsearch.search.director import SPAN

    run = given(3100.0)
    project.add(run)

    class Lines(Quiet):
        def __init__(self):
            super().__init__()
            self.lines = []

        def line(self, run, guests):
            self.lines.append(run.id)
            return None

    bench = Lines()
    d = make(project, bench)
    d.barren = {(run.id, start // SPAN) for start in range(STAND, max(int(run.exact) - 600, STAND + 1), SPAN)}
    d.again(run)
    assert bench.lines == [run.id]
    assert not any(x[0] == "improve" for x in bench.did)


def test_identical_openings_are_one_drive():
    from kartsearch.search.polish import mates
    root = np.array([0, 0, 0, 1, 0])
    tail = np.array([0, 0, 1, 0, 0])
    cuts = np.array([99, 99, 5, 99, 99])
    assert list(mates(root, tail, cuts)) == [0, 0, 2, 3, 0]


def test_a_first_run_stops_once_its_best_hope_is_too_slow():
    from kartsearch.search.find import behind
    assert behind(1000, -2200, 3000)
    assert not behind(1000, -2000, 3000)


def test_the_drive_total_belongs_to_one_project(data):
    """Two Improve projects do not share a drive count. Each total is only the drives of that project."""
    one, two = store.Project.make("mc1", "dkjr", 5, data), store.Project.make("rr", "mario", 5, data)
    one.ask(want="run", share=1)
    two.ask(want="run", share=1)
    first = make(one)
    first.tries = 1868797555
    first.note()
    second = make(two)
    second.turn()
    assert one.status()["tries"] == 1868797555 and two.status()["tries"] != one.status()["tries"]
    assert make(one).tries == 1868797555 and make(two).tries == second.tries


def test_drives_this_session_begin_at_the_total_and_a_card_restart_keeps_them(project):
    """The total keeps every search. This session counts only drives since the latest start, including after the card is started again."""
    class Counting(FakeBench):
        def first(self, say, **how):
            self.tries += 500
            say("first run", dict(frame=100, lap=1, x=1, y=2))
            return drive_of(3200, 1)

        def improve(self, run, guests, say, start=0, seconds=1, **how):
            self.tries += 800
            say("stretch", dict(base=10, frames=208, leads=[0.0], end=run.exact, alive=1.0, lines=[]))
            self.during = project.status()
            return run.buttons, 0.0

    first = make(project, Counting())
    first.turn()
    assert project.status()["tries"] == 500 and project.status()["session_tries"] == 0
    kept = Director(project, Counting(), Talk(project, leave=lambda code: None, again=True), None, 1, fresh=False)
    assert kept.tries == 500 and kept.talk.status["session_tries"] == 0
    second = make(project, Counting())
    assert second.tries == 500 and project.status()["session_tries"] == 500
    second.turn()
    status = project.status()
    assert status["session_tries"] == 500 and status["tries"] == 1300 and second.bench.during["tries"] == 1300


def test_drives_tried_moves_during_a_first_run_and_does_not_fall_after_a_stop(project):
    """The page's number follows drives as a first run makes them, and a stop keeps a count the page already showed."""
    class Counting(FakeBench):
        def first(self, say, **how):
            self.tries += 500
            say("first run", dict(frame=100, lap=1, x=1, y=2))
            self.during = project.status().get("tries")
            return drive_of(3200, 1)

        def improve(self, run, guests, say, start=0, seconds=1, **how):
            self.tries += 800
            say("stretch", dict(base=10, frames=208, leads=[0.0], end=run.exact, alive=1.0, lines=[]))
            self.during_polish = project.status().get("tries")
            return run.buttons, 0.0

    bench = Counting()
    d = make(project, bench)
    d.turn()
    assert bench.during == 500
    d.polish(d.family_of(d.champion), 1, "interrupted")
    assert bench.during_polish == 1300
    shown = project.status()["tries"]
    assert shown == 1300
    resumed = make(project, FakeBench())
    assert resumed.tries == shown
