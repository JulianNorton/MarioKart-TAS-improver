"""The export of a video: what the panel shows, the sound, both encoders' input, and the button. A pretend recorder stands for BizHawk. With --emulator the last test makes a real video."""
from __future__ import annotations

import struct
import wave
from pathlib import Path

import pytest

pytest.importorskip("PIL")
from PIL import Image

from kartsearch.platform.windows import film as recorder
from kartsearch.video import film
from test_app import Web, a_run, pretend, run_file, set_up          # noqa: F401 (a fixture)

B, RIGHT = 1 << 15, 1 << 8
OPEN = 1006665                          # what the game's empty places read as


def rows(n, countdown=163, lap=50, at=0):
    """A pretend race of five laps of 20"00 each, of `lap` frames; it holds B from the start on."""
    out = []
    for i in range(1, n + 1):
        done = min(max(i - countdown, 0) // lap, 5)
        out.append((i, B if i > at else 0, 128 + done, *(2000 * (k + 1) if k < done else OPEN for k in range(5))))
    return out


def test_the_panel_states():
    got = rows(500)
    states, finish = film.panel_states(got, [r[1] for r in got], 163, 5)
    assert finish == 250 and len(states) == 500
    assert states[162][0] is None and states[163][0] == 1
    assert states[-1] == (250, "0", B, 0, (2000, 4000, 6000, 8000, 10000))              # over a minute, and the frame stays at the finish
    assert states[163 + 49][4] == (2000,) and states[163 + 48][4] == ()
    assert film.panel_states(got, [0] * 500, 163, 5)[0][-1][3] == 500                    # the game read something else than the run says
    assert film.panel_states(got, [r[1] for r in got], 163, 3)[1] == 150
    assert film.panel_states(got[:300], [B] * 300, 163, 5)[1] is None                    # it does not finish


def test_presses_are_counted_when_a_button_goes_down():
    got = [(i, RIGHT if i % 6 < 3 else 0, 128, *[OPEN] * 5) for i in range(1, 164 + 600)]
    rate = film.panel_states(got, [r[1] for r in got], 163, 5)[0][-1][1]
    assert rate == str(int(100 / (600 * .0166)))


def test_the_panel_is_drawn(tmp_path):
    art = film.pad.write(tmp_path / "pad")
    panel = film.Panel(film.SIZE, art, 5)
    assert panel.left + panel.game[0] + panel.wide <= film.SIZE[0] and panel.game[1] == 1440
    empty, pressed = (panel.draw((10, "5", w, 0, (2000, 4000))) for w in (0, B))
    assert empty.size == (panel.wide, 1440) and empty.tobytes() != pressed.tobytes()
    for state in ((None, "-", 0, 0, ()), (4817, "16", 0xFFF0, 3, (1626, 3232, 4822, 6412, 7996))):
        panel.draw(state)
    assert all(v % 2 == 0 for size in (film.SIZE, film.SMALLER) for v in film.Plain(size).size)


def sound_file(path, frames, lead=3, after=14, rate=44100):
    """As the emulator leaves it: sound from before the run and some after it, sizes of 0 in the header. Every sample of the run is the number of its frame."""
    per = rate * film.FPS[1] / film.FPS[0]
    body = b"\x7f\x7f\x7f\x7f" * round(lead * per) + b"".join(struct.pack("<hh", int(i / per), int(i / per)) for i in range(round((frames + after) * per)))
    path.write_bytes(b"RIFF\0\0\0\0WAVE" + b"fmt " + struct.pack("<IHHIIHH", 16, 1, 2, rate, rate * 4, 4, 16) + b"data\0\0\0\0" + body)
    return path


def test_the_sound_begins_with_the_run(tmp_path):
    results = [film.read_sound(sound_file(tmp_path / "s.wav", 100, lead, after), 100, lead) for lead, after in ((0, 10), (1, 27), (6, 12))]
    assert results[0] == results[1] == results[2]                                       # however long the emulator ran before and after
    rate, channels, got = results[2]
    assert (rate, channels) == (44100, 2) and len(got) == round(100 * 44100 * film.FPS[1] / film.FPS[0]) * 4
    values = struct.unpack(f"<{len(got) // 2}h", got)
    assert values[0] == 0 and values[-1] == 99
    with pytest.raises(RuntimeError, match="too short"):
        film.read_sound(tmp_path / "s.wav", 200, 6)
    film.write_wav(tmp_path / "w.wav", rate, channels, got)
    with wave.open(str(tmp_path / "w.wav")) as w:
        assert w.getnframes() == len(got) // 4


@pytest.mark.parametrize("overlay", (True, False))
def test_the_avi(tmp_path, overlay):
    pictures = [tmp_path / f"frame-{i:05d}.png" for i in range(1, 21)]
    for p in pictures:
        Image.new("RGB", (256, 224), (200, 0, 0)).save(p)
    states = [(None, "-", 0, 0, ())] * 20
    seen = {}

    def encode(avi, mp4, size, fps, say):
        data_ = avi.read_bytes()
        seen.update(size=size, avi=data_)
        mp4.write_bytes(bytes(20000))
    by = film.make(pictures, states, sound_file(tmp_path / "s.wav", 20), 3, 5, tmp_path / "out" / "v.mp4", tmp_path, encode, overlay=overlay)
    avi = seen["avi"]
    assert by == "video encoder of Windows" and (tmp_path / "out" / "v.mp4").stat().st_size == 20000
    assert struct.unpack_from("<I", avi, 4)[0] == len(avi) - 8 and avi.count(b"00dc") == 40              # each once in the film and once in the index
    assert seen["size"] == (film.SMALLER if overlay else film.Plain(film.SMALLER).size)


def test_a_long_race_gets_a_lower_quality(tmp_path, monkeypatch):
    picture = tmp_path / "frame-00001.png"
    Image.effect_noise((256, 224), 20).convert("RGB").save(picture)
    asked = []
    monkeypatch.setattr(film, "write_avi", lambda path, jpegs, count, *_: asked.append(len(next(iter(jpegs)))))
    make = lambda n: film._without_ffmpeg([picture] * n, film.Plain(film.SMALLER), [None] * n, (44100, 2, b""), tmp_path / "v.mp4", tmp_path, lambda *_: None, lambda i: None)
    make(20), make(8000)
    assert asked[1] < asked[0]
    with pytest.raises(RuntimeError, match="too long"):
        make(10 ** 6)


@pytest.fixture
def made(pretend, tmp_path, monkeypatch):           # noqa: F811
    """A server with a run in it, a pretend recorder, and an encoder that leaves a file."""
    calls = []

    def record(em, words, state, say=lambda i: None):
        folder = tmp_path / "film"
        folder.mkdir(exist_ok=True)
        say(len(words) // 2)
        got = rows(len(words), lap=120)
        return dict(pictures=[folder / "none.png"] * len(words), rows=got, sound=folder / "none.wav", lead=1, folder=folder)

    def make(pictures, states, sound, lead, laps, out, work, encode, say, ffmpeg, overlay):
        say(0), say(None)
        calls.append(overlay)
        out.parent.mkdir(exist_ok=True)
        out.write_bytes(bytes(range(256)) * 10)
        return "pretend"
    monkeypatch.setattr(recorder, "record", record)
    monkeypatch.setattr(film, "make", make)
    set_up(pretend)
    run = a_run(600)
    pretend.post("/api/projects", dict(map="mc1", driver="mario"))
    pretend.done(pretend.post("/api/projects/mc1-mario-5/runs", run_file(run, tmp_path), status=202, Content_Type="application/json")["job"])
    pretend.address, pretend.page, pretend.calls = f"/api/projects/mc1-mario-5/runs/{run.id}/video", f"/projects/mc1-mario-5/runs/{run.id}", calls
    return pretend


def test_the_button(made, monkeypatch):
    assert made.get(made.address) == {"with": None, "without": None}
    made.get(made.address + ".mp4", 404)
    page = made.get(made.page)
    assert b"Export video" in page and b"<video" not in page
    assert made.post(made.address, dict(overlay="maybe"), status=400)["error"]["code"] == "choice"
    for fields, kind in (({}, "with"), (dict(overlay="without"), "without"), (dict(overlay=False), "without"), (dict(overlay="with"), "with")):
        j = made.done(made.post(made.address, fields, status=202))
        assert j["state"] == "done", j
        assert j["result"]["video"]["file"].endswith(f"-9s96-600-{made.page[-16:]}-{kind}-overlay.mp4") and j["result"]["video"]["finish"] == 600 and j["result"]["note"] is None, j
    assert made.calls == [True, False, False, True]
    both = made.get(made.address)
    assert both["with"]["bytes"] == both["without"]["bytes"] == 2560
    assert made.get(made.page).count(b"<video") == 2
    assert b"Saved as " in made.get(f"/jobs/{j['id']}")
    shown = []
    monkeypatch.setattr(recorder, "show", shown.append)
    made.post(made.address + "/show", dict(overlay="without"))
    assert str(shown[0]) == both["without"]["file"]


def test_a_new_video_while_a_player_has_the_old_one_open(made):
    first = made.done(made.post(made.address, {}, status=202))["result"]["video"]["file"]
    with open(first, "rb"):
        j = made.done(made.post(made.address, {}, status=202))
        assert j["state"] == "done" and j["result"]["video"]["file"] != first
        assert made.get(made.address)["with"]["file"] == j["result"]["video"]["file"]
    last = made.done(made.post(made.address, {}, status=202))["result"]["video"]["file"]
    assert last == first and len(list(Path(first).parent.iterdir())) == 1


def test_a_saved_video_can_be_played_in_the_browser(made):
    made.done(made.post(made.address, {}, status=202))
    page = made.get(made.page)
    assert b"Play in browser" in page and b'data-play-video="video-with"' in page and b'id="video-with"' in page
    results = made.get("/projects/mc1-mario-5/results")
    assert b"Play in browser" in results and b"?play=with#video-with" in results


def test_a_player_can_jump_in_the_video(made):
    made.done(made.post(made.address, {}, status=202))
    whole = made.get(made.address + ".mp4")
    assert whole == bytes(range(256)) * 10
    for asked, status, part, said in (("bytes=5-9", 206, whole[5:10], "bytes 5-9/2560"), ("bytes=2550-", 206, whole[2550:], "bytes 2550-2559/2560"), ("bytes=-4", 206, whole[-4:], "bytes 2556-2559/2560"),
                                      ("bytes=9000-", 416, b"", "bytes */2560"), ("nonsense", 200, whole, None)):
        got = made.ask("GET", made.address + ".mp4", headers={"Range": asked})
        assert (got[0], got[1], got[2].get("Content-Range")) == (status, part, said), asked


def test_a_failed_export_leaves_nothing(made, monkeypatch, tmp_path):
    def fails(*_):
        raise RuntimeError("ffmpeg did not work: no space")
    monkeypatch.setattr(film, "make", fails)
    j = made.done(made.post(made.address, {}, status=202))
    assert j["state"] == "error" and "no space" in j["error"]["text"]
    assert made.get(made.address)["with"] is None and not (tmp_path / "film").exists()


@pytest.mark.emulator
def test_a_real_video(data, files, sample):
    """The sample race through BizHawk and whichever encoder this computer has."""
    from kartsearch.app import service
    from kartsearch.core import runs
    run, w = runs.imported(sample.read_text(encoding="utf-8")), Web(service.Tool(data))
    try:
        w.post("/api/setup", dict(rom=files["rom"], emulator=files["emulator"]))
        w.post("/api/projects", dict(map=run.map, driver=run.driver, laps=run.laps))
        p = f"/api/projects/{run.map}-{run.driver}-{run.laps}"
        w.done(w.post(f"{p}/runs", sample.read_bytes(), status=202)["job"], 600)
        j = w.done(w.post(f"{p}/runs/{run.id}/video", dict(overlay="without"), status=202), 600)
        assert j["state"] == "done" and j["result"]["video"]["finish"] == 2992 and j["result"]["video"]["bytes"] > 1 << 20, j
    finally:
        w.close()
