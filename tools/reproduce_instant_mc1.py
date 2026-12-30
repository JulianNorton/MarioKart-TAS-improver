"""Replay the two-controller MC1 instant finish from an empty SNES power-on.

This sends joypad inputs through BizHawk and reads RAM at checkpoints. It never
changes the ROM or game memory. Evidence is copied into a new data directory.
"""
from __future__ import annotations

import hashlib
import itertools
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kartsearch.core import files, store  # noqa: E402

INPUT = ROOT / "examples" / "mc1-instant-019.words"
LUA = ROOT / "tools" / "barcode_replay.lua"
SHA256 = "7226ad45d9b97e7051cc54244a5b966e9ecf0772ff2c2e146dc7b2dfa9d429ae"
FRAMES = 268_389
GO = 267_809
FINISH = 267_821
SNAPSHOTS = (267_639, 267_640, 267_641, GO, GO + 11, FINISH, FRAMES)


def word(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 2], "little")


def main() -> None:
    assert hashlib.sha256(INPUT.read_bytes()).hexdigest() == SHA256, "input recording changed"
    spans = [tuple(map(int, line.split())) for line in INPUT.read_text().splitlines()]
    assert all(len(row) == 2 and 0 <= row[0] <= 0xFFFFFFFF and row[1] > 0 for row in spans)
    assert sum(count for _, count in spans) == FRAMES
    emulator = files.emulator()
    problems = emulator.problems()
    if problems:
        raise RuntimeError("ROM or BizHawk setup failed: " + "; ".join(problems))

    print(f"Replaying {FRAMES:,} frames on {emulator.facts()['rom']} ...", flush=True)
    output = emulator.run_job(
        "instant-mc1", itertools.chain.from_iterable(itertools.repeat(press, count) for press, count in spans),
        script=LUA, snapshots=SNAPSHOTS,
    )
    events = [tuple(map(int, line.split(","))) for line in (output / "events.csv").read_text().splitlines()]
    assert any(row[0] == 189_203 and row[1] == 9 for row in events), "lap underflow did not corrupt player 1 at frame 189203"
    ram = {frame: (output / f"ram-{frame}.bin").read_bytes() for frame in SNAPSHOTS}
    assert word(ram[267_639], 0x10C0) != 0x8400, "last-lap flag was already used before L"
    assert word(ram[267_640], 0x10C0) == 0x8400, "L did not set the last lap"
    assert ram[GO][0x124] == 7 and word(ram[GO], 0x1012) == 0, "GO is not MC1 with Mario"
    assert word(ram[GO], 0x1F05) == 0x8400 and word(ram[GO], 0x10C0) == 0x8400
    assert word(ram[GO + 11], 0x10C0) == 0x8400, "race finished before frame 12"
    assert word(ram[FINISH], 0x10C0) == 0x8500, "race did not finish at frame 12"
    assert word(ram[FINISH], 0x10F2) == 0x1992, "stored total is not 0'00\"19"

    evidence = store.folder() / "barcode" / f"instant-reproduction-{SHA256[:12]}-{time.strftime('%Y%m%d-%H%M%S')}"
    evidence.mkdir(parents=True, exist_ok=False)
    for name in ["events.csv", "result.txt", "end.png"] + [f"ram-{n}.bin" for n in SNAPSHOTS] + [f"shot-{n}.png" for n in SNAPSHOTS] + [f"state-{n}.State" for n in SNAPSHOTS]:
        shutil.copy2(output / name, evidence / name)
    print("PASS: MC1, Mario, L set last lap, frame 12 finish, stored 0'00\"19")
    print("Evidence:", evidence)


if __name__ == "__main__":
    main()
