"""The judge: decides whether a race counts. Only the real game decides, never our own copy of its rules, and never what a file says about itself.

    j = Judge(project folder, starts)
    j.check(run)        # the unmodified game drives it twice, once from the countdown and once from power-on: verified, refused, or trouble
    j.verdict(run)      # what was said about exactly this run by exactly this judge with these files, or None
    j.trace(run)        # what the game did in every frame

A verdict is "verified" when no rule in RULES objects. "refused" says that the run is wrong; "trouble" says nothing about the run, and is never kept."""
from __future__ import annotations

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from kartsearch.core import maps, store, times
from kartsearch.core.runs import COUNTDOWN, Run

HERE = Path(__file__).resolve().parent
RAM, CART, PAGE = 0x20000, 0x800, 256                   # sizes of the work RAM, the cartridge RAM, and the pieces in which the emulator hands them over
MODE, PLAYERS, CLASS, PADS, CLOCK = 0x2C, 0x2E, 0x30, 0x20, 0x100        # places in the work RAM
MAP, DRIVER, LINE, SPLITS, LAP, RESULT = 0x124, 0x1012, 0x14A, 0x0F2C, 0x10C1, 0x10F2
TIME_TRIAL, ONE_PLAYER, CLASS_100, LAP_1 = 4, 2, 2, 128
LISTS, LIST = 0x660, 20                                 # in the cartridge RAM: the record lists of the 20 maps; five races and the best lap, three bytes each, after a sum of two bytes
NO_TIME = bytes([0x99, 0x59, 0x0A])                     # an empty place in a list
TURNS = 0x38                                             # in the work RAM: the game counts here how often its main loop has gone round, once in a frame
TICK, LONGEST = 166, 36143                              # ten-thousandths of a second in a frame; the last frame in which the game's clock still counts (tick 36,144 is 9'59"99, then it stands)
DOMAINS = {"WRAM": RAM, "VRAM": 0x10000, "CARTRAM": CART, "CARTROM": 0x80000}       # what the Snes9x core shows of the console; BizHawk's other cores show more, for example APURAM and CGRAM
BOOKS = "Waterbox PageData"                             # BizHawk's own notes about the core's memory. Loading a state adds one page to them, so they differ between the two ways
FILES = ("judge.py", "honest.json", "runs.py", "starts.py", "../platform/windows/emulator.py", "../platform/windows/player.lua", "../platform/windows/bizhawk.json")


class Refused(Exception):
    """The run does not count: a sentence, the first frame concerned, and what kind of objection it is, if the name of the rule does not say enough."""

    def __init__(self, reason: str, frame: int | None = None, kind: str | None = None):
        super().__init__(reason)
        self.reason, self.frame, self.kind = reason, None if frame is None else int(frame), kind


class Trouble(Exception):
    """The judge could not do its work. This says nothing about the run."""


class Differs(Exception):
    """The two replays part. If they do the same again, the run is refused, otherwise it is trouble."""

    def __init__(self, reason: str, frame: int | None, what):
        super().__init__(reason)
        self.reason, self.frame, self.what = reason, frame, what


def place(address: int) -> str:
    """An address as people who know the console write it."""
    return f"${0x7E0000 + address:06X}" if address < RAM else f"cartridge RAM ${address - RAM:03X}"


def bcd(digits: np.ndarray) -> np.ndarray:
    """Numbers with two decimal digits in a byte, the lowest byte first; -1 if one of them is no digit."""
    out, d = np.zeros(len(digits), "i8"), digits.astype("i8")
    for i in range(d.shape[1]):
        out += ((d[:, i] >> 4) * 10 + (d[:, i] & 15)) * 100 ** i
    return np.where(((d >> 4 > 9) | (d & 15 > 9)).any(1), -1, out)


def clock(raw: np.ndarray) -> np.ndarray:
    """The game's times in ten-thousandths of a second. Each has three words: the four digits after the second, seconds, minutes. -1 if it is no time."""
    low, seconds, minutes = bcd(raw[:, :2]), bcd(raw[:, 2:3]), bcd(raw[:, 4:5])
    return np.where((low < 0) | (seconds < 0) | (seconds > 59) | (minutes < 0) | (raw[:, 3] != 0) | (raw[:, 5] != 0), -1, low + 10000 * (seconds + 60 * minutes))


