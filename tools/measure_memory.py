"""Measures which bytes of the console's memory honest races change, for the judge's list (kartsearch/core/honest.json). This is how the judge gets to know a new map:

    python tools/measure_memory.py race.json --drives 240                 # race.json: any finished race on the new map (at least two laps)
    python tools/measure_memory.py race.json --drives 240 --seed 9 --check     # afterwards, with drives that the list has never seen: how many would it refuse? Writes nothing

The race shows the way round the map. Then bad drivers (messy.lua) drive there: they crash, fall, get rescued, go the wrong way, stand still, hold a slide, press everything. All kinds of drivers,
good and bad starts, short and long ones. Each drive is driven once more by its buttons alone, exactly as the judge does it, and every byte that changes between GO and the finish is noted.

An address belongs on the list for two reasons together: a plain drive changes it, and the routine of the game that writes it is known. Never because a race that we would like to count changes it.
BizHawk's Snes9x core does not tell which routine writes. So a map is entered by this program only if 240 drives or more on it changed nothing there that is not on the list already. Otherwise nothing is written, the
judge goes on saying "trouble" for this map, and the last lines tell what a person has to do. Every change of the list voids all verdicts; so nothing is written either when nothing is new."""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from kartsearch.core import files, judge, maps, store            # noqa: E402
from kartsearch.core.runs import COUNTDOWN, STANDARD, Run, load  # noqa: E402
from kartsearch.core.starts import Starts                        # noqa: E402

STACK = "what the waiting game has put on its stack: return addresses and saved registers"
CRITICAL = [("0x0002C", "0x00031", "the mode of the game, the number of players or the class"), ("0x00124", "0x00125", "the number of the map"), ("0x01012", "0x01013", "the number of the driver"),
            ("0x00148", "0x0014B", "the number of checkpoints or the place of the finish line"), ("0x00710", "0x0076F", "the table of the driver's speeds"), ("0x00B00", "0x00BFF", "the table of the kinds of ground"),
            ("0x10000", "0x13FFF", "the map"), ("0x15000", "0x15FFF", "the map of the checkpoints"), ("0x19000", "0x1A07F", "the table of the right directions"),
            ("0x01FED", "0x01FF0", STACK), ("0x01FF3", "0x01FF7", STACK), ("0x01FF9", "0x01FFB", STACK), ("0x01FFE", "0x01FFE", STACK)]

LEAST = 240                 # drives for each new map. On an entered map the judge says "refused" where it said "trouble" before, and lists from too few drives have refused honest races


def named(file: Path) -> np.ndarray:
    """Which addresses are on the list."""
    mask = np.zeros(judge.RAM + judge.CART, bool)
    for a, b, *_ in json.loads(file.read_text(encoding="utf-8"))["honest"]:
        mask[int(a, 16):int(b, 16) + 1] = True
    return mask


def spans(at: np.ndarray) -> list[np.ndarray]:
    return np.split(at, np.flatnonzero(np.diff(at) > 1) + 1) if len(at) else []


