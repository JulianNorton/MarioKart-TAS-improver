"""Our copy of the game's rules. With --card it has to drive two known races exactly as the real game did; the memory at GO comes from BizHawk, into a folder of the test (see tracks in conftest_card.py)."""
from __future__ import annotations

import re
import subprocess
import sys

import numpy as np
import pytest

from conftest_card import ENGINE, RACES, tracks  # noqa: F401
from kartsearch.core.runs import load
from kartsearch.engine.world import C, KART

WORDS = re.compile(r"__(device|global|constant|shared|host|forceinline|noinline)__|\batomic(Add|Max|Min|CAS)\b|\bblockIdx\b|\bthreadIdx\b")


def test_only_port_h_knows_the_kind_of_card():
    for file in ENGINE.glob("*.h"):
        if file.name != "port.h":
            assert not WORDS.search(file.read_text(encoding="utf-8")), file.name


def test_included_files_are_put_in_once(tmp_path):
    pytest.importorskip("cupy")
    from kartsearch.platform.nvidia.card import whole
    (tmp_path / "a.h").write_text('#pragma once\n#include "b.h"\nint a;\n')
    (tmp_path / "b.h").write_text("#pragma once\nint b;\n")
    assert whole('#include "a.h"\n#include "b.h"\nint c;', tmp_path).split() == "int b; int a; int c;".split()


def test_a_kart_is_steady_when_it_gathers_speed():
    from kartsearch.engine.track import SLOW, STAND, steady
    rows = np.zeros((50, len(KART)), "i4")
    assert steady(rows) == 50
    rows[20:, C["v"]] = SLOW << 16
    assert steady(rows) == 20
    rows[:, C["v"]] = SLOW << 16
    assert steady(rows) == STAND


def test_a_map_without_a_way_round_is_refused():
    from kartsearch.engine.known import search_refusal
    assert "Mario Circuit 2" in search_refusal("dkjr", "mc2") and "ramp" in search_refusal("dkjr", "mc2")
    assert search_refusal("dkjr", "mc1") is None and search_refusal("dkjr") is None


def test_drivers_that_the_rules_do_not_know_are_refused(monkeypatch):
    from kartsearch.core import maps
    from kartsearch.engine import known, world
    monkeypatch.setattr(known, "DRIVERS", {"toad": "the game drives this kart differently"})
    assert known.search_refusal("dkjr", "mc1") is None and known.refusal(maps.DRIVERS["dkjr"].number) is None
    for driver in known.DRIVERS:
        ram = bytearray(world.RAM)
        ram[world.DRIVER] = maps.DRIVERS[driver].number
        assert maps.DRIVERS[driver].name in known.search_refusal(driver)
        with pytest.raises(ValueError, match=maps.DRIVERS[driver].name):
            world.world(bytes(ram), b"")


def test_the_pages_can_ask_without_numpy():
    code = "import sys; from kartsearch.engine.known import search_refusal; assert search_refusal('dkjr') is None; assert not {'numpy', 'cupy'} & set(sys.modules)"
    subprocess.run([sys.executable, "-c", code], cwd=ENGINE.parents[1], check=True)


@pytest.mark.card
def test_a_changed_header_changes_the_program(tmp_path):
    """CuPy keeps compiled programs, and does not notice when only an included file has changed. Then new tables would meet old rules."""
    import cupy as cp
    from kartsearch.platform.nvidia.card import whole
    for value in (3, 4):
        (tmp_path / "value.h").write_text(f"#define VALUE {value}\n")
        out = cp.zeros(1, "i4")
        cp.RawModule(code=whole('#include "value.h"\nextern "C" __global__ void put(int* out) { out[0] = VALUE; }', tmp_path)).get_function("put")((1,), (1,), (out,))
        assert int(out[0]) == value


@pytest.mark.card
@pytest.mark.parametrize("map_, whole", [("mc1", [621, 1213, 1806, 2399, 2992]), ("rr", [977, 1941, 2906, 3868, 4831])])
def test_our_copy_drives_known_races_like_the_game(tracks, map_, whole):  # noqa: F811
    run = load(RACES[map_])
    track = tracks(map_, run.countdown)
    crossings = track.crossings(track.drive(run.buttons))
    assert [int(np.ceil(c)) for c in crossings] == whole
    assert crossings == pytest.approx(run.crossings, abs=2e-3)


@pytest.mark.card
def test_the_same_map_after_another_countdown_shares_its_programs(tracks):  # noqa: F811
    from kartsearch.core.runs import STANDARD
    run = load(RACES["mc1"])
    a, b = tracks("mc1", STANDARD), tracks("mc1", run.countdown)
    again = a.after(b.ram)
    assert again.programs is a.programs and again is not a
    assert (again.drive(run.buttons) == b.drive(run.buttons)).all()


@pytest.mark.card
def test_a_second_map_does_not_disturb_the_first(tracks):  # noqa: F811
    """CuPy gives two programs with the same text the same memory on the card."""
    from kartsearch.search.find import Finder
    run = load(RACES["mc1"])
    first = tracks("mc1", run.countdown)
    finder = Finder(first)
    before, found = first.drive(run.buttons), finder.run(laps=1, karts=2000)
    other = load(RACES["rr"])
    second = tracks("rr", other.countdown)
    Finder(second).run(laps=1, karts=2000)
    assert (first.drive(run.buttons) == before).all() and finder.run(laps=1, karts=2000) == found
    assert second.crossings(second.drive(other.buttons)) == pytest.approx(other.crossings, abs=2e-3)
