"""The learned residual: a state that finished with less time left, at the same place, ranks higher."""
import numpy as np

from kartsearch.engine.world import C, KART
from kartsearch.search import worth
from kartsearch.search.learn import perturb, residual


def _rows(n, v):
    k = np.zeros((n, len(KART)), np.int32)
    k[:, C["x"]] = np.arange(n) * 65536
    k[:, C["y"]] = 10 * 65536
    k[:, C["v"]] = v << 16
    k[:, C["lap"]] = 128
    return k


def test_a_faster_state_at_the_same_place_is_worth_more():
    seed, fast, slow = _rows(80, 200), _rows(80, 400), _rows(80, 80)
    extra = residual(seed, 80.0, [(fast, 70.0), (slow, 95.0)])
    fast_at, slow_at = int(worth.index(fast[:1])[0]), int(worth.index(slow[:1])[0])
    assert fast_at != slow_at
    assert extra[fast_at] > 0
    assert extra[fast_at] > extra[slow_at]


def test_a_perturbation_keeps_the_length_of_the_buttons():
    pads = bytes([1] * 200)
    out = perturb(pads, np.random.default_rng(1))
    assert len(out) == len(pads) and out != pads
