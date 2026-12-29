"""The two searches themselves: a first run from nothing, and the polisher that has to find a gain that we have hidden."""
from __future__ import annotations

import numpy as np
import pytest

from conftest_card import RACES, tracks  # noqa: F401
from kartsearch.core.runs import STANDARD, load


def test_forgotten_karts_were_nobodys_parents():
    pytest.importorskip("cupy")
    from kartsearch.search.find import PADS, Finder, prune
    rng, before, kept = np.random.default_rng(1), [], []
    for step in range(120):
        n = len(before[-1][0]) if before else 1
        size = min(18 * n, 400)
        entry = np.sort(rng.integers(0, max(n // 3, 1), size)).astype("i4"), rng.choice(PADS, size)        # only a third of the karts has children
        before.append(entry), kept.append(entry)
        if step % 25 == 24:
            prune(before)
    assert sum(len(w) for w, _ in before) < .5 * sum(len(w) for w, _ in kept)
    for i in range(0, 400 * len(PADS), 777):
        assert Finder.way_to(before, i, 4) == Finder.way_to(kept, i, 4)


@pytest.mark.card
def test_a_first_run_from_nothing(tracks):  # noqa: F811
    from kartsearch.search.find import Finder
    track = tracks("mc1", STANDARD)
    got = Finder(track).run(laps=5, karts=20_000, fear=3.)
    assert got and got[0][0] < 3400                             # 56"44
    assert track.finish(track.drive(got[0][1])) == pytest.approx(got[0][0], abs=1e-3)       # the buttons that it gives do drive this race


def damaged(track, run) -> tuple[bytes, list[float]]:
    """The race without the pedal for some frames near its end: the first such damage after which it still finishes, more than a frame later. A good race drives so close to the edge that
    most damages end it. On Mario Circuit 1 none was found in 450, so this test takes the race on Rainbow Road."""
    for long in (6, 8, 5, 10, 4):
        for f in range(int(run.crossings[-1]) - 60, int(run.crossings[-1]) - 260, -1):
            pads = bytearray(run.buttons)
            for i in range(f, f + long):
                pads[i] &= ~1
            c = track.crossings(track.drive(bytes(pads)))
            if len(c) == run.laps and c[-1] > run.exact + 1:
                return bytes(pads), c
    raise AssertionError("No damage was found after which this race still finishes")


@pytest.mark.card
def test_a_hidden_gain_is_found(tracks):  # noqa: F811
    """A good race is damaged. The polisher gets back nine tenths of what that costs."""
    from kartsearch.search.polish import Polisher
    run = load(RACES["rr"])
    track = tracks("rr", run.countdown)
    pads, before = damaged(track, run)
    end = before[-1]
    polisher = Polisher(track, 5, seed=1, prove=True)           # and everything is driven again without shortcuts
    (better, lead), = polisher.improve([pads], start=int(before[-2]) + 20, seconds=2, last=4)
    got = track.finish(track.drive(better))
    assert got is not None and got < end - .9 * (end - run.exact), (end, got, lead)
