"""Measures the search honestly: the same settings, several random beginnings, an empty data folder each time, and a fixed budget.

    python tools/measure_search.py --maps mc1 rr --ways mixture climb best --beginnings 5 --seconds 300 --out measured/
    python tools/measure_search.py --fork 300 --beginnings 5 --out paired/  # compares the ways: each beginning is made once, and every way goes on from a copy of it
    python tools/measure_search.py --show measured/                         # only the tables of what was measured before
    python tools/measure_search.py --judge measured/                        # lets the real game drive the best run of every beginning, then the tables
    python tools/measure_search.py --run path/to/run.json --ways mixture learn --seconds 300 --out measured/from-run

Each beginning is a program of its own. It writes <map>-<way>-<beginning>.jsonl: one line for every run that it found, with the seconds of the card, the seconds on the clock and the
tries so far, and the best run until then. Only the start of the race (countdown, memory at GO) is copied from the user's data: it says nothing about how to drive.
With --fork the first run and the first three steps of its family, which are the same in every way, are made only once for each beginning.
The real game is not asked meanwhile, so that only the search is measured. Until --judge has been called, the times are those of our copy of the rules, and the tables say so."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from contextlib import contextmanager
from math import ceil, isfinite
from pathlib import Path
from statistics import median

TOOL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL))


def version() -> str:
    """A hash of everything that decides how the search goes on."""
    h = hashlib.sha256()
    for p in sorted([*(TOOL / "kartsearch/search").glob("*.py"), *(TOOL / "kartsearch/engine").glob("*.*"), *(TOOL / "kartsearch/platform/nvidia").glob("*.py")]):
        h.update(p.name.encode() + p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:8]


def from_run(path: Path, way: str, seed: int, seconds: float, share: float, out: Path) -> dict:
    """Start from one saved run and budget by CUDA event time in Card.work."""
    from kartsearch.core import files, runs, store
    from kartsearch.core.starts import Starts
    from kartsearch.platform import card
    from kartsearch.search.bench import Bench
    from kartsearch.search.director import Director
    from kartsearch.search.talk import Stopped, Talk

    run = runs.load(path)
    name = f"{run.map}-{way}-{seed}"
    data = out / "data" / name
    data.mkdir(parents=True, exist_ok=False)
    home = store.folder()
    for start in (home / "starts").glob(f"*/{run.map}-{run.driver}*"):
        shutil.copytree(start, data / start.relative_to(home))
    shutil.copyfile(home / "settings.json", data / "settings.json")
    project = store.Project.make(run.map, run.driver, run.laps, data)
    project.add(run)
    project.ask(want="run", share=share)
    talk = Talk(project, leave=lambda code: None)
    emulator = files.emulator(data)
    backend = card()
    gpu = backend.facts()
    elapsed = 0.0
    timings = defaultdict(float)

    def asked() -> float:
        if elapsed >= seconds:
            raise Stopped("The GPU budget is used up")
        return share

    original_work = backend.Card.work
    begin, end = backend.Card.xp.cuda.Event(), backend.Card.xp.cuda.Event()

    @contextmanager
    def timed(program, name="arrays"):
        nonlocal elapsed
        with original_work(program, name):
            begin.record()
            try:
                yield
            finally:
                end.record()
                end.synchronize()
                duration = backend.Card.xp.cuda.get_elapsed_time(begin, end) / 1000
                timings[name] += duration
                elapsed += duration

    try:
        with (out / f"{name}.jsonl").open("x", encoding="utf-8") as curve:
            def write(**record):
                curve.write(json.dumps(record) + "\n")
                curve.flush()

            write(map=run.map, driver=run.driver, laps=run.laps, way=way, beginning=seed, budget=seconds,
                  share=share, version=version(), card=gpu["name"], seed_run=run.id, timing="CUDA events in Card.work")
            bench = Bench(Starts(data / "starts", emulator), files.rom(), run.map, run.driver, run.laps, asked, seed)
            _, crossings = bench.drive(run.countdown, run.wait, run.buttons)
            if len(crossings) < run.laps or abs(crossings[run.laps - 1] - run.exact) >= 1:
                raise ValueError(f"Seed {run.id} did not replay within one frame: {crossings}")
            talk.share = asked
            director = Director(project, bench, talk, seed=seed, way=way)
            # The interactive learned search can import a sample on MC1. Every benchmark starts with the supplied run.
            director.seed_run = lambda: run
            found = director.found
            began = time.perf_counter()
            write(card=0, clock=0, tries=0, best=run.exact, frames=run.frames, run=run.id)

            def noted(*args, **kwargs):
                candidate = found(*args, **kwargs)
                if candidate:
                    write(card=elapsed, clock=time.perf_counter() - began, tries=bench.tries,
                          exact=candidate.exact, best=director.champion.exact, run=candidate.id, source=candidate.source)
                return candidate

            director.found = noted
            backend.Card.work = timed
            director.run()
            best = director.champion
            result = dict(card=elapsed, clock=time.perf_counter() - began, tries=bench.tries, best=best.exact,
                          frames=best.frames, time=best.time, run=best.id, end=elapsed >= seconds, jobs=director.jobs,
                          timing=dict(timings), status=talk.status.get("why"))
            write(**result)
            return result
    finally:
        backend.Card.work = original_work
        emulator.stop()
        emulator.clean()


def one(map_: str, driver: str, laps: int, way: str, seed: int, seconds: float, share: float, out: Path, fork: bool = False) -> None:
    """One beginning, in a folder of its own. way "common": what all ways do first. fork: goes on from a copy of that."""
    from kartsearch.core import files, store
    from kartsearch.core.starts import Starts
    from kartsearch.platform import card
    from kartsearch.search.bench import Bench
    from kartsearch.search.director import Director
    from kartsearch.search.talk import Stopped, Talk
    name = f"{map_}-{way}-{seed}"
    data = out / "data" / name
    shutil.rmtree(data, ignore_errors=True)
    if fork:
        shutil.copytree(out / "data" / f"{map_}-common-{seed}", data)
        project = store.Project(next((data / "projects").iterdir()))
    else:
        home = store.folder()
        for start in (home / "starts").glob(f"*/{map_}-{driver}"):
            shutil.copytree(start, data / start.relative_to(home))
        if (home / "settings.json").exists():   # where the ROM and the emulator are
            data.mkdir(parents=True, exist_ok=True)
            shutil.copy(home / "settings.json", data)
        project = store.Project.make(map_, driver, laps, data)
    project.ask(want="run", share=share)
    curve = open(out / f"{name}.jsonl", "w", encoding="utf-8")
    write = lambda **d: (curve.write(json.dumps(d) + "\n"), curve.flush())
    from kartsearch.engine.track import STAND
    write(opening=STAND, map=map_, driver=driver, laps=laps, way=way, beginning=seed, budget=seconds, fork=fork, share=share, version=version(), card=card().facts()["name"], made=time.strftime("%Y-%m-%d %H:%M:%S"))
    talk, state = Talk(project, leave=lambda code: None), {}

    def asked() -> float:                       # the budget is counted in seconds of the card, not on the clock
        if way != "common" and state.get("bench") and state["bench"].worked > seconds:
            raise Stopped("The budget is used up")
        return share
    began, begin = time.time(), [seed, 1] if fork else seed         # the ways that go on from a copy have the same chance, but not that of the common part again
    bench = state["bench"] = Bench(Starts(data / "starts", files.emulator(data)), files.rom(), map_, driver, laps, asked, begin)
    talk.share = asked
    director = Director(project, bench, talk, None, begin, "mixture" if way == "common" else way)
    if fork:
        write(card=0, clock=0, tries=0, best=director.champion.exact, frames=director.champion.frames, source="the common part", before=director.spent)
    found, polish, polished = director.found, director.polish, [0.0, 0]

    def rate(*a, **k):                          # tries for each second of polishing: it shows whether something else was on the card
        worked, tries = bench.worked, bench.tries
        try:
            return polish(*a, **k)
        finally:
            polished[0] += bench.worked - worked
            polished[1] += bench.tries - tries
    director.polish = rate

    def noted(*a, **k):
        run = found(*a, **k)
        if run:
            write(card=round(bench.worked, 1), clock=round(time.time() - began, 1), tries=bench.tries, exact=run.exact, best=director.champion.exact, frames=director.champion.frames, source=run.source)
        return run
    director.found = noted
    if way == "common":
        while not director.families or director.families[0]["step"] < 3:
            director.turn()
        talk.finish("The common part is done")
    else:
        director.run()
    write(rate=round(polished[1] / max(polished[0], 1e-9) / 1e6, 2), card=round(bench.worked, 1), clock=round(time.time() - began, 1), tries=bench.tries, best=director.champion.exact if director.champion else None, end=True, jobs=director.jobs)


def judge(folder: Path, at_once: int = 3) -> None:
    """The real game drives the best run of every beginning and way. The verdict lies beside the curve."""
    from concurrent.futures import ThreadPoolExecutor
    from kartsearch.core import files, store
    from kartsearch.core.judge import Judge
    from kartsearch.core.starts import Starts

    def one_of(curve: Path) -> str:
        data = folder / "data" / curve.stem
        project = store.Project(next((data / "projects").iterdir()))
        runs = [project.find(store.run_id(f))[1] for f in project.files()]
        if not runs:
            return f"{curve.stem}: no run"
        run = min(runs, key=lambda r: r.exact)
        emulator = files.emulator(data) if (data / "settings.json").exists() else files.emulator(store.folder())
        try:
            said = Judge(project.folder, Starts(data / "starts", emulator)).check(run)
        finally:
            emulator.stop()
        store.write(curve.with_suffix(".verdict"), dict(run=run.id, frames=run.frames, time=run.time, judged=said.get("frames"), **{k: said.get(k) for k in ("verdict", "reason", "frame", "judge")}))
        return f"{curve.stem}: {run.time} ({run.frames} frames), {said['verdict']}, the game counts {said.get('frames')}" + (f", {said['reason']}" if said.get("reason") else "")
    with ThreadPoolExecutor(at_once) as pool:           # the common parts are not judged: they are only the first half of the others
        for text in pool.map(one_of, [c for c in sorted(folder.glob("*.jsonl")) if "-common-" not in c.name]):
            print(text, flush=True)


def read(folder: Path) -> dict:
    """{(map, way): [(facts, lines) of every beginning]}"""
    out = {}
    for p in sorted(folder.glob("*.jsonl")):
        lines = [json.loads(t) for t in p.read_text(encoding="utf-8").splitlines() if t.endswith("}")]
        if len(lines) > 1:
            out.setdefault((lines[0]["map"], lines[0]["way"]), []).append((lines[0], lines[1:]))
    return out


def pairs(folder: Path, known: dict, against: str = "mixture", points=(100, 200, 300)) -> str:
    """The ways against each other: only the differences within the same beginning, from which every way went on. And how far the mixture is behind the best known race."""
    got = {k: {f["beginning"]: (f, lines) for f, lines in v if lines[-1].get("end")} for k, v in read(folder).items()}
    at = lambda lines, p: min(l["best"] for l in lines if l.get("best") and l["card"] <= p)
    signed = lambda d: f"{d * .0166:+.2f} s ({d:+.1f})"
    out = []
    for map_ in dict.fromkeys(m for m, _ in got):
        base = {b: x for b, x in got.get((map_, against), {}).items() if x[0].get("fork")}
        if not base:
            continue
        ways = [w for m, w in got if m == map_]
        out.append(f"\n{map_}: each way minus the {against}, after the same common part, in seconds (frames). Below 0 the way was faster. Times of our copy, not judged yet")
        out.append(f"{'':10}{'card':>8}" + "".join(f"{f'beginning {b}':>18}" for b in sorted(base)) + f"{'median':>18}{'ahead':>10}")
        for way in [w for w in ways if w not in (against, "common")]:
            for p in points:
                d = {b: at(got[map_, way][b][1], p) - at(base[b][1], p) for b in sorted(base) if b in got[map_, way]}
                if d:
                    out.append(f"{way if p == points[0] else '':10}{f'{p:g} s':>8}" + "".join(f"{signed(d[b]) if b in d else '-':>18}" for b in sorted(base)) + f"{signed(median(d.values())):>18}{f'{sum(x < -.05 for x in d.values())} of {len(d)}':>10}")
        out.append("Five pairs can show only large differences.")
        for way in ways:
            out.append(f"{way:10}million tries for each second of polishing: " + ", ".join(f"{got[map_, way][b][1][-1].get('rate', 0):.1f}" for b in sorted(got[map_, way])))
        if map_ in known:
            out.append(f"{map_}: the {against} behind the best known race ({known[map_]:,} frames), by seconds of the card since the beginning")
            whole = {}
            for b, (_, lines) in base.items():
                if b in got.get((map_, "common"), {}):
                    before = lines[0]["before"]
                    whole[b] = [*got[map_, "common"][b][1], *(l | dict(card=l["card"] + before) for l in lines)]
            for p in (15, 30, 60, 90, 120, 150, 200, 250, 300, 350, 400, 450):
                late = sorted(at(lines, p) - known[map_] for lines in whole.values() if lines[-1]["card"] >= p and any(l.get("best") and l["card"] <= p for l in lines))
                if late:
                    out.append(f"{p:>8g} s   median {signed(median(late))}, best {signed(late[0])}, worst {signed(late[-1])}, {len(late)} beginnings")
    return "\n".join(out)


def show(folder: Path, by: str = "card") -> str:
    """The tables: median, best and worst beginning at fixed points."""
    from kartsearch.core import times
    text = lambda f: f"{times.total(ceil(f))} ({ceil(f):,})" if f < 1e9 else "none yet"
    out, got = [], read(folder)
    said = lambda f: (json.loads(p.read_text(encoding="utf-8"))["verdict"] if (p := folder / f"{f['map']}-{f['way']}-{f['beginning']}.verdict").exists() else "not judged yet")
    for map_ in dict.fromkeys(m for m, _ in got):
        ways = [w for m, w in got if m == map_]
        facts = got[map_, ways[0]][0][0]
        out.append(f"\n{map_}, {facts['driver']}, {facts['laps']} laps: time (frames) of the best run after so many seconds of the card. Share {facts['share']:g}, {facts['card']}")
        budget = max(f["budget"] for w in ways for f, _ in got[map_, w])
        points = [p for p in (15, 30, 60, 120, 180, 240, 300, 450, 600, 900, 1200, 1800, 2700, 3600, 5400, 7200) if p < budget] + [budget]
        out.append(f"{'':10}{'':8}" + "".join(f"{p:>18g}" for p in points))
        for way in ways:
            runs, rows = got[map_, way], []
            for p in points:                    # a beginning that ended earlier says nothing about later points
                rows.append(sorted(min((l["best"] for l in lines if l.get("best") and l[by] <= p), default=1e9) for _, lines in runs if lines[-1][by] >= .97 * p))
            for name, pick in (("median", median), ("best", min), ("worst", max)):
                out.append(f"{way if name == 'median' else '':10}{name:8}" + "".join(f"{text(pick(r)) if r else '-':>18}" for r in rows))
            last = [lines[-1] for _, lines in runs]
            words = [said(f) for f, _ in runs]
            out.append(f"{'':10}the best run of each beginning, by the real game: " + ", ".join(f"{words.count(w)} {w}" for w in dict.fromkeys(words)))
            seeds = sorted({f["seed_run"] for f, _ in runs if f.get("seed_run")})
            opening = f"saved run {', '.join(seeds)}" if seeds else f"the opening is free from frame {', '.join(sorted({str(f.get('opening')) for f, _ in runs}))} on"
            out.append(f"{'':10}{len(runs)} beginnings, {opening}, version {', '.join(sorted({f['version'] for f, _ in runs}))}, on the clock {median(l['clock'] for l in last):.0f} s, tries {median(l['tries'] for l in last) / 1e9:.1f} billion")
    return "\n".join(out)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--maps", nargs="+", default=["mc1", "rr"])
    p.add_argument("--driver", default="dkjr")
    p.add_argument("--laps", type=int, default=5)
    p.add_argument("--ways", nargs="+", default=["mixture"])
    p.add_argument("--beginnings", type=int, default=5)
    p.add_argument("--seconds", type=float, default=300, help="of the card, for each beginning")
    p.add_argument("--fork", type=float, default=0, help="compare the ways: seconds of the card for each way after the common part")
    p.add_argument("--first", type=int, default=1, help="the number of the first beginning")
    p.add_argument("--known", nargs="*", default=[], help="the best known races, for example mc1=2992 rr=4802")
    p.add_argument("--share", type=float, default=1.0)
    p.add_argument("--until", type=float, help="begin nothing new after this time (seconds since 1970)")
    p.add_argument("--out", type=Path, default=Path("measured"))
    p.add_argument("--show", type=Path)
    p.add_argument("--judge", type=Path)
    p.add_argument("--run", type=Path, help="start each search from this saved run and measure CUDA event time")
    p.add_argument("--one", nargs=3, help=argparse.SUPPRESS)
    a = p.parse_args()
    known = {k: int(v) for k, v in (x.split("=") for x in a.known)}
    if a.judge:
        judge(a.judge.resolve())
        return print(show(a.judge))
    if a.show:
        return print(pairs(a.show, known) or show(a.show))
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if a.run:
        from kartsearch.search.director import SEARCH_WAYS

        if a.fork or not isfinite(a.seconds) or a.seconds <= 0 or not 0 < a.share <= 1 or a.beginnings < 1 or any(w not in SEARCH_WAYS for w in a.ways):
            p.error("--run needs valid ways, a positive budget and beginning count, a share from 0 to 1, and no --fork")
        for beginning in range(a.first, a.first + a.beginnings):
            for way in a.ways:
                result = from_run(a.run, way, beginning, a.seconds, a.share, out)
                print(way, beginning, json.dumps(result), flush=True)
                if not result["end"]:
                    raise SystemExit(1)
        return
    if a.one:
        return one(a.one[0], a.driver, a.laps, a.one[1], int(a.one[2]), a.fork or a.seconds, a.share, out, a.fork > 0 and a.one[1] != "common")
    for beginning in range(a.first, a.first + a.beginnings):    # all ways in turn, so that a measurement that is cut short is still a fair one
        for n, map_ in enumerate(a.maps):
            turn = (beginning + n) % len(a.ways)                # another order of the ways each time
            for way in ["common"] * (a.fork > 0) + a.ways[turn:] + a.ways[:turn]:
                if a.until and time.time() > a.until:
                    print("The time is over. Nothing new begins")
                    return print(show(out))
                file = out / f"{map_}-{way}-{beginning}.jsonl"
                if file.exists() and '"end": true' in file.read_text(encoding="utf-8"):
                    continue                    # measured before
                code = [sys.executable, __file__, "--one", map_, way, str(beginning), "--driver", a.driver, "--laps", str(a.laps), "--seconds", str(a.seconds), "--share", str(a.share), "--fork", str(a.fork), "--out", str(out)]
                try:
                    done = subprocess.run(code, timeout=120 + 4 * max(a.fork, a.seconds, 300) / a.share)
                except subprocess.TimeoutExpired:
                    print(map_, way, beginning, "took too long and was ended")
                    continue
                lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
                if way == "common" and (done.returncode or not lines or '"end": true' not in lines[-1]):
                    print(map_, beginning, "the common part failed, so this beginning is left out", flush=True)
                    break
                print(map_, way, beginning, "failed" if done.returncode or len(lines) < 2 else lines[-1], flush=True)
    print(pairs(out, known) or show(out))


if __name__ == "__main__":
    main()