class Memory:
    """The console's work RAM and cartridge RAM in every frame of a race, as emulator.race() gives it: the pages that have changed, frame 0 (GO) whole."""

    def __init__(self, raw: bytes):
        starts, counts, at = [], [], 0
        while at + 2 <= len(raw):
            n = raw[at] | raw[at + 1] << 8
            starts.append(at + 2)
            counts.append(n)
            at += 2 + n * (PAGE + 2)
        if at != len(raw) or not counts or counts[0] != (RAM + CART) // PAGE:
            raise Trouble("The emulator's record of the memory is not complete")
        c, b = np.array(counts), np.frombuffer(raw, "u1")
        s = np.repeat(np.array(starts), c) + (PAGE + 2) * (np.arange(c.sum()) - np.repeat(np.cumsum(c) - c, c))
        self.raw, self.last = raw, len(c) - 1                   # the number of the last frame
        self.frame, self.page = np.repeat(np.arange(len(c)), c), b[s].astype("i4") | b[s + 1].astype("i4") << 8
        self.data = np.lib.stride_tricks.sliding_window_view(b, PAGE)[s + 2]
        if (self.page[:counts[0]] != np.arange(counts[0])).any():
            raise Trouble("The emulator's record of the memory is not complete")
        self.first = self.data[:counts[0]].tobytes()

    def bytes(self, address: int, size: int = 1) -> np.ndarray:
        """[frame][size]"""
        out = np.empty((self.last + 1, size), "u1")
        for i in range(size):
            of = np.flatnonzero(self.page == (address + i) // PAGE)
            out[:, i] = self.data[of, (address + i) % PAGE][np.searchsorted(self.frame[of], np.arange(self.last + 1), "right") - 1]
        return out

    def word(self, address: int) -> np.ndarray:
        b = self.bytes(address, 2).astype("i8")
        return b[:, 0] | b[:, 1] << 8

    def changes(self):
        """Every change of a page: frame, page, and which of its bytes are new."""
        order = np.lexsort((self.frame, self.page))
        page, data = self.page[order], self.data[order]
        again = np.flatnonzero(page[1:] == page[:-1])
        return self.frame[order][again + 1], page[again + 1], data[again + 1] != data[again]

    def touched(self) -> np.ndarray:
        """Which bytes change at all after GO."""
        out = np.zeros((RAM + CART) // PAGE * PAGE, bool)
        _, page, new = self.changes()
        for p in np.unique(page):
            out[p * PAGE:(p + 1) * PAGE] = new[page == p].any(0)
        return out


def first_difference(a: Memory, b: Memory) -> tuple[int, int]:
    """Frame and address at which two records part."""
    for n in range(min(a.last, b.last) + 1):
        x, y = a.frame == n, b.frame == n
        if x.sum() != y.sum() or (a.page[x] != b.page[y]).any() or (a.data[x] != b.data[y]).any():
            whole = [{int(p): d for p, d in zip(m.page[m.frame <= n], m.data[m.frame <= n])} for m in (a, b)]
            for p in range((RAM + CART) // PAGE):
                if (new := np.flatnonzero(whole[0][p] != whole[1][p])).size:
                    return n, p * PAGE + int(new[0])
    return min(a.last, b.last) + 1, 0


class Case:
    """One run with both replays: "countdown" and "power-on"."""

    def __init__(self, run: Run, replays: dict[str, dict], facts: dict):
        self.run, self.replays, self.facts = run, replays, facts
        self.memories = {way: Memory(r["memory"]) for way, r in replays.items()}
        self.memory = self.memories["power-on"]
        self.last = self.memory.last
        self.laps = self.memory.bytes(LAP)[:, 0].astype(int)
        over = [np.flatnonzero(self.laps >= LAP_1 + n) for n in range(1, run.laps + 1)]
        self.crossed = [int(f[0]) for f in over if f.size]      # the frames in which the laps were completed

    def at(self, way: str, moment: str) -> dict:
        """Size and hash of each of the console's memories at a moment: go, end, after."""
        facts = self.replays[way]["facts"]
        return {k.split(".", 1)[1]: v for k, v in facts.items() if k.startswith(moment + ".") and k != f"{moment}.{BOOKS}"}


# ---- the rules. Each looks at a case and objects by raising Refused, Trouble or Differs
def program(c: Case) -> None:
    """The emulator, its core and the game inside are the known ones."""
    for r in c.replays.values():
        f = r["facts"]
        if f.get("version") != c.facts["emulator"].split()[-1] or f.get("system") != "SNES":
            raise Trouble(f"The emulator says that it is {f.get('system')} {f.get('version')}, not {c.facts['emulator']}")
        if f.get("core", "not said") not in (c.facts["core"], "not said"):          # what the console shows (below) decides; this can only object
            raise Trouble(f"The emulator has loaded its core {f['core']}. The judge needs {c.facts['core']}")
        if f.get("movie") != "false" or any(k.startswith("option.") for k in f):
            raise Trouble("The emulator plays a movie, or has special options for this game")
    for way in c.replays:
        for moment in ("go", "end"):
            there = c.at(way, moment)
            if {k: int(v.split()[0]) for k, v in there.items()} != DOMAINS or f"{moment}.{BOOKS}" not in c.replays[way]["facts"]:
                raise Trouble(f"Another core than {c.facts['core']} is running: it shows the memories {', '.join(there) or 'of no console'}")
            if there["CARTROM"].split()[1].lower() != c.facts["rom"]:
                raise Trouble("The game inside the console is not the unmodified one")


def start(c: Case) -> None:
    """Both replays stand at the start of the right race: map, driver, time trial, the clock at its first tick, no record yet."""
    run, (a, b) = c.run, c.memories.values()
    if a.first != b.first or c.at("countdown", "go") != c.at("power-on", "go"):
        raise Trouble("The race began differently from the countdown and from power-on")
    ram = b.first
    if ram[MAP] != maps.MAPS[run.map].number or ram[DRIVER] != maps.DRIVERS[run.driver].number:
        raise Trouble("The menus led to another map or driver")
    if (ram[MODE], ram[PLAYERS], ram[CLASS]) != (TIME_TRIAL, ONE_PLAYER, CLASS_100):
        raise Trouble("The menus did not lead to a time trial")
    if c.laps[0] != LAP_1 - 1 or ticks(b)[0] != TICK:
        raise Trouble("The race did not begin at GO")
    if ram[RAM:] != bytes(LISTS) + (sum(NO_TIME * 6).to_bytes(2, "little") + NO_TIME * 6) * 20 + bytes(CART - LISTS - 20 * LIST):
        raise Trouble("The game did not begin with an empty record list: save data from somewhere else was loaded")


def ticks(m: Memory) -> np.ndarray:
    """The running clock in ten-thousandths of a second."""
    return clock(m.bytes(CLOCK, 6))


def pressed(c: Case) -> None:
    """In every frame the game read exactly the buttons of the run, and nothing from the second pad."""
    words = np.array(c.run.words()[COUNTDOWN - 1:][:c.last + 1])
    for m in c.memories.values():
        n = min(len(words), m.last + 1)
        if (wrong := np.flatnonzero((m.word(PADS)[:n] != words[:n]) | (m.word(PADS + 2)[:n] != 0))).size:
            raise Trouble(f"In frame {wrong[0]} the game read other buttons than those of the run. Was a pad or a key pressed?")


def same(c: Case) -> None:
    """Both ways are equal: every byte of memory in every frame, and everything at the end and after it."""
    a, b = c.memories.values()
    if a.raw != b.raw:
        frame, address = first_difference(a, b)
        raise Differs("The race goes differently from the countdown and from power-on", frame, (frame, address))
    for moment in ("end", "after"):
        x, y = c.at("countdown", moment), c.at("power-on", moment)
        if x != y or moment == "after" and any(c.replays["countdown"][k] != c.replays["power-on"][k] for k in ("ram", "cart")):
            raise Differs(f"The console's memory differs {'in the finish' if moment == 'end' else 'after the race'}", c.last, sorted(k for k in x if x[k] != y.get(k)))


def finished(c: Case) -> None:
    """The run's buttons lead to its last finish line."""
    if len(c.crossed) < c.run.laps:
        raise Refused(f"The race does not end: after all of its buttons it is in lap {max(int(c.laps[-1]) - LAP_1 + 1, 1)} of {c.run.laps}", c.last)
    if c.last > LONGEST:
        raise Trouble("The race is longer than the game's clock can count")


def clocked(c: Case) -> None:
    """The game's own clock went on by one tick in every frame."""
    t = ticks(c.memory)
    if (wrong := np.flatnonzero(t != TICK * (np.arange(c.last + 1) + 1))).size:
        raise Refused("The game's clock does not fit the number of frames", wrong[0])


def late(m: Memory, lap: int, frame: int) -> bool:
    """Whether the lap ended after the clock's tick in this frame, with the kart being carried. Then the game counts one frame more."""
    return int(clock(m.bytes(SPLITS + 6 * lap, 6)[frame:frame + 1])[0]) == TICK * (frame + 1)


def splits(c: Case) -> None:
    """The game's list of lap times: nothing at first, then for each lap the clock of the frame in which the lap counter went on, and never changed again. In a frame
    the game first drives the kart, then its clock goes on by a tick, and then it moves a kart that is being carried back after a fall. It looks at the line after each of the two movements ($80:890D).
    So a lap that ends while the kart is carried has the time of one frame more. Nothing else is possible."""
    entries = [c.memory.bytes(SPLITS + 6 * n, 6) for n in range(c.run.laps + 1)]
    if entries[0].any():
        raise Refused("The game's first lap did not begin at 0", np.flatnonzero(entries[0].any(1))[0])
    for n, frame in enumerate(c.crossed, 1):
        want = np.where(np.arange(c.last + 1) < frame, -1, TICK * (frame + late(c.memory, n, frame)))
        if (wrong := np.flatnonzero(clock(entries[n]) != want)).size:
            raise Refused(f"The game's time for lap {n} is not that of the frame in which the lap ended", wrong[0])


def result(c: Case) -> None:
    """Five laps: the game says that the race is over, and its total time is that of the last frame, by the same clock as the last lap."""
    if c.run.laps == 5:
        total = c.memory.bytes(RESULT, 6)[-1:]
        if c.laps[-1] != LAP_1 + 5 or clock(total)[0] != TICK * (c.last + late(c.memory, 5, c.last)):
            raise Refused("The total time that the game shows is not that of the frames driven", c.last)


def memory(c: Case) -> None:
    """In no frame of the race does any memory change that honest races leave alone (honest.json)."""
    honest, critical, known = _honest()
    frame, page, new = c.memory.changes()
    allowed = honest.reshape(-1, PAGE)
    if (bad := np.flatnonzero((new & ~allowed[page]).any(1))).size:
        k = bad[np.lexsort((page[bad], frame[bad]))[0]]
        address = int(page[k]) * PAGE + int(np.flatnonzero(new[k] & ~allowed[page[k]])[0])
        name = next((what for a, b, what in critical if a <= address <= b), None)
        said = f"{place(address)} changed: " + (f"this is {name}, which nothing in a race may change" if name else "no honest race that we have measured changes this memory")
        if frame[k] and (turns := c.memory.word(TURNS))[frame[k]] == turns[frame[k] - 1]:
            said += ". The game's own count of its frames stood still in this frame, so perhaps it was not done in time"
        if c.run.map not in known:
            raise Trouble(f"In frame {frame[k]} {said}. But honest races on {maps.MAPS[c.run.map].name} were not measured yet")
        raise Refused(said, frame[k], "critical memory" if name else "unknown memory")


def entry(hundredths: int, driver: int) -> bytes:
    """A time as the record list keeps it."""
    two = lambda n: n // 10 << 4 | n % 10
    return bytes([two(hundredths % 100), two(hundredths // 100 % 60), hundredths // 6000 | driver // 2 << 4])


def record(c: Case) -> None:
    """Five laps: the game itself has written our time and our best lap, with the driver, into the list of this map, and nothing else into the cartridge."""
    if c.run.laps < 5:
        return
    cart, before, driver = c.replays["power-on"]["cart"], c.memory.first[RAM:], maps.DRIVERS[c.run.driver].number
    total, laps = times_of(c)
    list_ = entry(total, driver) + NO_TIME * 4 + entry(min(laps), driver)
    at = LISTS + LIST * maps.MAPS[c.run.map].number
    want = before[:at] + sum(list_).to_bytes(2, "little") + list_ + before[at + LIST:]
    if cart == before:
        raise Refused("The game did not write this race into its record list", c.last)
    if cart != want:
        raise Refused(f"The game's record list says something else than this race ({cart[at + 2:at + LIST].hex(' ')})", c.last)
    ram = c.replays["power-on"]["ram"]
    if (ram[MAP], ram[DRIVER], ram[MODE]) != (maps.MAPS[c.run.map].number, driver, TIME_TRIAL):
        raise Refused("After the race the game speaks of another map, driver or mode", c.last)


RULES = dict(program=program, start=start, pressed=pressed, same=same, finished=finished, clocked=clocked, splits=splits, result=result, memory=memory, record=record)


# ---- what a verdict tells
def times_of(c: Case) -> tuple[int, list[int]]:
    """The race and its laps in hundredths, as the game shows them: it cuts off the rest, and a lap is the difference of two such times."""
    whole = [0] + [int(clock(c.memory.bytes(SPLITS + 6 * n, 6)[-1:])[0]) // 100 for n in range(1, c.run.laps + 1)]
    return whole[-1], [b - a for a, b in zip(whole, whole[1:])]


def rows(m: Memory) -> np.ndarray:
    """What the kart did: one row per frame, the first at GO: frame, x, y (16.16 fixed point), lap counter, checkpoint, speed, way, state."""
    signed = lambda v: np.where(v >= 0x8000, v - 0x10000, v)
    return np.stack([np.arange(m.last + 1), m.word(0x1018) << 16 | m.word(0x1016), m.word(0x101C) << 16 | m.word(0x101A), m.bytes(LAP)[:, 0].astype("i8"), m.bytes(0x10C0)[:, 0].astype("i8"),
                     signed(m.word(0x10EA)), m.word(0x10A2), m.word(0x10A6)], 1)


def exact(m: Memory, crossed: list[int]) -> list[float]:
    """The frames in which the laps ended, with the fraction of the way at which the kart crossed the line. Rounded up they are the frames that the game counts, also for a lap that ended late."""
    y, line, out = m.word(0x101C) << 16 | m.word(0x101A), int(m.word(LINE)[0]) << 16, []
    for n, f in enumerate(crossed, 1):
        before, after, counts = int(y[f - 1]), int(y[f]), f + late(m, n, f)
        part = (before - line) / (before - after) if before != after else 1.0
        out.append(counts - 1 + part if 0 < part <= 1 else float(counts))
    return out


def notes(c: Case) -> list[str]:
    pads, out = np.frombuffer(c.run.buttons[:c.last], "u1"), []
    if n := int(((pads & 12) == 12).sum()):
        out.append(f"Left and right are pressed together in {n} frames, which an unworn pad does not allow")
    if c.run.laps < 5:
        out.append("The game keeps no record of a race with fewer than five laps, so its lap times and its clock decide alone")
    if laps := [str(n) for n, f in enumerate(c.crossed, 1) if late(c.memory, n, f)]:
        out.append(f"The kart was carried over the line at the end of lap {', '.join(laps)}. The game's clock had gone on already in that frame, so the game counts one frame more there")
    if int(np.diff(c.laps).min(initial=0)) < 0:
        out.append("The kart went back over the line")
    return out


_measured = {}


def _honest():
    """honest.json: which bytes may change, the names of the critical ones, and the maps on which this was measured."""
    file = HERE / "honest.json"
    stamp = file, file.stat().st_mtime_ns
    if stamp not in _measured:
        d, mask = json.loads(file.read_text(encoding="utf-8")), np.zeros(RAM + CART, bool)
        for a, b, *_ in d["honest"]:                    # after the limits: the routines of the game that write there
            mask[int(a, 16):int(b, 16) + 1] = True
        critical = [(int(a, 16), int(b, 16), what) for a, b, what in d["critical"]] + [(RAM, RAM + CART - 1, "the cartridge's own memory")]
        for a, b, _ in critical:
            mask[a:b + 1] = False
        _measured.clear()
        _measured[stamp] = mask, critical, d["maps"]
    return _measured[stamp]


class Judge:
    def __init__(self, folder, starts):
        self.folder, self.starts, self.emulator = Path(folder), starts, starts.emulator
        h = hashlib.sha256()
        for name in FILES:
            h.update((HERE / name).read_bytes().replace(b"\r\n", b"\n"))
        self.version, self._seen = h.hexdigest()[:16], (-1e9, {})         # a change of any of these files voids all verdicts

    def facts(self) -> dict:
        """What the emulator's files are. Lists ask this for every run, so it is looked up once in two seconds."""
        if time.monotonic() - self._seen[0] > 2:
            self._seen = time.monotonic(), self.emulator.facts()
        return self._seen[1]

    @staticmethod
    def inputs(run: Run) -> str:
        """The hash of everything that decides a race: the way through the menus, all buttons, and what they are said to lead to."""
        what = [run.map, maps.MAPS[run.map].number, run.driver, maps.DRIVERS[run.driver].number, run.laps, run.wait, maps.way(run.map, run.driver), run.words()]
        return hashlib.sha256(json.dumps(what).encode()).hexdigest()

    # ---- judging
    def check(self, run: Run, picture=None) -> dict:
        """Lets the real game drive the run twice and says what it thinks. picture: where to put a picture of the game's result screen. Trouble is tried once more."""
        self._seen = -1e9, {}
        facts, before, name = self.facts(), None, None
        if not facts["ok"]:
            return self._say(run, facts, dict(verdict="trouble", kind=None, reason=". ".join(facts["problems"]), frame=None))
        for again in (True, False):
            try:
                case = self._drive(run, facts, picture)
                for name, rule in RULES.items():
                    rule(case)
                said = dict(verdict="verified", kind=None, reason=f"The game drove it twice, from the countdown and from power-on, and shows {times.text(times_of(case)[0])}", frame=None)
            except Refused as no:
                said = dict(verdict="refused", kind=no.kind or name, reason=no.reason, frame=no.frame)
            except Differs as no:
                if again or no.what != before:
                    before, said = no.what, dict(verdict="trouble", kind=None, reason=no.reason + ", and not twice in the same way", frame=no.frame)
                    if again:
                        continue
                else:
                    said = dict(verdict="refused", kind=name, reason=no.reason, frame=no.frame)
            except (Trouble, RuntimeError, OSError, ValueError) as error:             # EmulatorError is a RuntimeError
                said = dict(verdict="trouble", kind=None, reason=str(error) or type(error).__name__, frame=None)
                if again:
                    continue
            break
        if said["verdict"] == "trouble":
            return self._say(run, facts, said)
        return self._say(run, facts, said, case, picture)

    def _drive(self, run: Run, facts: dict, picture) -> Case:
        """Both replays, side by side, each with a folder of its own."""
        start_, finish, after = self.starts.get(run.map, run.driver, run.wait), LAP_1 + run.laps, 600 if run.laps == 5 else 0
        with ThreadPoolExecutor(2) as pool:
            jobs = {"countdown": pool.submit(self.emulator.race, run.words(), COUNTDOWN, finish, start_.state, after),
                    "power-on": pool.submit(self.emulator.race, start_.way + run.words(), len(start_.way) + COUNTDOWN, finish, None, after, bool(picture))}
            return Case(run, {way: job.result() for way, job in jobs.items()}, facts)

    def _say(self, run: Run, facts: dict, said: dict, case: Case | None = None, picture=None) -> dict:
        d = dict(run=run.id, inputs=self.inputs(run), **said, map=run.map, driver=run.driver, of_laps=run.laps, frames=None, driven=None, hundredths=None, time=None, laps=[], best_lap=None, crossings=[], exact=None,
                 replays=[], notes=[], rom=facts["rom"], emulator=facts["emulator"], core=facts["core"], files=facts["key"], judge=self.version, made=time.strftime("%Y-%m-%d %H:%M:%S"))
        if case is None:
            return d
        d["crossings"] = exact(case.memory, case.crossed)
        d["replays"] = [dict(way=way, frames=m.last, memory=hashlib.sha256(m.raw).hexdigest(), go=case.at(way, "go"), end=case.at(way, "end"), after=case.at(way, "after")) for way, m in case.memories.items()]
        d["notes"] = notes(case)
        if said["verdict"] == "verified":
            total, laps = times_of(case)
            d |= dict(frames=case.last + late(case.memory, run.laps, case.last), driven=case.last, hundredths=total, time=times.text(total), laps=[times.text(n) for n in laps], best_lap=times.text(min(laps)), exact=d["crossings"][-1])
        way = rows(case.memory).astype("<i8").tobytes()
        d["trace"] = hashlib.sha256(way).hexdigest()
        store.write(self.folder / "traces" / f"{run.id}.bin", way)
        if picture and case.replays["power-on"].get("picture"):
            store.write(Path(picture), case.replays["power-on"]["picture"])
        store.write(self.folder / "verdicts" / f"{run.id}.json", d)
        return d

    # ---- what was said before
    def verdict(self, run: Run) -> dict | None:
        """The kept verdict, if it was given for exactly these inputs, with these files, by this judge."""
        d = store.read(self.folder / "verdicts" / f"{run.id}.json")
        if not isinstance(d, dict) or d.get("verdict") not in ("verified", "refused") or d.get("inputs") != self.inputs(run):
            return None
        return d if (d.get("judge"), d.get("files")) == (self.version, self.facts()["key"]) else None

    def trace(self, run: Run) -> np.ndarray | None:
        """What the game did in every frame (see rows), if the kept verdict is valid and the file belongs to it."""
        said = self.verdict(run)
        try:
            raw = (self.folder / "traces" / f"{run.id}.bin").read_bytes() if said else b""
        except OSError:
            return None
        return np.frombuffer(raw, "<i8").reshape(-1, 8) if said and hashlib.sha256(raw).hexdigest() == said.get("trace") else None
