"""The start timing (search/launch.py), with an emulator and a card that are made up."""
import json
from types import SimpleNamespace

import numpy as np
import pytest

from kartsearch.core import maps, store
from kartsearch.core.runs import COUNTDOWN, STANDARD
from kartsearch.engine.track import STAND
from kartsearch.engine.world import C, KART_AT, kart
from kartsearch.search import launch

RAM = bytes(131072)


class Emulator:
    """The kart's speed at GO is the better the nearer to frame 50 the gas begins; a hop in the last frames gives ten more."""

    def __init__(self):
        self.asked = []

    def at_go(self, _, state, patterns):
        self.asked.append(patterns)
        out = []
        for words in patterns:
            assert len(words) == COUNTDOWN
            gas = next((i for i, w in enumerate(words) if w & 0x8000), COUNTDOWN)
            speed = 200 - abs(gas // 10 * 10 - 50) + 10 * bool(words[-1] & 0x10 and not words[100] & 0x10)
            page = bytearray(256)
            page[0xEA:0xEC] = speed.to_bytes(2, "little")
            out.append((bytes(page), bytes(32)))
        return out


class Bench:
    def __init__(self):
        self.asked = []

    def compare(self, karts, openings, run, frames, seconds, beginnings=1):
        self.asked.append((len(karts), frames))
        assert len(karts) == len(openings) and all(len(o) == STAND for o in openings)
        v = (np.asarray(karts)[:, C["v"]] >> 16) + 5.0 * np.array([o[0] != 1 for o in openings])          # what is held goes on
        return np.array([v / 10 + n for n in range(beginnings)])                 # each beginning is another one, but all starts share it


@pytest.fixture
def starts(tmp_path):
    return SimpleNamespace(emulator=Emulator(), get=lambda m, d: SimpleNamespace(folder=tmp_path, state="state"), memory=lambda m, d, c: RAM)


def test_a_pattern_holds_what_it_says():
    p = launch.press(34, launch.LEFT, 140, 162)
    assert len(p) == COUNTDOWN and p[33] == 0 and p[34] == 1 and p[139] == 1 and p[140] == 5 and p[161] == 5 and p[162] == 21
    assert launch.press(34) == STANDARD and STANDARD in launch.gases() and len(launch.gases()) == COUNTDOWN + 1


def test_the_kart_at_go_comes_from_its_page():
    page = bytearray(256)
    page[0xEA:0xEC] = (300).to_bytes(2, "little")
    row = launch.karts(RAM, [launch.press(34, launch.LEFT, 140)], [bytes(page)])[0]
    memory = bytearray(RAM)
    memory[KART_AT:KART_AT + 256], memory[0x20:0x22] = page, maps.buttons(5).to_bytes(2, "little")
    assert row[C["v"]] >> 16 == 300 and (row == kart(bytes(memory))).all()


def test_the_best_start_is_found_and_kept(starts):
    bench = Bench()
    got = launch.find(starts, bench, "mc1", "dkjr", "a run", play_all=starts.emulator.at_go)
    assert got[0]["behind_400"] == 0 and got[0]["equal"] and any(d["usual"] for d in got) and len(got) <= launch.KEPT + 1
    best = launch.known(starts, "mc1", "dkjr")[0]["countdown"]
    assert 50 <= best.index(1) < 60 and best[-1] & launch.HOP and len(best) == COUNTDOWN         # both rounds were needed for it
    assert got[0]["opening"] == best[-1:] * STAND                           # with what is held over GO
    assert [f for _, f in bench.asked] == [208, 208, 208, 400] and bench.asked[3][0] <= launch.FINAL + launch.COPIES
    asked = [tuple(p) for part in starts.emulator.asked for p in part]
    assert len(asked) == len(set(asked))                                    # nothing twice


def test_nothing_known_is_not_the_same_as_nothing_found(starts, tmp_path):
    assert launch.known(starts, "mc1", "dkjr") is None
    store.write(tmp_path / "launches.json", dict(format=launch.FORMAT, launches=[]))
    assert launch.known(starts, "mc1", "dkjr") == []
    store.write(tmp_path / "launches.json", dict(format=99, launches=[]))
    assert launch.known(starts, "mc1", "dkjr") is None
    (tmp_path / "launches.json").write_text(json.dumps(dict(format=launch.FORMAT, launches=[dict(countdown="nonsense")])))
    assert launch.known(starts, "mc1", "dkjr") is None


def test_the_third_round_lies_around_the_best_ones():
    p = launch.press(34, launch.LEFT, 140, 150)
    round_ = launch.near([p])
    assert p in round_ and launch.press(33, launch.LEFT, 136, 155) in round_ and 50 < len(round_) < 250
    assert all(len(q) == COUNTDOWN and not any(b & launch.RIGHT for b in q) for q in round_)
    assert launch.press(34) in launch.near([launch.press(34)]) and len(launch.turns([launch.press(34)] * 4)) < 200


def test_only_a_start_that_is_behind_every_time_by_more_than_chance_is_called_worse():
    leads = np.array([[5., 4., 4.9, 5., -1e9, 5., 4.8], [6., 4.5, 6.1, 5.9, 3., 6., 5.9], [5., 4., 4.8, 4.9, 3., 4.9, 5.]])         # the last two are the same start
    behind, least, most, noise = launch.judge_starts(leads, 2)
    assert np.allclose(behind[:4], [0, 1, .1, .1]) and len(behind) == 5 and noise == pytest.approx(.2)
    assert (least <= noise).tolist() == [True, False, True, True, False]
    assert most[1] == 1.5 and behind[4] == least[4] == 1e9
    assert launch.judge_starts(leads[:, :4])[3] == 0
