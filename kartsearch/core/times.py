"""Frames and the times that the game shows. A lap counts in whole frames, and a frame is 1.66 hundredths of a second; the game leaves the rest out."""
from __future__ import annotations

from math import ceil

SECONDS = 0.0166        # of the game's clock in a frame


def hundredths(frames: int) -> int:
    return 166 * frames // 100


def text(value: int) -> str:
    """8054 -> 1'20"54, 1628 -> 16"28"""
    minutes, rest = divmod(value, 6000)
    return f"{minutes}'{rest // 100:02}\"{rest % 100:02}" if minutes else f"{rest // 100}\"{rest % 100:02}"


def total(frames: int) -> str:
    """The time that the game shows for a race of so many frames."""
    return text(hundredths(frames))


def laps(crossings) -> list[str]:
    """The lap times that the game shows, from the frames in which the laps ended."""
    whole = [0, *(hundredths(ceil(f)) for f in crossings)]
    return [text(b - a) for a, b in zip(whole, whole[1:])]


def gap(frames: float) -> str:
    """For people: both units, seconds first."""
    return f"{frames * SECONDS:.3f} s ({frames:.2f} frames)" if abs(frames) < 1 else f"{frames * SECONDS:.2f} s ({frames:.0f} frames)"
