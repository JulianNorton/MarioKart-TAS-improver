"""The judge with the real BizHawk and the real game: python -m pytest tests/test_judge_emulator.py --emulator. Every test makes its data folder from nothing."""
from __future__ import annotations

import shutil
import time
from dataclasses import replace
from pathlib import Path

import pytest

from kartsearch.core import files as places
from kartsearch.core import judge as judge_module
from kartsearch.core import runs, store, times
from kartsearch.core.judge import Judge
from kartsearch.core.starts import Starts

HERE = Path(__file__).parent
FOREIGN = "J\u00fcrgen Gro\u00df \u0142 \u3042"       # Western letters, blanks, a Polish and a Japanese letter
pytestmark = pytest.mark.emulator


@pytest.fixture(scope="module")
def court(tmp_path_factory, files):
    """A judge in an empty data folder, as on a stranger's computer. Its name has letters of several alphabets, so every test here shows that they do no harm."""
    folder = tmp_path_factory.mktemp("data") / FOREIGN
    store.write(folder / "settings.json", dict(rom=files["rom"], emulator=files["emulator"]))
    emulator = places.emulator(folder)
    yield Judge(folder / "projects/test", Starts(folder / "starts", emulator))
    emulator.stop()
    emulator.clean()


def test_the_sample_is_verified_in_an_empty_data_folder(court, sample):
    said = court.check(runs.load(sample))
    assert (said["verdict"], said["frames"], said["time"], said["best_lap"]) == ("verified", 2992, '49"66', '9"83'), said["reason"]


def test_a_race_on_the_other_map(court):
    said = court.check(runs.load(HERE / "race-rr.json"))
    assert (said["verdict"], said["frames"], said["time"], said["laps"]) == ("verified", 4831, '1\'20"19', ['16"21', '16"01', '16"01', '15"97', '15"99']), said["reason"]


def test_a_slow_bad_drive_with_another_driver(court):
    """Crashes, wrong ways, standing about: honest all the same. The game's record list must name Luigi."""
    run = runs.load(HERE / "race-messy.json")
    said = court.check(run)
    assert run.driver == "luigi" and (said["verdict"], said["frames"]) == ("verified", 8295), said["reason"]


def test_a_kart_that_is_carried_over_the_line(court):
    """The kart falls, and is carried back over the line. The game's clock ticks before it moves such a kart, so the lap ends in frame 4260 and has the time of 4261."""
    said = court.check(runs.load(HERE / "race-carried.json"))
    assert (said["verdict"], said["driven"], said["frames"], said["time"]) == ("verified", 4260, 4261, times.total(4261)), said["reason"]
    assert any("carried over the line" in n for n in said["notes"])


@pytest.mark.parametrize("laps", [1, 2, 3, 4])
def test_fewer_laps(court, sample, laps):
    said = court.check(replace(runs.load(sample), laps=laps, crossings=[]))
    assert said["verdict"] == "verified" and said["laps"] == ['10"30', '9"83', '9"84', '9"85'][:laps], said["reason"]


@pytest.mark.parametrize("frame, moves", [(901, True), (900, False)])
def test_one_changed_button(court, sample, frame, moves):
    """It is another race: the old verdict does not count for it, and the game does something else with it. In frame 900 left is held too, so the game takes no notice of right:
    the kart goes the same way, but the memory shows the button."""
    run = runs.load(sample)
    old = court.verdict(run) or court.check(run)
    way = court.trace(run)
    pads = bytearray(run.buttons)
    pads[frame] ^= 8
    other = replace(run, buttons=bytes(pads))
    assert other.id != run.id and court.verdict(other) is None and court.trace(other) is None
    said = court.check(other)
    assert said["replays"][0]["memory"] != old["replays"][0]["memory"] and said["inputs"] != old["inputs"]
    assert (said["trace"] != old["trace"]) == moves
    assert court.verdict(run)["frames"] == 2992 and (court.trace(run) == way).all()


def test_a_race_that_ends_too_early(court, sample):
    run = runs.load(sample)
    said = court.check(replace(run, buttons=run.buttons[:2900]))
    assert (said["verdict"], said["kind"]) == ("refused", "finished") and "lap 5 of 5" in said["reason"]


