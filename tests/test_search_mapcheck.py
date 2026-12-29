"""The check of a map (search/mapcheck.py), without the game: does it see a difference, and only where our copy means something?"""
import numpy as np

from kartsearch.engine.world import C, KART
from kartsearch.search import mapcheck


def rows(n=50):
    k = np.zeros((n, len(KART)), "i4")
    k[:, C["x"]], k[:, C["y"]] = 0x1234567 + np.arange(n) * 70000, 0x2345678 - np.arange(n) * 50000
    k[:, C["lap"]], k[:, C["v"]], k[:, C["way"]], k[:, C["state"]] = 128, (np.arange(n) * 9) << 16 | 77, 0xC000 + np.arange(n), 2
    return k


def trace(k):
    """What the emulator would write: frame 1 on."""
    x, y = k[:, C["x"]].astype("i8"), k[:, C["y"]].astype("i8")
    return [(n, int(x[n] >> 16) & 0xFFFF, int(x[n]) & 0xFFFF, int(y[n] >> 16) & 0xFFFF, int(y[n]) & 0xFFFF, int(k[n, C["lap"]]), 0, int(k[n, C["v"]] >> 16), int(k[n, C["way"]]), int(k[n, C["state"]])) for n in range(1, len(k))]


def test_equal_drives_are_equal():
    assert mapcheck.compare(rows(), trace(rows())) == (49, None)


def test_the_first_different_value_is_named():
    for value, field, change in (("x", "x", 1), ("speed", "v", 1 << 16), ("direction", "way", 1), ("state", "state", 16), ("lap", "lap", 1)):
        k = rows()
        k[30:, C[field]] += change
        frames, first = mapcheck.compare(k, trace(rows()))
        assert frames == 49 and first["frame"] == 30 and first["value"] == value and first["game"] != first["copy"]


def test_nothing_is_compared_after_the_drive_is_over_in_our_copy():
    k = rows()
    k[20:, C["dead"]], k[20:, C["x"]] = 1, 0
    assert mapcheck.compare(k, trace(rows())) == (19, None)


def test_buttons_at_random_are_many_and_repeatable():
    a, b = (mapcheck.wild(np.random.default_rng(3)) for _ in range(2))
    assert a == b and len(a) == mapcheck.WILD and len(set(a)) > 5 and not any(p & 0b11000000 for p in a)


def test_ground_is_counted_only_where_the_kart_stands_on_it():
    g = np.full((128, 128), 0x40, "u1")
    g[:, 64:] = 0x54
    k = np.zeros((4, len(KART)), "i4")
    k[:, C["x"]], k[:, C["y"]] = np.array([100, 600, 600, 600]) << 16, 100 << 16
    k[2, C["air"]], k[3, C["dead"]] = 1, 1
    assert mapcheck.grounds(dict(ground=g), k) == {0x40: 1, 0x54: 1}


def test_drives_honors_small_requested_counts():
    class FakeFinder:
        def __init__(self):
            self.calls = 0

        def run(self, **kwargs):
            self.calls += 1
            return [(100.0, bytes([1]) * 40)]

    for count in (1, 2):
        finder = FakeFinder()
        got = mapcheck.drives(None, count, seed=1, finder=finder)
        assert len(got) == count and finder.calls == count

    finder = FakeFinder()
    got = mapcheck.drives(None, 5, seed=1, finder=finder)
    assert len(got) == 5 and finder.calls == 3
