"""A false emulator with a tiny game of its own, so that the judge can be tested without BizHawk and without the ROM.

The tiny game: B drives forward three quarters of a pixel in a frame, a lap is 40 pixels long, left and right move the kart sideways. It keeps its clock, lap times, result and record list where the
real game keeps them. `lies` are functions that change what the judge gets to see:

    memory(way, frame, ram, words)      called in every frame, may change the bytes that the console shows
    facts(way, facts)                   may change what the emulator says about itself
    after(way, ram, cart)               may change what the race leaves behind
    way is "countdown" or "power-on"."""
from __future__ import annotations

import hashlib
import struct
import threading
from pathlib import Path

from kartsearch.core import judge, maps
from kartsearch.core.runs import COUNTDOWN, STANDARD, Run
from kartsearch.core.starts import Starts

ROM = "2ada8919688087be60a6a48cace8f877add60c45d2e5d09e2442faa55be62a49"
LINE, SPEED, LAP = 400, .75, 40
B, SIDE = 0x8000, {0x200: -1, 0x100: 1}


def bcd(n: int) -> int:
    return n // 10 << 4 | n % 10


def time_bytes(frames: int) -> bytes:
    n = 166 * frames
    return bytes([bcd(n % 100), bcd(n // 100 % 100), bcd(n // 10000 % 60), 0, bcd(n // 600000), 0])


def digest(data: bytes) -> str:
    return f"{len(data)} {hashlib.sha256(data).hexdigest().upper()}"


def race_of(laps: int = 1, map_: str = "rr", driver: str = "dkjr", more: int = 3, stand: int = 0) -> Run:
    """A run that finishes in the tiny game."""
    need = int((LAP * laps + 10) / SPEED) + 1 + more
    return Run(map_, driver, laps, STANDARD, bytes(stand) + bytes(1 | (4 if n % 7 == 0 else 0) for n in range(need)), source="a test")


class FakeEmulator:
    sha256 = staticmethod(lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest())

    def __init__(self, folder: Path):
        self.folder, self.key, self.trouble, self.calls, self.lock = Path(folder), "files 1", [], [], threading.Lock()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.rom, self.core = self.folder / "game", self.folder / "core"
        self.rom.write_bytes(b"no game")
        self.core.write_bytes(b"no core")
        self.memory = self.facts_ = self.after = None
        self.problems, self.late = [], ()                 # late: laps that end after the clock's tick
        self.ways = {tuple(maps.way(m, d)): (m, d) for m in ("rr", "mc1") for d in ("dkjr", "mario")}

    def lie(self, memory=None, facts=None, after=None) -> None:
        self.memory, self.facts_, self.after = memory, facts, after

    def facts(self) -> dict:
        return dict(ok=not self.problems, problems=self.problems, emulator="BizHawk 2.11.1", core="Snes9x", rom=ROM, key=self.key)

    def start(self, way) -> dict:
        out = self.folder / f"start-{len(self.calls)}"
        out.mkdir(exist_ok=True)
        map_, driver = self.ways[tuple(way)]
        (out / "s").write_text(f"{map_} {driver}")
        (out / "v").write_bytes(bytes(65536))
        (out / "c").write_bytes(bytes(512))
        return dict(frames=COUNTDOWN + 200, map=maps.MAPS[map_].number, driver=maps.DRIVERS[driver].number, state=out / "s", vram=out / "v", cgram=out / "c", folder=out)

    def race(self, words, go: int, finish: int, state=None, after: int = 600, picture: bool = False) -> dict:
        kind = "countdown" if state else "power-on"
        with self.lock:
            self.calls.append(kind)
            trouble = self.trouble.pop(0) if self.trouble else None
        if trouble:
            raise trouble
        map_, driver = Path(state[0]).read_text().split() if state else next(v for k, v in self.ways.items() if tuple(words[:len(k)]) == k)
        ram, vram = bytearray(judge.RAM + judge.CART), bytes(65536)
        ram[judge.MAP], ram[judge.DRIVER], ram[judge.MODE], ram[judge.PLAYERS], ram[judge.CLASS] = maps.MAPS[map_].number, maps.DRIVERS[driver].number, 4, 2, 2
        struct.pack_into("<H", ram, judge.LINE, LINE)
        empty = bytes([0x99, 0x59, 0x0A]) * 6
        ram[judge.RAM + judge.LISTS:judge.RAM + judge.LISTS + 400] = (sum(empty).to_bytes(2, "little") + empty) * 20
        ram[0xF32:0xF32 + 30] = b"\xff" * 30
        way, x, laps, crossed = 0.0, 100, 127, []

        def show(n: int, word: int) -> bytes:
            struct.pack_into("<H", ram, judge.PADS, word)
            ram[0x100:0x106] = time_bytes(n + 1)
            struct.pack_into("<H", ram, judge.TURNS, n)
            y = LINE + (30 - way) % LAP - 20
            struct.pack_into("<HHHH", ram, 0x1016, 0, x, int(y % 1 * 65536), int(y))
            struct.pack_into("<h", ram, 0x10EA, 768 if word & B else 0)
            ram[judge.LAP] = laps
            seen = bytearray(ram)
            if self.memory:
                self.memory(kind, n, seen, words)
            return bytes(seen)

        out, last = [], show(0, words[go - 1])
        first, facts = last, {}

        def domains(moment, seen):
            facts.update({f"{moment}.WRAM": digest(seen[:judge.RAM]), f"{moment}.CARTRAM": digest(seen[judge.RAM:]), f"{moment}.VRAM": digest(vram), f"{moment}.CARTROM": f"524288 {ROM.upper()}",
                          f"{moment}.{judge.BOOKS}": digest(kind.encode())})
        out.append(struct.pack("<H", len(first) // 256) + b"".join(struct.pack("<H", p) + first[p * 256:p * 256 + 256] for p in range(len(first) // 256)))
        domains("go", first)
        n = 0
        for n, word in enumerate(words[go:], 1):
            way += SPEED if word & B else 0
            x += sum(step for key, step in SIDE.items() if word & key)
            over = int((way + 30) // LAP)
            if over > laps - 127:
                laps = 127 + over
                if laps > 128:
                    crossed.append(n + ((laps - 128) in self.late))
                    ram[0xF2C + 6 * (laps - 128):0xF2C + 6 * (laps - 128) + 6] = time_bytes(crossed[-1])
                if laps == 133:
                    ram[judge.RESULT:judge.RESULT + 6] = time_bytes(crossed[-1])
            now = show(n, word)
            pages = [p for p in range(len(now) // 256) if now[p * 256:p * 256 + 256] != last[p * 256:p * 256 + 256]]
            out.append(struct.pack("<H", len(pages)) + b"".join(struct.pack("<H", p) + now[p * 256:p * 256 + 256] for p in pages))
            last = now
            if now[judge.LAP] >= finish:
                break
        domains("end", last)
        if laps == 133 and after:                       # the record list
            whole = [0, *(166 * f // 100 for f in crossed)]
            three = lambda h: bytes([bcd(h % 100), bcd(h // 100 % 60), h // 6000 | maps.DRIVERS[driver].number // 2 << 4])
            list_ = three(whole[-1]) + empty[:12] + three(min(b - a for a, b in zip(whole, whole[1:])))
            at = judge.RAM + judge.LISTS + 20 * maps.MAPS[map_].number
            ram[at:at + 20] = sum(list_).to_bytes(2, "little") + list_
        if self.after:
            self.after(kind, ram, judge.RAM)
        domains("after", bytes(ram))
        facts |= dict(version="2.11.1", system="SNES", core="Snes9x", movie="false", romhash="x", frames=str(n))
        if self.facts_:
            self.facts_(kind, facts)
        return dict(memory=b"".join(out), facts=facts, ram=bytes(ram[:judge.RAM]), cart=bytes(ram[judge.RAM:]), picture=b"a picture" if picture else None)

    def stop(self) -> None:
        pass


def court(folder: Path) -> tuple[judge.Judge, FakeEmulator]:
    """A judge with a false emulator, in a project folder of its own."""
    emulator = FakeEmulator(folder / "emulator")
    return judge.Judge(folder / "project", Starts(folder / "starts", emulator)), emulator