@pytest.mark.parametrize("drives, says, verdict", [(3, 2, "verified"), (2, 3, "refused"), (2, 5, "refused")])
def test_a_file_with_the_wrong_number_of_laps(court, sample, drives, says, verdict):
    """The number of laps is what is asked for. More laps than driven: refused. Fewer: a race of so many laps, and what comes after its finish does not count."""
    run = runs.load(sample)
    said = court.check(replace(run, laps=says, crossings=[], buttons=run.buttons[:{2: 1214, 3: 1804}[drives]]))
    assert said["verdict"] == verdict, said["reason"]
    if verdict == "verified":
        assert said["of_laps"] == says == len(said["laps"]) and said["frames"] == 1213
    else:
        assert said["kind"] == "finished" and said["time"] is None and said["frames"] is None and f"of {says}" in said["reason"]


@pytest.mark.parametrize("other", [("mc1", "toad", 0), ("rr", "dkjr", 0), ("mc1", "dkjr", 7)], ids=["driver", "map", "countdown"])
def test_the_state_of_another_countdown(court, sample, other):
    """A file with the right name and the wrong contents in the user's data folder."""
    run = runs.load(sample)
    file, wrong = court.starts.get("mc1", "dkjr").state[0], court.starts.get(*other).state[0].read_bytes()
    right = file.read_bytes()
    file.write_bytes(wrong)
    try:
        said = court.check(replace(run, buttons=run.buttons + bytes(1)))         # a run that has no verdict yet
        assert said["verdict"] == "trouble", said["reason"]
        assert ("could not be loaded" if other[2] == 0 else "began differently") in said["reason"]
    finally:
        file.write_bytes(right)


def test_other_buttons_than_those_of_the_run(court, sample, monkeypatch):
    """One of the two replays gets one button more: that is not the fault of the run."""
    real = court.emulator.race

    def race(words, go, finish, state=None, *more):
        words = list(words)
        if state is None:
            words[go + 500] ^= 0x100
        return real(words, go, finish, state, *more)
    monkeypatch.setattr(court.emulator, "race", race)
    run = runs.load(sample)
    said = court.check(replace(run, buttons=run.buttons + bytes(2)))
    assert said["verdict"] == "trouble" and "frame 501 the game read other buttons" in said["reason"], said["reason"]


def test_memory_that_is_not_on_the_list(court, sample, monkeypatch):
    """The place of the second split is taken out of the list, for this test only: the judge must name it, and the frame in which lap 2 begins."""
    mask, critical, known = judge_module._honest()
    mask = mask.copy()
    mask[judge_module.SPLITS + 12] = False
    monkeypatch.setattr(judge_module, "_honest", lambda: (mask, critical, known))
    said = court.check(runs.load(sample))
    assert (said["verdict"], said["kind"], said["frame"]) == ("refused", "unknown memory", 1213) and "$7E0F38" in said["reason"]


# ---- files that do not belong there, in a copy of the emulator
@pytest.fixture(scope="module")
def copy(tmp_path_factory, files):
    from kartsearch.platform.windows.emulator import KNOWN
    folder, here = tmp_path_factory.mktemp("bizhawk") / FOREIGN, Path(files["emulator"])
    for name in [*KNOWN["files"], "defctrl.json"]:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(here / name, folder / name)
    shutil.copytree(here / "gamedb", folder / "gamedb")
    rom = tmp_path_factory.mktemp("game") / FOREIGN / "Super Mario Kart (USA).sfc"
    rom.parent.mkdir()
    shutil.copyfile(files["rom"], rom)
    data = tmp_path_factory.mktemp("data")
    store.write(data / "settings.json", dict(rom=str(rom), emulator=str(folder)))
    emulator = places.emulator(data)
    yield Judge(data / "projects/test", Starts(data / "starts", emulator)), folder, rom
    emulator.stop()
    emulator.clean()
    rom.unlink()                                            # no copy of the game stays behind


def test_cheats_saves_and_patches_have_no_effect(copy, sample):
    """They lie where BizHawk looks for them, with its own names. With its usual settings it loaded the cheat and the save, but no patch (tried once by hand)."""
    judge, folder, rom = copy
    for place in (folder, folder / "SNES", folder / "SNES/Cheats", folder / "SNES/SaveRAM", folder / "SNES/State", rom.parent):
        place.mkdir(parents=True, exist_ok=True)
        (place / f"{rom.stem}.cht").write_text("10EA\tFF\tN\tWRAM\t1\tfast\tb\th\t0\tNone\t\n")
        (place / f"{rom.stem}.SaveRAM").write_bytes(b"\xa5" * 2048)
        (place / f"{rom.stem}.srm").write_bytes(b"\xa5" * 2048)
        (place / f"{rom.stem}.ips").write_bytes(b"PATCH\x00\xff\xc0\x00\x04XXXXEOF")
    said = judge.check(runs.load(sample))
    assert (said["verdict"], said["frames"]) == ("verified", 2992), said["reason"]


