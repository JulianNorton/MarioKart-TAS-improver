"""The judge against lies. Every rule has at least one lie that only this rule catches: test_only_this_rule switches the rule off and sees the lie pass.

A false emulator (fakes.py) tells the lies, so nothing here needs BizHawk or the ROM. test_judge_emulator.py does the same with the real ones."""
from __future__ import annotations

import base64
import json
import math
import random
import re
import struct
import zlib
from dataclasses import replace

import numpy as np
import pytest

from fakes import ROM, court, digest, race_of, time_bytes
from kartsearch.core import judge as judge_module
from kartsearch.core import maps, runs, store, times
from kartsearch.core.judge import LAP, LISTS, MAP, RAM, RESULT, SPLITS


# ---- honest races
@pytest.mark.parametrize("laps", [1, 2, 5])
def test_honest_race_is_verified(tmp_path, laps):
    judge, emulator = court(tmp_path)
    run = race_of(laps)
    said = judge.check(run, tmp_path / "picture.png")
    frames = -(-(40 * laps + 10) * 4 // 3)
    assert (said["verdict"], said["frames"], said["hundredths"]) == ("verified", frames, 166 * frames // 100), said["reason"]
    assert sorted(emulator.calls) == ["countdown", "power-on"]
    assert len(said["crossings"]) == len(said["laps"]) == laps and abs(said["exact"] - (40 * laps + 10) / .75) < 1e-3
    assert (tmp_path / "picture.png").read_bytes() == b"a picture"
    assert judge.verdict(run) == json.loads(json.dumps(said))
    way = judge.trace(run)
    assert way.shape == (frames + 1, 8) and (way[:, 0] == np.arange(frames + 1)).all() and way[-1, 3] == 128 + laps


def test_race_longer_than_a_minute(tmp_path):
    judge, _ = court(tmp_path)
    said = judge.check(race_of(5, stand=8000))
    assert (said["verdict"], said["frames"], said["time"]) == ("verified", 8280, "2'17\"44"), said["reason"]
    assert said["laps"] == times.laps(said["crossings"]) and said["laps"][0] == "2'13\"91"


@pytest.mark.parametrize("stand, late, verdict, frames", [(35863, {5}, "verified", 36144), (35864, (), "trouble", None)])
def test_races_up_to_the_end_of_the_clock(tmp_path, stand, late, verdict, frames):
    judge, emulator = court(tmp_path)
    emulator.late = late
    said = judge.check(race_of(5, stand=stand))
    assert (said["verdict"], said["frames"], said["time"]) == (verdict, frames, times.total(frames) if frames else None), said["reason"]


def test_buttons_after_the_finish_do_not_matter(tmp_path):
    judge, _ = court(tmp_path)
    assert judge.check(race_of(1, more=40))["frames"] == judge.check(race_of(1, more=0))["frames"]


# ---- lies. Each: the rule that catches it, what the judge must say, laps, and what the false emulator does
LIES = {}


def lie(rule: str, verdict: str, laps: int = 2, alone: bool = True):
    def keep(make):
        LIES[make.__name__] = rule, verdict, laps, alone, make
        return make
    return keep


@lie("program", "trouble")
def another_core(e):
    e.lie(facts=lambda way, f: f.update(core="BSNESv115+"))


@lie("program", "trouble")
def another_version(e):
    e.lie(facts=lambda way, f: f.update(version="2.10"))


@lie("program", "trouble")
def changed_game_in_the_console(e):
    e.lie(facts=lambda way, f: f.update({k: "524288 " + "AB" * 32 for k in f if k.endswith("CARTROM")}))


@lie("program", "trouble")
def game_changed_during_the_race(e):
    e.lie(facts=lambda way, f: f.update({"end.CARTROM": "524288 " + "AB" * 32}))


@lie("program", "trouble")
def a_movie_plays(e):
    e.lie(facts=lambda way, f: f.update(movie="true"))


@lie("start", "trouble")
def wrong_map(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(MAP, 7))


@lie("start", "trouble")
def wrong_driver(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(judge_module.DRIVER, 0))


@lie("start", "trouble")
def grand_prix(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(judge_module.MODE, 0))


@lie("start", "trouble")
def smaller_class(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(judge_module.CLASS, 0))


@lie("start", "trouble")
def save_data_from_elsewhere(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(RAM + LISTS + 3, 0x40))


@lie("start", "trouble", alone=False)            # "same" would see it too
def another_beginning_from_power_on(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(0x1F26, way == "power-on"))


@lie("pressed", "trouble")
def somebody_else_presses_a_button(e):
    def f(way, n, ram, words):
        if n == 30:
            ram[judge_module.PADS + 1] ^= 1
    e.lie(f)


@lie("same", "refused")
def the_two_ways_differ(e):
    def f(way, n, ram, words):
        if way == "power-on" and n >= 30:
            ram[0x1017] ^= 1
    e.lie(f)


@lie("same", "refused")
def picture_memory_differs_in_the_finish(e):
    e.lie(facts=lambda way, f: f.update({"end.VRAM": digest(way.encode() * 8192)[:0] + f"65536 {way}"}))


@lie("finished", "refused")
def race_ends_too_early(e):
    e.cut = 80


@lie("clocked", "refused")
def clock_stands_still_for_a_frame(e):
    def f(way, n, ram, words):
        if n >= 30:
            ram[0x100:0x106] = time_bytes(n)
    e.lie(f)


@lie("splits", "refused")
def lap_time_is_a_frame_too_short(e):
    def f(way, n, ram, words):
        if ram[SPLITS + 6] != 0xFF:
            ram[SPLITS + 6:SPLITS + 12] = time_bytes(66)
    e.lie(f)


@lie("splits", "refused")
def lap_time_is_two_frames_too_long(e):
    def f(way, n, ram, words):
        if ram[SPLITS + 6] != 0xFF:
            ram[SPLITS + 6:SPLITS + 12] = time_bytes(69)
    e.lie(f)


@lie("splits", "refused")
def late_lap_time_is_changed_again(e):
    e.late = {1}

    def f(way, n, ram, words):
        if ram[LAP] == 129 and n > 72:
            ram[SPLITS + 6:SPLITS + 12] = time_bytes(67)
    e.lie(f)


@lie("splits", "refused")
def lap_counter_jumps(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(LAP, ram[LAP] + (n >= 80)))


@lie("result", "refused", 5)
def total_time_is_a_frame_too_short(e):
    def f(way, n, ram, words):
        if ram[LAP] == 133:
            ram[RESULT:RESULT + 6] = time_bytes(n - 1)
    e.lie(f)


@lie("result", "refused", 5, alone=False)        # a lap without a time is caught by "splits" too
def no_total_time(e):
    def f(way, n, ram, words):
        if ram[LAP] == 133:
            ram[RESULT:RESULT + 4] = bytes(4)
    e.lie(f)


@lie("memory", "refused")
def damage_that_is_repaired_before_the_finish(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(0x1FF80, 1 if 40 <= n < 45 else 0))


@lie("memory", "refused")
def the_map_changes_for_a_moment(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(0x12345, 1 if n == 40 else 0))


@lie("memory", "refused")
def another_driver_for_a_moment(e):
    e.lie(lambda way, n, ram, words: n == 40 and ram.__setitem__(judge_module.DRIVER, 12))


@lie("memory", "refused")
def the_cartridge_is_written_during_the_race(e):
    e.lie(lambda way, n, ram, words: ram.__setitem__(RAM + 5, 1 if n == 40 else 0))


@lie("record", "refused", 5)
def no_record(e):
    def f(way, ram, cart):
        at = cart + LISTS + 20 * maps.MAPS["rr"].number
        ram[at:at + 20] = ram[cart + LISTS:cart + LISTS + 20]
    e.lie(after=f)


@lie("record", "refused", 5)
def record_on_another_map(e):
    def f(way, ram, cart):
        at = cart + LISTS + 20 * maps.MAPS["rr"].number
        ram[at + 20:at + 40], ram[at:at + 20] = ram[at:at + 20], ram[at + 20:at + 40]
    e.lie(after=f)


@lie("record", "refused", 5)
def record_of_another_driver(e):
    def f(way, ram, cart):
        at = cart + LISTS + 20 * maps.MAPS["rr"].number
        ram[at + 4] = 0
    e.lie(after=f)


@lie("record", "refused", 5)
def another_map_after_the_race(e):
    e.lie(after=lambda way, ram, cart: ram.__setitem__(MAP, 7))


def told(tmp_path, name):
    rule, verdict, laps, alone, make = LIES[name]
    judge, emulator = court(tmp_path)
    make(emulator)
    run = race_of(laps)
    if cut := getattr(emulator, "cut", None):
        run = replace(run, buttons=run.buttons[:cut])
    return judge, run


@pytest.mark.parametrize("name", LIES)
def test_lie(tmp_path, name):
    judge, run = told(tmp_path, name)
    said = judge.check(run)
    assert said["verdict"] == LIES[name][1], said["reason"]
    assert said["time"] is None and said["frames"] is None
    if LIES[name][0] == "memory":
        assert said["kind"] == ("unknown memory" if name == "damage_that_is_repaired_before_the_finish" else "critical memory")
    elif LIES[name][3]:
        assert said["kind"] == (LIES[name][0] if said["verdict"] == "refused" else None)
    kept = judge.verdict(run)
    assert kept is None if said["verdict"] == "trouble" else kept["verdict"] == "refused"


@pytest.mark.parametrize("name", [n for n, l in LIES.items() if l[3]])
def test_only_this_rule(tmp_path, name, monkeypatch):
    """Without its rule the lie is verified: so the rule is needed, and test_lie means something."""
    monkeypatch.delitem(judge_module.RULES, LIES[name][0])
    judge, run = told(tmp_path, name)
    said = judge.check(run)
    assert said["verdict"] == "verified", said["reason"]


def test_every_rule_has_a_lie():
    assert {l[0] for l in LIES.values() if l[3]} == set(judge_module.RULES)


def test_frame_and_address_are_named(tmp_path):
    judge, run = told(tmp_path, "damage_that_is_repaired_before_the_finish")
    said = judge.check(run)
    assert said["frame"] == 40 and "$7FFF80" in said["reason"]
    judge, run = told(tmp_path / "2", "the_two_ways_differ")
    assert judge.check(run)["frame"] == 30


@pytest.mark.parametrize("late", [{1}, {4}, {5}, {1, 3, 5}], ids=str)
def test_a_lap_that_ends_after_the_tick_counts_one_frame_more(tmp_path, late):
    """The game's clock ticks before it moves a kart that is being carried. Such laps are honest, and frames, time, laps and the exact frames all follow the game."""
    judge, _ = court(tmp_path / "1")
    plain = judge.check(race_of(5))
    judge, emulator = court(tmp_path / "2")
    emulator.late = late
    said = judge.check(race_of(5))
    assert (plain["verdict"], said["verdict"]) == ("verified", "verified"), said["reason"]
    assert said["driven"] == plain["driven"] == plain["frames"] and said["frames"] == plain["frames"] + (5 in late)
    assert [math.ceil(a) - math.ceil(b) for a, b in zip(said["crossings"], plain["crossings"])] == [int(n in late) for n in range(1, 6)]
    for d in (plain, said):
        assert math.ceil(d["exact"]) == d["frames"] and d["time"] == times.total(d["frames"]) and d["laps"] == times.laps(d["crossings"]) and d["hundredths"] == 166 * d["frames"] // 100
    assert any("carried over the line" in n for n in said["notes"]) and not any("carried" in n for n in plain["notes"])


def test_a_total_that_does_not_follow_the_late_last_lap_is_refused(tmp_path):
    judge, emulator = court(tmp_path)
    emulator.late = {5}

    def f(way, n, ram, words):
        if ram[LAP] == 133:
            ram[RESULT:RESULT + 6] = time_bytes(n)
    emulator.lie(f)
    assert judge.check(race_of(5))["kind"] == "result"


def test_a_late_frame_is_mentioned(tmp_path):
    """Only the sentence says so, the verdict is the same. Never seen in the real game."""
    judge, emulator = court(tmp_path)
    emulator.lie(lambda way, n, ram, words: (ram.__setitem__(0x1FFFF, int(n >= 40)), n == 40 and ram.__setitem__(judge_module.TURNS, 39)))
    said = judge.check(race_of())
    assert (said["verdict"], said["kind"], said["frame"]) == ("refused", "unknown memory", 40) and "stood still" in said["reason"]
    judge, run = told(tmp_path / "2", "damage_that_is_repaired_before_the_finish")
    assert "stood still" not in judge.check(run)["reason"]


def test_unknown_memory_on_an_unmeasured_map_is_trouble(tmp_path, monkeypatch):
    mask, critical, _ = judge_module._honest()
    monkeypatch.setattr(judge_module, "_honest", lambda: (mask, critical, ["mc1"]))
    judge, run = told(tmp_path, "damage_that_is_repaired_before_the_finish")
    assert judge.check(run)["verdict"] == "trouble" and judge.verdict(run) is None


# ---- trouble
def test_trouble_is_tried_once_more(tmp_path):
    judge, emulator = court(tmp_path)
    emulator.trouble = [RuntimeError("closed before it was done")]
    assert judge.check(race_of())["verdict"] == "verified" and len(emulator.calls) == 4


def test_trouble_is_no_refusal(tmp_path):
    judge, emulator = court(tmp_path)
    emulator.trouble = [RuntimeError("closed before it was done")] * 4
    run = race_of()
    said = judge.check(run)
    assert (said["verdict"], said["reason"]) == ("trouble", "closed before it was done")
    assert judge.verdict(run) is None and not list(tmp_path.rglob("verdicts/*"))


def test_trouble_leaves_the_old_verdict_alone(tmp_path):
    judge, emulator = court(tmp_path)
    run = race_of()
    judge.check(run)
    emulator.trouble = [RuntimeError("closed")] * 4
    assert judge.check(run)["verdict"] == "trouble" and judge.verdict(run)["verdict"] == "verified"


def test_a_difference_that_does_not_come_back_is_trouble(tmp_path):
    judge, emulator = court(tmp_path)

    def f(way, n, ram, words):
        if way == "power-on" and n >= 20 + len(emulator.calls):         # elsewhere the second time
            ram[0x1017] ^= 1
    emulator.lie(f)
    assert judge.check(race_of())["verdict"] == "trouble"


def test_a_difference_that_goes_away_is_forgotten(tmp_path):
    judge, emulator = court(tmp_path)

    def f(way, n, ram, words):
        if way == "power-on" and len(emulator.calls) <= 2:
            ram[0x1017] ^= n >= 30
    emulator.lie(f)
    assert judge.check(race_of())["verdict"] == "verified"


def test_changed_files_are_trouble(tmp_path):
    judge, emulator = court(tmp_path)
    emulator.problems = ["This is not an unchanged BizHawk 2.11.1: dll/snes9x.wbx.zst"]
    said = judge.check(race_of())
    assert said["verdict"] == "trouble" and "snes9x" in said["reason"] and not emulator.calls


def test_a_broken_record_is_trouble(tmp_path, monkeypatch):
    judge, emulator = court(tmp_path)
    whole = emulator.race
    monkeypatch.setattr(emulator, "race", lambda *a, **k: (r := whole(*a, **k)) | dict(memory=r["memory"][:-100]))
    assert judge.check(race_of())["verdict"] == "trouble"


# ---- verdicts belong to one run, one set of files, one judge
def test_verdict_belongs_to_the_run(tmp_path):
    judge, _ = court(tmp_path)
    run = race_of()
    judge.check(run)
    other = replace(run, buttons=run.buttons[:50] + bytes([run.buttons[50] ^ 4]) + run.buttons[51:])
    assert judge.verdict(run) and judge.verdict(other) is None and judge.trace(other) is None
    file = tmp_path / "project/verdicts" / f"{run.id}.json"
    (file.parent / f"{other.id}.json").write_bytes(file.read_bytes())               # the file under another name
    assert judge.verdict(other) is None
    for more in (dict(laps=2), dict(map="mc1"), dict(driver="mario"), dict(wait=1), dict(countdown=bytes(163))):
        assert judge.verdict(replace(run, **more)) is None
    assert judge.verdict(replace(run, source="another remark", crossings=[1.0]))["verdict"] == "verified"


def test_verdict_is_void_with_other_files_or_another_judge(tmp_path):
    judge, emulator = court(tmp_path)
    run = race_of()
    judge.check(run)
    emulator.key, judge._seen = "files 2", (-1e9, {})
    assert judge.verdict(run) is None
    emulator.key, judge._seen = "files 1", (-1e9, {})
    assert judge.verdict(run)
    judge.version = "another"
    assert judge.verdict(run) is None


def test_the_trace_belongs_to_the_verdict(tmp_path):
    judge, _ = court(tmp_path)
    run = race_of()
    judge.check(run)
    file = tmp_path / "project/traces" / f"{run.id}.bin"
    file.write_bytes(bytes(8) + file.read_bytes()[8:-8] + struct.pack("<q", 5))
    assert judge.verdict(run) and judge.trace(run) is None


@pytest.mark.parametrize("junk", [b"", b"{", b"[]", b"null", b'{"verdict": "verified"}'])
def test_damaged_verdict_files_count_for_nothing(tmp_path, junk):
    judge, _ = court(tmp_path)
    run = race_of()
    store.write(tmp_path / "project/verdicts" / f"{run.id}.json", junk)
    assert judge.verdict(run) is None


# ---- files from strangers
def file_of(run, **more) -> str:
    d = dict(format=1, map=run.map, driver=run.driver, laps=run.laps, wait=0, countdown=runs.packed(run.countdown), buttons=runs.packed(run.buttons))
    return json.dumps(d | more)


def test_claims_in_a_file_count_for_nothing(tmp_path):
    judge, _ = court(tmp_path)
    run = race_of(5)
    got = runs.imported(file_of(run, checks=[dict(way="power-on", equal=True)] * 2, verified=2, verdict="verified", time="0\"01", frames=1, crossings=[1, 2, 3, 4, 5], source="world record", id="0" * 16))
    assert got.id == run.id and not got.crossings and not got.source and not hasattr(got, "verified") and not hasattr(got, "checks")
    assert judge.verdict(got) is None
    assert judge.check(got)["frames"] == judge.check(run)["frames"] == 280


def test_own_files_keep_their_remarks(tmp_path):
    run = replace(race_of(1), crossings=[66.6], source="here", parent="x")
    got = runs.load(run.save(tmp_path))
    assert (got.crossings, got.source, got.parent, got.made, got.id) == ([66.6], "here", "x", run.made, run.id)


@pytest.mark.parametrize("bad", [
    dict(map="moon"), dict(laps=6), dict(laps=0), dict(laps=2.5), dict(laps="5"), dict(laps=True), dict(wait=-1), dict(wait=10 ** 9), dict(format=9), dict(buttons=""), dict(buttons="x"), dict(buttons=None), dict(buttons=5),
    dict(countdown=runs.packed(bytes(5))), dict(buttons=base64.b64encode(zlib.compress(bytes(10 ** 8), 9)).decode()), dict(buttons=base64.b64encode(zlib.compress(bytes(900))[:-6]).decode())], ids=range(16))
def test_bad_files_are_refused_with_a_sentence(bad):
    with pytest.raises(ValueError, match="."):
        runs.imported(file_of(race_of(), **bad))


@pytest.mark.parametrize("text", ["", "[]", "5", "null", "{}", '{"format": 1}', "[" * 100000], ids=range(7))
def test_no_run_files_are_refused(text):
    with pytest.raises(ValueError, match="."):
        runs.imported(text)


# ---- the emulator, as far as it can be tried without it
def test_paths_that_are_too_long_for_bizhawk_are_named_at_the_setup(tmp_path):
    from kartsearch.platform.windows import emulator
    short = emulator.Emulator(tmp_path / "b", tmp_path / "g.sfc", tmp_path / "w")
    assert not any("too long" in p for p in short.problems())
    long = emulator.Emulator(tmp_path / ("b" * 220), tmp_path / ("g" * 250), tmp_path / ("w" * 180))
    assert sum("too long" in p for p in long.problems()) == 3


def test_jobs_of_the_search_are_not_part_of_the_judge():
    assert not any("search" in name for name in judge_module.FILES)


@pytest.mark.parametrize("seed", range(20))
def test_shared_beginnings_are_played_once(seed):
    """Goes through the plan as search_jobs.lua does: every pattern must come out whole, and a state must be there when it is needed."""
    from kartsearch.platform.windows.search_jobs import plan
    r = random.Random(seed)
    patterns = sorted([r.choice((0, 0, 0, 1)) if k % 30 == 0 else 1 for k in range(163)] for _ in range(60))
    if seed % 2:
        r.shuffle(patterns)
    kept, played = {0: []}, 0
    for pattern, (begin, keep) in zip(patterns, plan(patterns)):
        kept = {at: state for at, state in kept.items() if at <= begin}
        now = list(kept[begin])
        for v in pattern[begin:]:
            now.append(v)
            played += 1
            if len(now) in keep:
                kept[len(now)] = list(now)
        assert now == pattern
    assert played < 163 * 60 * (.5 if seed % 2 == 0 else .9)


# ---- what the player may do
def test_the_player_never_writes_into_the_game():
    folder = judge_module.HERE.parent
    for file in [*(folder / "platform/windows").glob("*.lua"), *(folder.parent / "tools").glob("*.lua")]:
        code = "\n".join(line.split("--")[0] for line in file.read_text(encoding="utf-8").splitlines())
        assert not re.search(r"memory\.write|mainmemory|write_|writebyte|setregister|cheat|memory\s*\[|luanet|import_type|os\.execute|require", code), file


def test_the_player_of_the_judge_loads_a_state_only_at_the_start():
    code = (judge_module.HERE.parent / "platform/windows/player.lua").read_text(encoding="utf-8")
    race = code.split("job.kind == 'race'")[1].split("elseif job.kind")[0]
    assert "loadcorestate" not in race and "savestate" not in race and race.count("begin(job.state)") == 1
    assert ROM == judge_module_rom()


def judge_module_rom() -> str:
    from kartsearch.platform.windows.emulator import ROM as known
    return known
