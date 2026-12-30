"""The data folder, BizHawk movies and pictures: what needs no card, no emulator and no ROM."""
from __future__ import annotations

import io
import time
import zipfile

import numpy as np
import pytest

from kartsearch.core import maps, movie, picture, runs, store


def a_run(map_="mc1", driver="mario", laps=5, finish=600.0, seed=0, crossings=True) -> runs.Run:
    pads = bytes([1]) * 700 + bytes([seed % 251, seed // 251 % 251])
    return runs.Run(map_, driver, laps, runs.STANDARD, pads, [finish * (i + 1) / laps for i in range(laps)] if crossings else [], source=f"test {seed}")


# ---- the data folder
def test_data_folder_follows_the_environment(data):
    assert store.FOLDER == data.resolve() and store.folder() == data.resolve()
    project = store.Project.make("mc1", "mario")
    assert project.folder.parent.parent == data.resolve()
    assert [p.id for p in store.Project.all()] == ["mc1-mario-5"]
    assert store.settings()["share"] == .5
    store.save_settings(share=.3)
    assert store.settings()["share"] == .3 and store.settings()["rom"] == ""


def test_project_names(data):
    assert store.Project.make("rr", "dkjr", 3).id == "rr-dkjr-3"
    for bad in (("xx", "mario", 5), ("mc1", "xx", 5), ("mc1", "mario", 0), ("mc1", "mario", 6)):
        with pytest.raises(ValueError):
            store.Project.make(*bad)


def test_runs_are_kept_fastest_first_and_held_runs_apart(data):
    project = store.Project.make("mc1", "mario")
    slow, fast, refused = a_run(finish=900, seed=1), a_run(finish=800, seed=2), a_run(finish=700, seed=3)
    for run in (slow, fast, refused):
        project.add(run)
    store.write(project.folder / "search.json", dict(odd={refused.id: "why"}, made_from_odd=[fast.id]))      # nothing made from a refused run counts ...
    assert project.best().id not in (refused.id, fast.id) and project.uncounted() == {refused.id, fast.id}
    store.write(project.folder / "verdicts" / f"{fast.id}.json", dict(verdict="verified", judge=store.judge_version()))
    assert project.best().id == fast.id                                        # ... until the judge has verified it itself
    (project.folder / "search.json").unlink()
    (project.folder / "verdicts" / f"{fast.id}.json").unlink()
    store.write(project.folder / "verdicts" / f"{refused.id}.json", dict(verdict="refused", judge="an older one"))
    assert project.best().id == refused.id and project.said(refused.id) == "refused" and not project.refused(refused.id)        # void: it may be judged again
    store.write(project.folder / "verdicts" / f"{refused.id}.json", dict(verdict="refused", judge=store.judge_version()))
    assert [store.run_id(p) for p in project.files()] == [refused.id, fast.id, slow.id]
    assert project.best().id == fast.id
    project.hold(refused)                   # it moves: one run, one file
    assert [store.run_id(p) for p in project.files()] == [fast.id, slow.id] and [store.run_id(p) for p in project.held()] == [refused.id]
    assert project.find(refused.id)[1].id == refused.id
    open_ = a_run(seed=4, crossings=False)
    path = project.hold(open_)
    assert path.name.startswith("open-")
    open_.crossings = [100.0, 200, 300, 400, 500]
    project.add(open_)
    assert not path.exists() and project.best().id == open_.id
    with pytest.raises(ValueError):
        project.add(a_run(driver="toad", seed=5))
    for bad in ("../x", "0" * 15, "zz" * 8, ""):
        with pytest.raises(ValueError):
            project.find(bad)
    with pytest.raises(FileNotFoundError):
        project.find("0" * 16)


def test_listing_stays_fast_with_thousands_of_runs(data):
    project = store.Project.make("mc1", "mario")
    folder = project.folder / "runs"
    folder.mkdir()
    for i in range(5000):
        (folder / f"{3000 + i % 700}-{i:016x}.json").write_text("{}")
    began = time.perf_counter()
    files = project.files()
    took = time.perf_counter() - began
    assert len(files) == 5000 and files[0].name.startswith("3000-") and files[-1].name.startswith("3699-")
    assert took < 2


def test_paths_and_log(data):
    project = store.Project.make("mc1", "mario")
    way = np.array([[1, 2, 3, 4], [5, 6, 7, 0]])
    project.put_path("0" * 16, way)
    assert (project.path("0" * 16) == way).all() and project.path("1" * 16) is None
    for i in range(30):
        project.log("best", f"line {i}")
    assert [x["text"] for x in project.lines(3)] == ["line 27", "line 28", "line 29"]


# ---- movies
def a_movie(header=None, log=None, extra=()) -> bytes:
    head = dict(MovieVersion="BizHawk v2.0.0", Platform="SNES", Core="Snes9x", SHA1="AB" * 20, GameName="Super Mario Kart (USA)") | (header or {})
    lines = log if log is not None else ["[Input]", "LogKey:#Reset|Power|#P1 Up|P1 Down|P1 Left|P1 Right|P1 Select|P1 Start|P1 Y|P1 B|P1 X|P1 A|P1 L|P1 R|",
                                        "|..|............|", "|..|.......B....|", "[/Input]"]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Header.txt", "".join(f"{k} {v}\n" for k, v in head.items() if v is not None))
        z.writestr("Input Log.txt", "\n".join(lines) + "\n")
        for name, content in extra:
            z.writestr(name, content)
    return out.getvalue()


def test_movie_written_and_read_again():
    words = [maps.buttons(p) for p in range(256)] + [maps.START, maps.UP, maps.DOWN, maps.SELECT, 0]
    data = movie.write(words, "ab" * 20)
    got = movie.read(data, "ab" * 20)
    assert movie.BOOT == 1                              # measured with BizHawk: test_judge_emulator.py
    assert got.words == [0] * movie.BOOT + words and got.header["Core"] == "Snes9x" and got.header["emuVersion"] == "Version 2.11.1"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert set(z.namelist()) == {"Header.txt", "SyncSettings.json", "Input Log.txt"}
        assert z.read("Input Log.txt").decode().splitlines()[2] == "|..|............|"


def test_movie_columns_may_be_in_any_order_and_of_two_pads():
    key = "LogKey:#Reset|Power|#P1 B|P1 A|P1 Up|P1 Down|P1 Left|P1 Right|P1 Select|P1 Start|P1 Y|P1 X|P1 L|P1 R|#P2 B|P2 A|"
    got = movie.read(a_movie(log=["[Input]", key, "|..|BA..........|.A|", "[/Input]"]))
    assert got.words == [maps.B | maps.A]


@pytest.mark.parametrize("header, words", [
    (dict(Core="BSNESv115+"), "another core"), (dict(Core=None), "another core"), (dict(Platform="NES"), "not of a Super Nintendo"),
    (dict(StartsFromSavestate="True"), "savestate"), (dict(StartsFromSaveram="True"), "saved game data"), (dict(SHA1="CD" * 20), "another game"),
    (dict(SHA1=None, GameName="F-Zero"), "does not say"), (dict(MovieVersion="x"), "not a BizHawk movie")])
def test_movies_that_cannot_be_used_are_refused_with_a_sentence(header, words):
    with pytest.raises(ValueError, match=words):
        movie.read(a_movie(header), "AB" * 20)


def test_harmful_and_broken_movies():
    for data in (b"", b"PK", b"not a zip at all", a_movie()[:200]):
        with pytest.raises(ValueError):
            movie.read(data)
    with pytest.raises(ValueError, match="too many files|odd names"):
        movie.read(a_movie(extra=[(f"{i}.txt", "") for i in range(100)]))
    for name in ("../evil.txt", "/etc/x", "c:/x"):
        with pytest.raises(ValueError, match="odd names"):
            movie.read(a_movie(extra=[(name, "")]))
    bomb = a_movie(log=["x" * (17 << 20)])                   # 17 MB packed into a few kilobytes
    assert len(bomb) < 100_000
    with pytest.raises(ValueError, match="too large"):
        movie.read(bomb)
    with pytest.raises(ValueError, match="too large"):
        movie.read(b"PK" + bytes(movie.MAX_FILE))
    key = "LogKey:#Reset|Power|#P1 Up|P1 Down|P1 Left|P1 Right|P1 Select|P1 Start|P1 Y|P1 B|P1 X|P1 A|P1 L|P1 R|"
    with pytest.raises(ValueError, match="Reset or Power"):
        movie.read(a_movie(log=[key, "|r.|............|"]))
    with pytest.raises(ValueError, match="cannot be read"):
        movie.read(a_movie(log=[key, "|..|...|"]))
    with pytest.raises(ValueError, match="not a normal SNES pad"):
        movie.read(a_movie(log=["LogKey:#Reset|Power|#P1 Up|", "|..|.|"]))
    with pytest.raises(ValueError, match="longer than"):
        movie.read(a_movie(log=[key] + ["|..|............|"] * (movie.MAX_FRAMES + 1)))
    with pytest.raises(ValueError, match="no frames"):
        movie.read(a_movie(log=[key]))


def test_race_clock():
    ram = bytearray(131072)
    for frames, (m, s, high, low) in ((1, (0, 0, 0x01, 0x66)), (2992, (0, 0x49, 0x66, 0x72)), (4831, (1, 0x20, 0x19, 0x46))):
        ram[0x104], ram[0x102], ram[0x101], ram[0x100] = m, s, high, low
        assert movie.clock(bytes(ram)) == frames


# ---- pictures
def test_png_written_read_and_drawn_on():
    pixels = (np.arange(48 * 32 * 3) % 251).reshape(32, 48, 3).astype("u1")
    assert (picture.read_png(picture.png(pixels)) == pixels).all()
    canvas = np.zeros((64, 64, 3), "u1")
    picture.line(canvas, [(1, 1), (30, 1), (500, 500), (-20, 3)], (255, 0, 0))
    assert (canvas[1, 1:31] == (255, 0, 0)).all() and canvas[40:, 40:].sum() == 0       # a jump is left open
    with pytest.raises(ValueError):
        picture.read_png(b"\x89PNG\r\n\x1a\n")


def test_a_race_start_is_checked_before_it_is_kept(tmp_path, monkeypatch):
    """BizHawk sometimes runs one frame before its script begins: such a start is thrown away and made again."""
    from kartsearch.core import maps
    from kartsearch.platform.windows import checked, emulator
    made, way = [], maps.way("rr", "bowser")

    def start(self, given):
        folder = tmp_path / f"start{len(made)}"
        folder.mkdir()
        made.append(folder)
        return dict(frames=443, map=5, driver=4, state=folder / "countdown.State", folder=folder)

    def play(self, words, go, state=None, **_):
        folder = tmp_path / "play"
        folder.mkdir(exist_ok=True)
        if state is None:
            assert go == len(words) == len(way) + 443
        late = state is not None and len(made) <= wrong
        return dict(ram=b"late" if late else b"good", folder=folder)
    monkeypatch.setattr(emulator.Emulator, "__init__", lambda self: None)
    monkeypatch.setattr(emulator.Emulator, "start", start)
    monkeypatch.setattr(emulator.Emulator, "play", play)
    wrong = 1
    assert checked.Checked().start(way)["folder"] == made[1] and not made[0].exists() and made[1].exists() and not (tmp_path / "play").exists()
    made.clear()
    for folder in tmp_path.glob("start*"):
        folder.rmdir()
    wrong = 99
    with pytest.raises(emulator.EmulatorError, match="differently each time"):
        checked.Checked().start(way)
    assert len(made) == checked.TRIES and not any(f.exists() for f in made)


def test_thwomps_on_the_map():
    import numpy as np
    from kartsearch.core import maps, picture
    from kartsearch.app import thwomps
    from kartsearch.engine import world
    rom, at = bytearray(1 << 19), world.OBSTACLE_LIST + 64 * maps.MAPS["rr"].number
    for i, (x, y) in enumerate([(604, 60), (852, 668)]):
        rom[at + 2 * i:at + 2 * i + 2] = (y // 8 * 128 + x // 8).to_bytes(2, "little")
    assert thwomps.places(bytes(rom), "rr")[:2] == [(604, 60), (852, 668)] and thwomps.places(bytes(rom), "mc1") == []
    way = np.array([[600, 60], [608, 60], [601, 57], [600.99, 60], [608.9, 64.9], [609, 60], [604, 56.9]])        # as in kart.h: 4 pixels before is outside, 4 after is inside
    through = lambda k, crossings: thwomps.laps_through((604, 60), way[k:k + 1], crossings)
    assert [bool(through(k, [-2.0, -1.0, 9.0])) for k in range(7)] == [False, True, True, False, True, False, False]
    assert through(1, [-1.0, 9.0]) == [2] and through(1, [5.0, 9.0]) == []        # in lap 1 they hang still
    pixels = np.zeros((1024, 1024, 3), "u1")
    picture.thwomps(pixels, [(604, 60), (604, 52)], [picture.CLEAR, picture.IN_THE_WAY])
    assert tuple(pixels[60, 604]) == picture.CLEAR and tuple(pixels[52, 604]) == picture.IN_THE_WAY and tuple(pixels[56, 604]) == (0, 0, 0)
def test_the_glitch_driver():
    from kartsearch.core import maps, movie
    from kartsearch.engine import known
    way, opening = maps.way("mc1", "barcode"), maps.glitch_opening()
    assert way[:len(opening)] == list(opening) and 190_000 < len(opening) < 210_000 and max(opening) > 0xFFFF         # player 2 drives too
    assert maps.way("mc1", "mario")[-60:] == way[-60:] and max(maps.way("mc1", "mario")) <= 0xFFFF
    assert "glitch" in known.search_refusal("barcode") and known.search_refusal("mario") is None
    assert movie.read(movie.write(way[5000:9000], "AB" * 20)).words[movie.BOOT:] == [w & 0xFFFF for w in way[5000:9000]]
    import io, zipfile
    log = lambda words: zipfile.ZipFile(io.BytesIO(movie.write(words, "AB" * 20))).read("Input Log.txt").decode().splitlines()
    two, one = log([maps.B, maps.B << 16]), log([maps.B])
    assert "P2 B|" in two[1] and "P2" not in one[1] and two[3].split("|")[2:4] == [".......B....", "." * 12] and two[4].split("|")[2:4] == ["." * 12, ".......B...."]
    assert log(iter([maps.B, maps.B << 16])) == two