@pytest.mark.parametrize("name", ["dll/snes9x.wbx.zst", "dll/foreign.dll"])
def test_a_changed_or_foreign_program_file_is_trouble(copy, sample, name):
    judge, folder, _ = copy
    run, file = runs.load(sample), folder / name
    before = file.read_bytes() if file.exists() else None
    file.write_bytes((before or b"") + b"!")
    try:
        said = judge.check(run)
        assert said["verdict"] == "trouble" and name in said["reason"] and judge.verdict(run) is None
    finally:
        file.write_bytes(before) if before else file.unlink()


# ---- the emulator itself
def test_driving_oneself(court, sample):
    """The buttons are written down as they were pressed; and when nobody starts, it ends by itself and gives nothing."""
    e, state, words = court.emulator, court.starts.get("mc1", "dkjr").state, runs.load(sample).words()[:600]
    assert [w for w, _ in e.drive(state, test=words)] == words
    assert e.drive(state, seconds=6) == []


def test_watching_ends_by_itself(court, sample):
    began = time.monotonic()
    court.emulator.watch(runs.load(sample).words(), 163, court.starts.get("mc1", "dkjr").state, seconds=6)
    assert 5 < time.monotonic() - began < 25


def test_what_is_left_behind_is_removed(court):
    """The folder of a program that does not run any more."""
    old = court.emulator.work.parent / "4194300"
    (old / "race").mkdir(parents=True)
    court.emulator.sweep()
    assert not old.exists() and not court.emulator.running


def test_a_movie_goes_like_the_race_that_was_judged(court, tmp_path):
    """BizHawk plays a written movie by itself. At GO all of the game's memory must be the same as when we press the buttons: with one frame more or less the Thwomps go differently."""
    import hashlib
    import subprocess
    from kartsearch.core import movie
    e, run = court.emulator, runs.load(HERE / "race-rr.json")
    way = list(court.starts.get(run.map, run.driver).way)
    words, go = way + run.words()[:300], len(way) + runs.COUNTDOWN
    ours = e.play(words, go)
    shutil.rmtree(ours["folder"])
    (tmp_path / "m.bk2").write_bytes(movie.write(words, hashlib.sha1(Path(e.rom).read_bytes()).hexdigest()))
    settings = e_settings(tmp_path)
    (tmp_path / "config.ini").write_text(settings, encoding="utf-8")
    out = tmp_path.as_posix()
    (tmp_path / "look.lua").write_text(f"""client.unpause() client.speedmode(6400) emu.limitframerate(false) memory.usememorydomain('WRAM')
while emu.framecount() < {go + movie.BOOT} do emu.frameadvance() end
local f = io.open('{out}/movie.part', 'wb') f:write(movie.mode() == 'PLAY' and memory.read_bytes_as_binary_string(0, 131072) or 'no movie') f:close()
os.rename('{out}/movie.part', '{out}/movie.ram') while true do emu.yield() end""")
    look = subprocess.STARTUPINFO()
    look.dwFlags, look.wShowWindow = look.dwFlags | subprocess.STARTF_USESHOWWINDOW, 7
    p = subprocess.Popen([str(e.exe), f"--config={tmp_path / 'config.ini'}", f"--movie={tmp_path / 'm.bk2'}", f"--lua={tmp_path / 'look.lua'}", str(e.rom)], cwd=e.folder, startupinfo=look)
    try:
        until = time.time() + 90
        while not (tmp_path / "movie.ram").exists() and p.poll() is None and time.time() < until:
            time.sleep(.2)
    finally:
        p.kill()
        p.wait()
    got = (tmp_path / "movie.ram").read_bytes()
    assert len(got) == 131072 and [i for i in range(131072) if got[i] != ours["ram"][i]] == []


def e_settings(folder) -> str:
    import json
    from kartsearch.platform.windows import emulator as windows
    paths = [{"Type": t, "Path": folder.as_posix() if t == "Base" else p, "System": "SNES"} for t, p in windows.FOLDERS.items()]
    paths += [{"Type": t, "Path": folder.as_posix(), "System": "Global_NULL"} for t in windows.SHARED]
    return json.dumps(windows.SETTINGS | {"PathEntries": {"Paths": paths, "UseRecentForRoms": False, "LastRomPath": "."}})