def middle(m: judge.Memory) -> np.ndarray:
    """The middle of the road along the second lap of a race: x and y in pixels, every eighth frame. Fast drives keep to the edges, and a bad driver would only fall there."""
    ram = np.frombuffer(m.first, "u1")
    ground = ram[0xB00:0xC00][ram[0x10000:0x14000]].reshape(128, 128)
    rows = judge.rows(m)
    way = rows[rows[:, 3] == judge.LAP_1 + 1][::8, 1:3] / 65536
    kind = lambda p: ground[int(p[1]) // 8 % 128, int(p[0]) // 8 % 128]
    under = np.array([kind(p) for p in way])
    road, out = {k for k in np.unique(under) if (under == k).mean() > .2}, []
    for before, p, after in zip(np.roll(way, 2, 0), way, np.roll(way, -2, 0)):
        d = (after - before) / max(np.hypot(*(after - before)), 1e-9)
        side = np.array([-d[1], d[0]])
        ends = [next((s for s in range(0, 60, 2) if kind(p + sign * s * side) not in road), 60) for sign in (1, -1)]
        out.append(p + side * (ends[0] - ends[1]) / 2 if min(ends) > 0 else p)
    out = np.array(out)
    return sum(np.roll(out, k, 0) for k in range(-3, 4)) / 7


def countdown(r: random.Random) -> bytes:
    """Good and bad starts: too early, too late, not at all."""
    kind = r.random()
    if kind < .5:
        return STANDARD
    first = r.randrange(COUNTDOWN)
    return bytes(COUNTDOWN) if kind < .6 else bytes([0] * first + [1] * (COUNTDOWN - first))


def main() -> None:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("runs", nargs="+", type=Path)
    a.add_argument("--drives", type=int, default=240)
    a.add_argument("--at-once", type=int, default=6)
    a.add_argument("--seed", type=int, default=1)
    a.add_argument("--out", type=Path, default=HERE.parent / "kartsearch/core/honest.json")
    a.add_argument("--check", action="store_true", help="write nothing; say which drives the present list would refuse")
    a.add_argument("--keep", type=Path, help="keep the finished drives as run files in this folder")
    a = a.parse_args()
    emulator = files.emulator()
    starts, ways, known = Starts(emulator.work.parents[1] / "starts", emulator), {}, {}
    total, grown, done, outside, timed = np.zeros(judge.RAM + judge.CART, bool), [], [], [], []
    known_bytes = named(a.out)

    def honest(run: Run) -> judge.Memory:
        got = emulator.race(run.words(), COUNTDOWN, judge.LAP_1 + run.laps, starts.get(run.map, run.driver, run.wait).state, after=0)
        c = judge.Case(run, {"power-on": got}, {})
        for rule in (judge.clocked, judge.splits, judge.result)[:3 if len(c.crossed) == run.laps else 2]:      # the rules about times must hold in plain drives as well
            try:
                rule(c)
            except judge.Refused as no:
                timed.append(f"{run.map} {run.driver}, frame {no.frame}: {no}")
        return c.memory

    def note(run: Run, m: judge.Memory, how: str) -> None:
        touched = m.touched()
        new = touched & ~total
        total[new] = True
        lap = int(m.bytes(judge.LAP)[-1, 0]) - judge.LAP_1
        grown.append(int(new.sum()))
        done.append((run.map, run.driver, how, m.last, lap >= run.laps))
        if (touched & ~known_bytes).any():
            outside.append(len(done))
        print(f"{len(done):4} {run.map:4}{run.driver:9}{how:8} {m.last:6} frames, {'finished' if lap >= run.laps else f'lap {lap + 1}':9} {touched.sum():5} bytes, {new.sum():4} new, {total.sum()} in all"
              + (f": {' '.join(judge.place(int(i)) for i in np.flatnonzero(new)[:6])}" if 0 < new.sum() <= 20 else ""), flush=True)

    for file in a.runs:
        run = load(file)
        m = honest(run)
        note(run, m, "given")
        known[run.map] = emulator.work / f"way-{run.map}.txt"
        known[run.map].write_text("\n".join(f"{x:.1f} {y:.1f}" for x, y in middle(m)) + "\n")

    def one(n: int):
        r = random.Random(a.seed * 100003 + n)
        map_, driver = list(known)[n % len(known)], [d for d in maps.DRIVERS if d not in maps.KARTS][n // len(known) % (len(maps.DRIVERS) - len(maps.KARTS))]
        how = ("tidy", "messy", "messy", "awful", "junk")[n // len(known) % 5]
        calm, foolish = dict(tidy=(900, 60), messy=(400, 150), awful=(150, 400), junk=(30, 9000))[how]
        most, start_ = r.choice((6000, 9000, 15000)) if how != "junk" else r.choice((3000, 6000, 20000)), starts.get(map_, driver)
        out = emulator.run_job("messy", [maps.buttons(p) for p in countdown(r)], script=HERE / "messy.lua", files={"way.txt": known[map_], "countdown.State": start_.state[0]}, seed=r.randrange(1 << 30), calm=calm, foolish=foolish, speed=r.randrange(450, 1000, 50),
                            most=COUNTDOWN + most, finish=judge.LAP_1 + 5, state="countdown.State", map=start_.map, driver=start_.driver)
        pads = bytes(maps.pad(int(v)) for v in (out / "words.out").read_text().split())
        shutil.rmtree(out, ignore_errors=True)
        run = Run(map_, driver, 5, pads[:COUNTDOWN], pads[COUNTDOWN:], source=f"{how} drive")
        return run, honest(run), how

    for map_ in known:                                      # the starts one after the other, so that nobody makes the same one twice
        for driver in (d for d in maps.DRIVERS if d not in maps.KARTS):
            starts.get(map_, driver)
    began = time.monotonic()
    with ThreadPoolExecutor(a.at_once) as pool:
        for n, (run, m, how) in enumerate(pool.map(one, range(a.drives)), 1):
            note(run, m, how)
            if n % 12 == 0:
                print(f"     about {(time.monotonic() - began) / n * (a.drives - n) / 60:.0f} minutes left", flush=True)
            if a.keep and done[-1][4]:
                run.crossings = judge.exact(m, [int(np.argmax(m.bytes(judge.LAP)[:, 0] >= judge.LAP_1 + k)) for k in range(1, 6)])
                run.save(a.keep)
    where = lambda at: " ".join(judge.place(int(p[0])) + (f"-{judge.place(int(p[-1]))[3:]}" if len(p) > 1 else "") for p in spans(at)[:40])
    emulator.clean()
    if timed:
        sys.exit(f"Not entered. The judge's rules about times object to plain drives ({len(timed)} times), so a rule is wrong: {'; '.join(timed[:5])}")
    if a.check:
        print(f"{len(done)} drives, {sum(d[4] for d in done)} finished, {sum(d[3] for d in done)} frames. The present list would refuse {len(outside)} of them: {sorted(outside)[:20]} {where(np.flatnonzero(total & ~known_bytes))}")
        return
    wrong = [what for x, y, what in CRITICAL if total[int(x, 16):int(y, 16) + 1].any()]
    if wrong or total[judge.RAM:].any():
        sys.exit(f"Not entered. Honest drives changed {wrong or 'the cartridge RAM'}, which the judge calls critical everywhere. A person has to find out what this map does there, and to make a rule for it")
    here, before = sorted(known), json.loads(a.out.read_text(encoding="utf-8"))
    told = dict(maps=here, drives=len(done), finished=sum(d[4] for d in done), frames=sum(d[3] for d in done), last_new_in_drive=max((i for i, n in enumerate(grown) if n), default=-1) + 1,
                made=time.strftime("%Y-%m-%d"))
    print(told)
    if (new := np.flatnonzero(total & ~known_bytes)).size:
        sys.exit(f"Not entered: {', '.join(here)}. {new.size} bytes changed that are not on the list: {where(new)}\nThis needs a person with a debugger: find the routine that writes each of them, "
                 f"see that it is an ordinary part of driving, and write the address with the routine into {a.out.name} under \"honest\". Then run this again")
    if a.drives < LEAST * len(here):
        sys.exit(f"Not entered: {', '.join(here)}. Nothing outside the list was changed, but {a.drives} drives are too few to say so. It takes --drives {LEAST * len(here)} or more")
    if set(here) <= set(before["maps"]):
        print("Nothing to write: these maps are on the list, and nothing new was changed")
        return
    d = before | dict(maps=sorted({*before["maps"], *here}), repeats=before.get("repeats", []) + [told])
    store.write(a.out, text(d).encode())
    print(f"Entered: {', '.join(here)}. All verdicts are void now. Next: --check with another --seed")


def text(d: dict) -> str:
    """honest.json: one range to a line."""
    lines = lambda items: ",\n".join("  " + json.dumps(i) for i in items)
    head = {k: v for k, v in d.items() if k not in ("critical", "honest")}
    out = json.dumps(head, indent=1)[:-2] + ',\n "critical": [\n' + lines(d["critical"]) + '\n ],\n "honest": [\n' + lines(d["honest"]) + "\n ]\n}\n"
    assert json.loads(out) == d
    return out


if __name__ == "__main__":
    main()
