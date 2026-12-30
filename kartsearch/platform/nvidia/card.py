"""The graphics card (Nvidia, through CuPy). Search programs use only what is here, so another kind of card needs only another file like this one, and its own engine/port.h."""
from __future__ import annotations

import re
import time
import warnings
from contextlib import contextmanager
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore", module="cupy")
import cupy as cp  # noqa: E402

ENGINE = Path(__file__).resolve().parents[2] / "engine"
GROUP = 256
LEAST = .02                             # the smallest share that still gets anywhere


def whole(source: str, folder: Path = ENGINE, seen: set | None = None) -> str:
    """A program with the files that it includes, each once. CuPy keeps compiled programs and does not notice when only an included file has changed."""
    seen = set() if seen is None else seen

    def put(match) -> str:
        name = match[1]
        if name in seen:
            return ""
        seen.add(name)
        return whole((folder / name).read_text(encoding="utf-8").replace("#pragma once\n", ""), folder, seen)
    return re.sub(r'^#include "([\w.]+)".*$', put, source, flags=re.M)


class Card:
    """A compiled program with a map on the card.

    share: the part of the time that the card may work for us, 0 to 1, or a function that gives it. After each work it rests for the remainder, so that games and other programs get
    their part. The function is asked again and again while it rests; what it raises ends the work.
    worked: seconds that it has worked. longest: the longest call of each kernel. xp: the arrays of the card, used like numpy."""

    xp = cp
    made = {}                           # how many programs were made from a source
    done, took = 0.0, 0.0               # when the last work ended, and how long it took: there is one card, so all programs rest together

    def __init__(self, source: str, world: np.ndarray, share=1.0, registers: int | None = 128):
        options = ("-std=c++17", *((f"--maxrregcount={registers}",) if registers else ()))
        text = whole(source)
        n = Card.made[text] = Card.made.get(text, 0) + 1
        self.program = cp.RawModule(code=text + (f"\n// {n}" if n > 1 else ""), options=options)        # CuPy gives programs with the same text the same globals: a second map would take the place of the first
        self.share, self.worked, self.longest = share, 0.0, {}
        self.world, self.tables = world.copy(), {}
        self.put("W", self.world.tobytes())

    def put(self, name: str, data) -> None:
        """Fills a global of the program."""
        raw = np.frombuffer(data, "u1") if isinstance(data, (bytes, bytearray)) else np.ascontiguousarray(data).view("u1").reshape(-1)
        cp.ndarray(raw.shape, "u1", self.program.get_global(name)).set(raw)

    def table(self, field: str, data: np.ndarray, **more) -> None:
        """Puts a table on the card to which a pointer of the map (struct World) leads, and sets other fields of the map with it."""
        self.tables[field] = cp.asarray(data)
        self.world[field] = self.tables[field].data.ptr
        for name, value in more.items():
            self.world[name] = value
        self.put("W", self.world.tobytes())

    def part(self) -> float:
        return min(1.0, max(LEAST, float(self.share() if callable(self.share) else self.share)))

    @contextmanager
    def work(self, name: str = "arrays"):
        """Whatever the card does inside counts as work, also sorting and the like. Before it begins, the rest that the work before has left is waited for."""
        while True:
            left = Card.done + Card.took * (1 / self.part() - 1) - time.perf_counter()
            if left <= 0:
                break
            time.sleep(min(left, .2))
        began = time.perf_counter()
        try:
            yield
        finally:
            cp.cuda.Device().synchronize()
            Card.done = time.perf_counter()
            Card.took = Card.done - began
            self.worked += Card.took
            self.longest[name] = max(self.longest.get(name, 0), Card.took)

    def call(self, name: str, count: int, *arguments, group: int = GROUP) -> float:
        """Runs a kernel for `count` threads and waits. Gives the seconds that it took. group: threads that the card starts together."""
        kernel = self.program.get_function(name)
        with self.work(name):
            began = time.perf_counter()
            kernel(((int(count) + group - 1) // group,), (group,), arguments)
            cp.cuda.Device().synchronize()
            took = time.perf_counter() - began
        return took

    def enqueue(self, name: str, count: int, *arguments, group: int = GROUP) -> None:
        """Launch a kernel inside an existing work block, ordered with the surrounding array operations."""
        kernel = self.program.get_function(name)
        kernel(((int(count) + group - 1) // group,), (group,), arguments)


def free() -> int:
    """Bytes that are free for us: what nobody uses, and what we hold but do not need now."""
    pool = cp.get_default_memory_pool()
    return int(cp.cuda.Device().mem_info[0]) + pool.free_bytes()


def give_back() -> None:
    """Gives the memory that we do not need now back to the other programs."""
    cp.get_default_memory_pool().free_all_blocks()


def full(error: BaseException) -> bool:
    """Was the memory of the card too small?"""
    return isinstance(error, cp.cuda.memory.OutOfMemoryError)


def lost(error: BaseException) -> bool:
    """Has the card or its driver failed, so that nothing works any more in this program? A new program is fine."""
    errors = cp.cuda.driver.CUDADriverError, cp.cuda.runtime.CUDARuntimeError
    return isinstance(error, errors) and not full(error)


def facts() -> dict:
    """The card of this computer. Raises when there is none that we can use."""
    device = cp.cuda.Device()
    free_, whole = device.mem_info
    return dict(name=cp.cuda.runtime.getDeviceProperties(device.id)["name"].decode(), memory=int(whole), free=int(free_), cuda=cp.cuda.runtime.runtimeGetVersion(), cupy=cp.__version__)
