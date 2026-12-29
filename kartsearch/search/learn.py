"""A small correction to the hand-written worth table, fit from finishes of this race.

The table already says how many frames a speed, a boost and a charge should save. What it cannot see is this track. The fit drives the seed with a few buttons changed, keeps the ones that finish, and at each place compares time left with the seed at that same place. A state that had less time left than the seed gets a positive residual. The polisher adds that residual to the table it already reads. The clock at the finish is still the only thing that counts.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from kartsearch.core.runs import Run, load
from kartsearch.engine.world import C
from kartsearch.search import worth

NEAR = 8 * 65536               # subpixels: a sample only counts when the seed really was at that place
CAP = 3.0                      # frames: the residual must not drown the clock
LEAST = 4                      # samples in one bucket before it is trusted


def record_run() -> Run | None:
    """The 49\"66 Donkey Kong Jr. five-lap Mario Circuit 1 run, if the sample file is here."""
    path = Path(__file__).resolve().parents[2] / "samples" / "mario-circuit-1-49.66.json"
    if not path.is_file():
        return None
    return load(path)


def perturb(buttons: bytes, rng) -> bytes:
    """The same drive with one short change: release B, hop, shift a few frames, or change the steer."""
    p = np.frombuffer(bytearray(buttons), dtype=np.uint8).copy()
    if len(p) < 80:
        return bytes(p)
    at = int(rng.integers(2, len(p) - 40))
    end = min(len(p), at + int(rng.integers(6, 30)))
    kind = int(rng.integers(4))
    if kind == 0:
        p[at:end] &= np.uint8(0xFE)
    elif kind == 1:
        p[at:end] |= np.uint8(16 if rng.random() < 0.5 else 64)
    elif kind == 2:
        p[at:end] = np.roll(p[at:end], int(rng.integers(1, 3)))
    else:
        p[at:end] = (p[at:end] & np.uint8(0xF3)) | np.uint8(int(rng.choice([0, 4, 8])))
    return p.tobytes()


def residual(seed_rows: np.ndarray, seed_end: float, finishes: list[tuple[np.ndarray, float]]) -> np.ndarray:
    """Frames to add to each worth-table bucket. Positive: that state had less time left than the seed, at the same place."""
    acc = np.zeros(int(np.prod(worth.SIZE)), np.float64)
    count = np.zeros(len(acc), np.int32)
    sx = seed_rows[:, C["x"]].astype(np.int64)
    sy = seed_rows[:, C["y"]].astype(np.int64)
    near2 = NEAR * NEAR
    for rows, end in finishes:
        n = min(len(rows), max(int(end), 0))
        for frame in range(0, n, 8):
            guess = int(frame * len(seed_rows) / max(end, 1.0))
            lo, hi = max(0, guess - 50), min(len(seed_rows), guess + 50)
            if lo >= hi:
                continue
            dx = sx[lo:hi] - int(rows[frame, C["x"]])
            dy = sy[lo:hi] - int(rows[frame, C["y"]])
            dist = dx * dx + dy * dy
            j = int(dist.argmin())
            if dist[j] > near2:
                continue
            delta = (seed_end - (lo + j)) - (end - frame)
            bucket = int(worth.index(rows[frame:frame + 1])[0])
            acc[bucket] += delta
            count[bucket] += 1
    out = np.zeros(len(acc), np.float32)
    trusted = count >= LEAST
    out[trusted] = np.clip(acc[trusted] / count[trusted], -CAP, CAP).astype(np.float32)
    return out
