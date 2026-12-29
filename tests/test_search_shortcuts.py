"""Shortcuts (search/shortcuts.py) on maps that are made up."""
import numpy as np

from kartsearch.engine.world import C, KART
from kartsearch.search import shortcuts


def made_up(gap: int, between: int = 0x20) -> dict:
    """A road like a U lying on its side: up on the right, back on the left, `gap` tiles of 8 pixels between the two arms. The line crosses the right arm."""
    g = np.full((128, 128), between, "u1")
    left, right = 60 - gap, 60
    g[20:100, left - 6:left] = g[20:100, right:right + 6] = 0x40
    g[14:20, left - 6:right + 6] = g[100:106, left - 6:right + 6] = 0x40
    zone = np.zeros((64, 64), "u1")
    zone[:, 28:40] = 0x80
    return dict(ground=g, zone=zone, line=640, limit=944)


def test_a_narrow_gap_between_two_arms_of_the_road_is_found():
    world = made_up(8)
    found = shortcuts.places(world)
    best = [p for p in found if p["possible"]][0]
    assert best["saves"] > 300 and 60 <= best["pixels"] <= 90 and best["nothing"] <= shortcuts.hop(world) and abs(best["at"][0] - best["to"][0]) > 50


def test_a_wide_gap_is_shown_but_called_too_far():
    found = shortcuts.places(made_up(20))
    assert found and not found[0]["possible"] and found[0]["nothing"] > 80


def test_no_way_goes_through_a_wall():
    assert not shortcuts.places(made_up(8, 0x80))


def test_slow_ground_carries_a_kart_so_it_is_never_too_far():
    found = shortcuts.places(made_up(20, 0x54))
    assert found and found[0]["possible"] and found[0]["nothing"] == 0


def test_somebody_used_a_place_only_if_he_went_straight():
    rows = np.zeros((200, len(KART)), "i4")
    place = dict(at=[100, 100], to=[180, 100])
    rows[:, C["x"]], rows[:, C["y"]] = (np.arange(200) * 4) << 16, 100 << 16
    assert shortcuts.used(rows, place)
    rows[:, C["y"]] = np.where(np.arange(200) * 4 > 130, 400, 100) << 16
    assert not shortcuts.used(rows, place)


class FakeFinder:
    """Drives straight over the place when the field is the new one, or always, and says when the lap ends."""

    def __init__(self, over, round_, always=False):
        self.over, self.round, self.always, self.track, self.world, self.far = over, round_, always, self, dict(made_up(8, 0x54)), "usual"

    def look(self, reach):
        self.far = "usual"

    def run(self, far=None, **how):
        there = self.always or not isinstance(far, str)
        end = self.over if there else self.round
        return [(end, bytes([1 if there else 2]) * 9)] if end else []

    def drive(self, pads, start=None):
        return row(100 + np.arange(40) * 4 if pads[0] == 1 else np.full(40, 100), 100)


def row(x, y, lap=129):
    k = np.zeros((len(x), len(KART)), "i4")
    k[:, C["x"]], k[:, C["y"]], k[:, C["lap"]] = np.asarray(x) << 16, y << 16, lap
    return k


def test_a_place_is_judged_by_who_really_drove_there(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(shortcuts, "way_through", lambda world, far, place: np.zeros(1))
    place = dict(at=[100, 100], to=[180, 100], possible=True)
    rows, run = row(np.full(400, 100), 100), SimpleNamespace(laps=5, buttons=bytes(400))
    said = lambda *a, **k: shortcuts.attempt(FakeFinder(*a, **k), run, rows, place, seconds=0)
    worked = said(1000., 1012.)
    assert worked["said"] == "worked" and worked["won"] == 12 and worked["pads"] and worked["searches"] == 3
    assert said(1012., 1000.)["said"] == "slower" and said(None, 1000.)["said"] == "not found"
    assert said(1000., 1012., always=True)["said"] == "worked"                  # nobody goes round any more, so there is nothing that it could be slower than
