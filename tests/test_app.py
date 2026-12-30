"""The server and everything behind it, over HTTP, with an empty data folder. A pretend emulator, judge and search stand for the real ones, so no card, no
emulator and no ROM are needed. With --emulator the last test uses the real ones (and the paths in tool/data/settings.json)."""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from math import ceil
from pathlib import Path
from urllib.parse import urlencode

import numpy as np
import pytest

from kartsearch.app import server as web
from kartsearch.app import service
from kartsearch.app.compare import compare
from kartsearch.app.jobs import Searches
from kartsearch.core import maps, movie, picture, runs, store, times

RACE_GO = 200           # the pretend game: so many frames after the menus is GO
ITEM = 64               # the pretend kart finishes in the frame after the first one with the A button

SEARCH = '''
import json, os, sys, time
folder, began = sys.argv[1], time.time()
def put(state, **more):     # the pid is not that of the process that was started, as under a .venv, where python.exe is a launcher
    open(folder + "/status.part", "w").write(json.dumps(dict(state=state, pid=os.getpid() + 100000, began=began, at=time.time(), **more)))
    for attempt in range(200):                  # Windows refuses while somebody reads the file
        try:
            return os.replace(folder + "/status.part", folder + "/status.json")
        except PermissionError:
            time.sleep(.01)
print("the pretend search begins", flush=True)
while True:
    try:
        control = json.load(open(folder + "/control.json"))
    except (OSError, ValueError):
        time.sleep(.02); continue
    if control["share"] == 0.07:
        print("Boom: the card said no", flush=True); sys.exit(3)
    if control["want"] == "stop":
        if control["share"] == 0.11:            # like the real one: it takes a moment to end, and does not look back
            time.sleep(1.5)
        put("stopped", why="Stopped by the user"); break
    if control.get("minutes") and time.time() - began > 60 * control["minutes"]:     # like the real one: it ends when its time is over
        put("stopped", why="The time that the user gave is over"); break
    put("paused" if control["want"] == "pause" else "running", jobs=1, tries=1000, session_tries=400, spent=2.0, job=dict(what="polish", why="Family 1 climbs: every stretch (pretending)", part=.5, at=[100, 200]),
        lines=[[[400, 800], [480, 820]]], families=[dict(id=1, step=2, exact=610.5)])
    time.sleep(.05)
'''


def finish_of(run: runs.Run) -> int:
    return next((i + 1 for i, pad in enumerate(run.buttons) if pad & ITEM), len(run.buttons) - 3)


def place(frame: int) -> tuple[int, int]:
    """Where the pretend kart is, n frames after GO (16.16 fixed point)."""
    return (100 << 16) + max(frame, 0) * (1 << 15), (500 << 16) + 0


class FakeEmulator:
    hold: threading.Event | None = None       # the judge or the drive waits for it
    drives: list = []
    shift = 0                                 # the movie's race goes differently by so many pixels

    def __init__(self, data: Path, rom: Path):
        self.rom, self.core = rom, data.parent / "bizhawk" / "dll" / "snes9x.wbx.zst"
        self.work = data / "work" / "fake"
        self.stopped = threading.Event()

    def sha256(self, path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def facts(self):
        return dict(ok=True, problems=[], emulator="pretend")

    def start(self, way):
        out = self.work / uuid.uuid4().hex
        out.mkdir(parents=True)
        for name, data in (("countdown.State", b"state"), ("vram.bin", bytes(65536)), ("cgram.bin", bytes(512))):
            (out / name).write_bytes(data)
        map_, driver = next((m, d) for m in maps.MAPS for d in maps.DRIVERS if maps.way(m, d) == list(way))
        return dict(frames=RACE_GO, map=maps.MAPS[map_].number, driver=maps.DRIVERS[driver].number, state=out / "countdown.State", vram=out / "vram.bin",
                    cgram=out / "cgram.bin", folder=out)

    def play(self, words, go, state=None, shots=(), after=None):
        """From power-on only: the race is where the menus of Mario Circuit 1 with Mario end."""
        menus = len(maps.way("mc1", "mario"))
        green = menus + RACE_GO
        finish = next((i + 1 - green for i, w in enumerate(words) if i >= green and w & maps.A), None)
        trace = []
        for n in range(go + 1, len(words) + 1):
            t = n - green
            lap = 0 if t < -200 else 127 if t < 30 else 133 if finish and t >= finish else 128
            x, y = place(t)
            x += self.shift << 16 if t > 100 else 0
            trace.append((n - go, x >> 16, x & 0xFFFF, y >> 16, y & 0xFFFF, lap, 0, 100, 0, 0))
        ram = bytearray(131072)
        if go >= green:
            units = (go - green + 1) * 166
            bcd = lambda v: v // 10 * 16 + v % 10
            ram[0x104], ram[0x102], ram[0x101], ram[0x100] = bcd(units // 600000), bcd(units // 10000 % 60), bcd(units // 100 % 100), bcd(units % 100)
        ram[0x124], ram[0x1012] = maps.MAPS["mc1"].number, maps.DRIVERS["mario"].number
        return dict(trace=trace, ram=bytes(ram))

    def drive(self, state, laps=5, seconds=None, test=None):
        if self.hold:
            self.hold.wait(10)
        return self.drives.pop(0)

    def watch(self, words, go, state=None, fast_until=None, seconds=None):
        self.stopped.wait(.05)

    def stop(self):
        self.stopped.set()
        if self.hold:
            self.hold.set()


class FakeJudge:
    """Finishes where finish_of() says. A run that presses Select in its first frame is refused, with X (bit 128) there is trouble."""

    version = None                      # None: that of the real judge, which the data folder compares with
    carried = False                     # the last lap ends while the kart is carried: the game counts one frame more than was driven

    def __init__(self, folder, starts):
        self.folder, self.starts = Path(folder), starts

    def _file(self, run):
        return self.folder / "verdicts" / f"{run.id}.json"

    def check(self, run, picture=None):
        if FakeEmulator.hold:
            FakeEmulator.hold.wait(10)
        self.starts.get(run.map, run.driver, run.wait)          # like the real one: the start of the race is made if it is not there
        end = finish_of(run)
        kind = "trouble" if run.buttons[0] & 128 else "refused" if run.buttons[0] & ITEM or end < 50 else "verified"
        crossings = [end * (i + 1) / run.laps - .25 for i in range(run.laps)]
        crossings[-1] += self.carried
        v = dict(verdict=kind, reason="" if kind == "verified" else "the pretend judge says no", frame=0 if kind == "refused" else None, judge=FakeJudge.version or store.judge_version())
        if kind == "verified":
            v |= dict(frames=ceil(crossings[-1]), driven=end, crossings=crossings, exact=crossings[-1], time=times.total(ceil(crossings[-1])), laps=times.laps(crossings), best_lap=min(times.laps(crossings), key=lambda t: (len(t), t)), notes=["a note"])
        if kind != "trouble":                   # like the real one: trouble is said, never kept
            store.write(self._file(run), v)
        return v

    def verdict(self, run):
        v = store.read(self._file(run))
        return v if v and v["judge"] == (FakeJudge.version or store.judge_version()) else None

    def trace(self, run):
        if not self._file(run).is_file():
            return None
        return np.array([(n, *place(n), 128, 0, 100, 0, 0) for n in range(finish_of(run) + 1)], "i8")


def a_run(finish=600, map_="mc1", driver="mario", laps=5, first=1, seed=0) -> runs.Run:
    pads = bytearray([1]) * (finish + 3)
    pads[0] = first
    pads[finish - 1] |= ITEM
    pads[1] = 1 if not seed else 5
    pads[2] = 1 + seed % 3 * 4
    return runs.Run(map_, driver, laps, runs.STANDARD, bytes(pads), [finish * (i + 1) / laps for i in range(laps)], source="made for a test")


def run_file(run: runs.Run, tmp: Path) -> bytes:
    return run.save(tmp / "made").read_bytes()


class Web:
    """A server on a free port and a client that may say anything."""

    def __init__(self, tool):
        self.tool = tool
        self.server = web.Server(("127.0.0.1", 0), tool)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs=dict(poll_interval=.05), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.tool.close()

    def ask(self, method, path, body=b"", headers=None, key=True):
        headers = dict(headers or {})
        if key and method == "POST":
            headers.setdefault("X-Kartsearch", "1")
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            headers.setdefault("Content-Type", "application/json")
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.putrequest(method, path, skip_host="Host" in headers)
        if method == "POST":
            headers.setdefault("Content-Length", str(len(body)))
        for k, v in headers.items():
            c.putheader(k, v)
        c.endheaders(body if method == "POST" else None)
        r = c.getresponse()
        data = r.read()
        c.close()
        kind = r.headers.get("Content-Type", "")
        return r.status, json.loads(data) if kind == "application/json" and "attachment" not in r.headers.get("Content-Disposition", "") else data, r.headers

    def get(self, path, status=200):
        got = self.ask("GET", path)
        assert got[0] == status, (path, got[:2])
        return got[1]

    def post(self, path, body=b"", status=200, **headers):
        got = self.ask("POST", path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        assert got[0] == status, (path, got[:2])
        return got[1]

    def done(self, job, patience=30):
        """Waits for a job."""
        until = time.time() + patience
        while time.time() < until:
            j = self.get(f"/api/jobs/{job['id']}")
            if j["state"] != "running":
                return j
            time.sleep(.02)
        raise AssertionError("the job never ended")

    def until(self, project, *states):
        until = time.time() + 90                # a new program may take long to start on a busy computer
        while time.time() < until:
            s = self.get(f"/api/projects/{project}")["search"]
            if s["state"] in states:
                return s
            time.sleep(.05)
        out = self.tool.data / "projects" / project / "search.txt"
        raise AssertionError(f"the search stays {s['state']}: {out.read_text(errors='replace')[-800:] if out.is_file() else 'it printed nothing'}")


@pytest.fixture
def pretend(data, tmp_path, monkeypatch):
    """A server with pretend emulator, judge and search; the ROM and BizHawk are small made-up files."""
    if not hasattr(runs, "imported"):
        pytest.skip("core.runs.imported is not there")
    rom = tmp_path / "smk.sfc"
    rom.write_bytes(bytes(range(256)) * 128)
    hawk = tmp_path / "bizhawk"
    (hawk / "dll").mkdir(parents=True)
    (hawk / "EmuHawk.exe").write_bytes(b"x")
    (hawk / "dll" / "snes9x.wbx.zst").write_bytes(b"y")
    monkeypatch.setattr("kartsearch.platform.windows.emulator.ROM", hashlib.sha256(rom.read_bytes()).hexdigest())
    monkeypatch.setattr(service, "packages", lambda: dict(numpy="1", cupy="1"))
    assets = web.STATIC
    monkeypatch.setattr(web, "STATIC", tmp_path / "static")
    (tmp_path / "static").mkdir()
    for name in ("kartsearch.css", "kartsearch.js", "SHADCN-LICENSE.txt", "SourceSans3VF-Upright.woff2", "SOURCE-SANS-3-OFL.txt"):
        (web.STATIC / name).write_bytes((assets / name).read_bytes())
    (tmp_path / "static" / "page.js").write_text("// the owner's")
    (tmp_path / "secret.txt").write_text("secret")
    (tmp_path / "search.py").write_text(SEARCH)
    FakeEmulator.hold, FakeEmulator.drives, FakeEmulator.shift = None, [], 0
    monkeypatch.setattr(FakeJudge, "carried", False)
    monkeypatch.setattr(FakeJudge, "version", None)

    def emulator(folder):
        path = store.settings(folder)["rom"]
        if not path:
            raise FileNotFoundError("The setup is not finished: rom is missing")
        return FakeEmulator(folder, Path(path))
    tool = service.Tool(data, judge=FakeJudge, emulator=emulator, card=lambda: dict(ok=True, name="Pretend card", memory=2 ** 33),
                        search=lambda folder: [sys.executable, str(tmp_path / "search.py"), str(folder)])
    w = Web(tool)
    w.rom, w.hawk, w.tmp = rom, hawk, tmp_path
    yield w
    w.close()


def set_up(w):
    got = w.post("/api/setup", dict(rom=f'"{w.rom}"', emulator=str(w.hawk / "EmuHawk.exe"), share=.4))
    assert got["ready"] and got["share"] == .4 and got["emulator"]["path"] == str(w.hawk.resolve())
    return got


def test_choosing_a_file_in_a_window(pretend, monkeypatch):
    from kartsearch.platform.windows import choose
    w, picked = pretend, {}
    monkeypatch.setattr(choose, "ask", lambda what: picked[what])
    picked.update(rom=str(w.rom), emulator=str(w.hawk / "EmuHawk.exe"))
    assert w.post("/api/setup/choose", dict(what="rom"))["rom"]["ok"]
    assert w.post("/api/setup/choose", dict(what="emulator"))["emulator"]["path"] == str(w.hawk.resolve())
    picked["rom"] = ""                              # the window was closed
    got = w.post("/api/setup/choose", dict(what="rom"))
    assert got["rom"]["ok"] and got["note"] == "Nothing was chosen"
    assert w.post("/api/setup/choose", dict(what="disk"), status=400)["error"]["code"] == "choice"

    def broken(what):
        raise OSError("no window")
    monkeypatch.setattr(choose, "ask", broken)
    assert "path instead" in w.post("/api/setup/choose", dict(what="rom"), status=400)["error"]["text"]
    assert b"Choose EmuHawk.exe" in w.get("/setup")


def movie_of(w, project, run):
    got = w.ask("GET", f"/api/projects/{project}/runs/{run}/movie")
    assert got[0] == 200 and got[2]["Content-Disposition"].endswith('.bk2"')
    return got[1]


def test_every_address(pretend, tmp_path):
    w = pretend
    listed = w.get("/api")
    assert listed["name"] == "kartsearch" and "GET /api/projects/<id>/compare" in listed["addresses"] and "POST /api/projects/<id>/check" in listed["addresses"]

    empty = w.get("/api/setup")
    assert not empty["ready"] and empty["missing"]
    assert w.post("/api/projects/mc1-mario-5/search", dict(want="run"), status=404)["error"]["code"] == "unknown-project"
    for page in ("/", "/setup", "/choose", "/first", "/improve", "/results"):
        assert b"<h1>" in w.get(page)
    set_up(w)
    assert w.done(w.post("/api/setup/sample", status=202))["result"]["verdict"]["verdict"] == "verified"
    assert w.get("/api/setup")["sample"]["verdict"] == "verified"
    choices = w.get("/api/choices")
    assert len(choices["maps"]) == 20 and len(choices["drivers"]) == 11

    made = w.post("/api/projects", dict(map="mc1", driver="mario", laps=5))
    assert made["id"] == "mc1-mario-5" and made["best"] is None and made["search"]["state"] == "stopped"
    assert w.post("/api/projects", dict(map="nowhere", driver="mario"), status=400)["error"]["code"] == "choice"
    assert w.post("/api/projects", dict(map="gv1", driver="mario"), status=400)["error"]["code"] == "choice"
    p = "/api/projects/mc1-mario-5"
    assert [x["id"] for x in w.get("/api/projects?limit=1")["items"]] == ["mc1-mario-5"]
    assert w.get("/api/projects?after=mc1-mario-5")["items"] == []
    assert w.get(p)["map_name"] == "Mario Circuit 1"
    assert w.get(f"{p}/runs")["items"] == [] and w.get(f"{p}/log")["items"] == []
    w.get(f"{p}/map.png", 404)

    # the search
    assert w.post(f"{p}/search", dict(want="pause"), status=409)["error"]["code"] == "not-running"
    assert w.post(f"{p}/search", dict(want="fly"), status=400)
    assert w.post(f"{p}/search", dict(want="run", share=3), status=400)["error"]["code"] == "share"
    w.post(f"{p}/search", dict(want="run", share=.6, minutes=3))
    s = w.until("mc1-mario-5", "running")
    assert s["want"] == "run" and s["minutes"] == 3 and s["job"]["why"] == "Family 1 climbs: every stretch (pretending)"
    other = w.post("/api/projects", dict(map="rr", driver="dkjr"))["id"]
    assert w.post(f"/api/projects/{other}/search", dict(want="run", minutes=3), status=409)["error"]["code"] == "busy"
    assert w.get(f"{p}/lines")["lines"] == [[[100, 200], [120, 205]]] and w.get(f"{p}/lines")["at"] == [100, 200]
    page = w.get("/projects/mc1-mario-5/improve")
    assert b"Search started at " in page and b"Time remaining" in page and b"60%" in page
    assert b"Line 1 climbs: every part (pretending)" in page and b"amil" not in page and b"tretch" not in page         # plain words on the page, the JSON keeps its names
    assert b'data-refresh="3"' in page and b'<noscript><meta http-equiv="refresh"' in page
    w.post(f"{p}/search", dict(want="pause"))
    w.until("mc1-mario-5", "paused")
    w.post(f"{p}/search", dict(want="run", share=.6, minutes=3))
    w.until("mc1-mario-5", "running")
    w.post(f"{p}/search", dict(want="stop"))
    w.until("mc1-mario-5", "stopped")
    assert b'value="0.6"' in w.get("/projects/mc1-mario-5/improve")             # the share of the last search stays
    w.post(f"{p}/search", dict(want="run", share=.07, minutes=3))
    died = w.until("mc1-mario-5", "died")
    assert "Boom" in died["output"]
    assert b"Boom" in w.get("/projects/mc1-mario-5/improve")

    # a run file
    slow, fast = a_run(700, seed=1), a_run(600, seed=2)
    first = w.post(f"{p}/runs", run_file(slow, tmp_path), status=202, Content_Type="application/json")
    assert first["run"] == slow.id
    j = w.done(first["job"])
    assert j["state"] == "done" and j["result"]["verdict"]["verdict"] == "verified"
    boundary = "xyzzy"
    part = f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="../../evil.json"\r\nContent-Type: application/json\r\n\r\n'.encode()
    body = part + run_file(fast, tmp_path) + f"\r\n--{boundary}--\r\n".encode()
    second = w.post(f"{p}/runs", body, status=202, Content_Type=f"multipart/form-data; boundary={boundary}")
    assert w.done(second["job"])["state"] == "done"
    listed = w.get(f"{p}/runs?limit=1")
    assert listed["total"] == 2 and listed["items"][0]["id"] == fast.id and listed["next"] == fast.id and listed["items"][0]["verified"]
    assert listed["items"][0]["time"] == times.total(600) and listed["items"][0]["source"] == "uploaded run file"
    assert [x["id"] for x in w.get(f"{p}/runs?after={fast.id}")["items"]] == [slow.id]
    one = w.get(f"{p}/runs/{fast.id}")
    assert one["check"]["notes"] == ["a note"] and one["has_way"] and one["verdict"] == "verified"
    assert w.get(p)["best"]["id"] == fast.id and w.get(p)["best_verified"]["id"] == fast.id
    assert json.loads(w.get(f"{p}/runs/{fast.id}/file"))["id"] == fast.id
    path = w.get(f"{p}/runs/{fast.id}/path")
    assert len(path["points"]) == 601 and path["points"][10][0] == 105 and path["columns"] == ["x", "y", "speed", "flags"]
    c = w.get(f"{p}/compare?a={fast.id}&b={slow.id}")
    assert c["laps"] == 5 and len(c["points"]) == 50 and len(c["tenths"]) == 10
    assert w.get(f"{p}/compare?a={fast.id}&b={'0' * 16}", 404)["error"]["code"] == "unknown-run"
    assert picture.read_png(w.get(f"{p}/map.png")).shape == (1024, 1024, 3)
    drawn = picture.read_png(w.get(f"{p}/picture.png"))
    assert (drawn == 255).all(2).sum() > 100            # the best run in white
    assert b"picture.png" in w.get("/projects/mc1-mario-5/improve")

    # judge again, watch, jobs
    assert w.done(w.post(f"{p}/runs/{fast.id}/check", status=202))["state"] == "done"
    assert w.done(w.post(f"{p}/runs/{fast.id}/watch", status=202))["state"] == "done"
    assert len(w.get("/api/jobs")["items"]) >= 4
    w.get("/api/jobs/abc123", 404)
    w.post("/api/jobs/abc123/cancel", status=404)

    # a movie: written by the tool, uploaded again
    data = movie_of(w, "mc1-mario-5", fast.id)
    words = movie.read(data).words
    assert len(words) == movie.BOOT + len(maps.way("mc1", "mario")) + RACE_GO + 603 + service.AFTER_FINISH
    third = w.post(f"{p}/runs", data, status=202, Content_Type="application/octet-stream")
    j = w.done(third["job"])
    assert j["state"] == "done" and j["result"]["run"] == fast.id and j["result"]["movie_frames"] == 600 and j["result"]["note"] is None, j
    FakeEmulator.shift = 3                  # now the movie's race goes differently from ours
    j = w.done(w.post(f"{p}/runs", data, status=202, Content_Type="application/octet-stream")["job"])
    assert "differently from the movie from frame 101" in j["result"]["note"]
    FakeEmulator.shift = 0

    # your own drive
    words = [maps.buttons(x) for x in a_run(580, seed=3).countdown + a_run(580, seed=3).buttons]
    FakeEmulator.drives = [[(x, 133 if i >= 163 + 579 else 128) for i, x in enumerate(words)], [(x, 128) for x in words]]
    j = w.done(w.post(f"{p}/drive", status=202))
    assert j["state"] == "done" and j["result"]["driven_frames"] == 580 and j["result"]["verdict"]["verdict"] == "verified", j
    j = w.done(w.post(f"{p}/drive", status=202))
    assert j["state"] == "error" and j["error"]["code"] == "not-finished"

    # an earlier run of another project: same map, a driver of the same kind
    luigi = w.post("/api/projects", dict(map="mc1", driver="luigi", laps=3))["id"]
    taken = w.post(f"/api/projects/{luigi}/runs", {"from": f"mc1-mario-5/{slow.id}"}, status=202)
    assert w.done(taken["job"])["state"] == "done"
    got = w.get(f"/api/projects/{luigi}/runs")["items"][0]
    assert got["source"] == "taken from the project mc1-mario-5" and got["id"] != slow.id and len(got["laps"]) == 3
    assert w.post(f"/api/projects/{other}/runs", {"from": f"mc1-mario-5/{slow.id}"}, status=400)["error"]["code"] == "other-race"

    # the pages with their forms
    for page in ("", "/first", "/improve", "/results", f"/runs/{fast.id}", f"/compare?a={fast.id}&b={slow.id}"):
        text = w.get("/projects/mc1-mario-5" + page)
        assert b"<h1>" in text and b'<main id="main"' in text and b'src="/static/kartsearch.js"' in text, page
        without_spark_positions = re.sub(rb' style="left:[^\"]+;top:[^\"]+"', b'', text)
        assert b'href="/static/kartsearch.css"' in text and b"style=" not in without_spark_positions and b"<style" not in text, page
    assert b"<h1>" in w.get("/") and w.get("/static/page.js") == b"// the owner's"
    assert w.ask("GET", "/static/kartsearch.css")[2]["Content-Type"] == "text/css"
    assert w.ask("GET", "/static/kartsearch.js")[2]["Content-Type"] == "text/javascript"
    assert b"MIT License" in w.get("/static/SHADCN-LICENSE.txt") and b"Copyright (c) 2023 shadcn" in w.get("/static/SHADCN-LICENSE.txt")
    status, font, headers = w.ask("GET", "/static/SourceSans3VF-Upright.woff2")
    assert status == 200 and headers["Content-Type"] == "font/woff2" and font.startswith(b"wOF2")
    assert b"SIL Open Font License" in w.get("/static/SOURCE-SANS-3-OFL.txt")


def test_plain_forms_work_without_javascript(pretend):
    w = pretend
    page = w.get("/setup").decode()
    token = re.search(r'name="token" value="([0-9a-f]+)"', page)[1]
    form = lambda path, **f: w.ask("POST", path, urlencode(dict(token=token, **f)).encode(), {"Content-Type": "application/x-www-form-urlencoded",
                                                                                              "Origin": f"http://127.0.0.1:{w.port}"}, key=False)
    status, _, headers = form("/api/setup", rom=str(w.rom), emulator=str(w.hawk), share=".5", next="/setup")
    assert status == 303 and headers["Location"] == "/setup"
    status, _, headers = form("/api/projects", map="mc1", driver="mario", laps="5", next="/projects/{id}/first")
    assert status == 303 and headers["Location"] == "/projects/mc1-mario-5/first"
    status, _, headers = form("/api/setup/sample", next="/setup")
    assert status == 303 and headers["Location"].startswith("/jobs/") and headers["Location"].endswith("?back=/setup")
    job_page = w.get(headers["Location"]).decode()
    assert "Sample job" in job_page and '<a href="/setup">Back</a>' in job_page
    status, _, headers = form("/api/projects/mc1-mario-5/search", want="run", share=".5", minutes="3", next="http://evil.example/")
    assert status == 303 and headers["Location"] == "/"
    status, text, headers = form("/api/projects/mc1-mario-5/search", want="run", share="nine", next="/")
    assert status == 400 and b"That did not work" in text and headers["Content-Type"].startswith("text/html")
    form("/api/projects/mc1-mario-5/search", want="stop")


def test_refusals(pretend, tmp_path):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p = "/api/projects/mc1-mario-5"
    code = lambda got: got["error"]["code"]

    for host in ("evil.example", f"127.0.0.1:{w.port + 1}", "127.0.0.1", f"[::1]:{w.port}"):
        status, got, _ = w.ask("GET", "/api/setup", headers={"Host": host})
        assert status == 403 and code(got) == "host", host
        assert w.ask("GET", "/", headers={"Host": host})[0] == 403
    assert w.ask("GET", "/api", headers={"Host": f"localhost:{w.port}"})[0] == 200
    for origin in ("http://evil.example", "null", f"https://127.0.0.1:{w.port}"):
        status, got, _ = w.ask("POST", f"{p}/search", dict(want="stop"), {"Origin": origin})
        assert status == 403 and code(got) == "origin"
        assert w.ask("GET", "/api", headers={"Origin": origin})[0] == 403
    for headers in ({}, {"X-Kartsearch": "2"}):
        status, got, _ = w.ask("POST", "/api/projects", dict(map="rr", driver="toad"), headers, key=False)
        assert status == 403 and code(got) == "token"
    status, got, _ = w.ask("POST", "/api/projects", b"token=abc&map=rr&driver=toad", {"Content-Type": "application/x-www-form-urlencoded"}, key=False)
    assert status == 403
    assert len(w.get("/api/projects")["items"]) == 1, "a refused request changed something"

    status, got, _ = w.ask("POST", "/api/projects", bytes(70_000), {"Content-Type": "application/json"})
    assert status == 413 and code(got) == "too-large"
    status, got, _ = w.ask("POST", f"{p}/runs", bytes(7 << 20), {"Content-Type": "application/octet-stream"})
    assert status == 413
    assert w.post(f"{p}/runs", bytes(200_000), status=413)["error"]["code"] == "too-large"
    assert w.ask("POST", "/api/projects", b"", {"Content-Length": "-1"})[0] == 411
    assert w.ask("POST", "/api/projects", b"", {"Transfer-Encoding": "chunked"})[0] == 411
    assert w.post("/api/projects", b"{not json", status=400, Content_Type="application/json")
    assert w.post("/api/projects", b"[1]", status=400, Content_Type="application/json")

    for path in ("/static/../secret.txt", "/static/..%2fsecret.txt", "/static/%2e%2e/secret.txt", "/static//secret.txt", "/static/..\\secret.txt",
                 "/static/", "/static/c:/windows/win.ini", "/../secret.txt", "/api/projects/..%2f..%2fx", "/api/projects/../setup", f"{p}/runs/..%2f..%2fproject"):
        status, got, _ = w.ask("GET", path)
        assert status == 404 and b"secret" not in (got if isinstance(got, bytes) else json.dumps(got).encode()), path
    assert w.ask("GET", "/nowhere")[0] == 404 and w.ask("GET", "/api/nowhere")[0] == 404
    assert w.ask("GET", "/api/setup/sample")[0] == 405 and w.ask("POST", "/api/choices")[0] == 405
    assert code(w.get(f"{p}/runs/{'0' * 16}", 404)) == "unknown-run"
    assert w.post(f"{p}/runs/{'0' * 16}/check", status=404)
    assert code(w.get("/api/projects/mc1-toad-5", 404)) == "unknown-project"
    assert w.get(f"{p}/runs?limit=0", 400) and w.get(f"{p}/runs?limit=abc", 400)
    assert w.get(f"{p}/runs?after={'1' * 16}", 404)

    # harmful and wrong files
    harmful = io.BytesIO()
    with zipfile.ZipFile(harmful, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Header.txt", "MovieVersion BizHawk v2.0.0\n")
        z.writestr("Input Log.txt", "x" * (20 << 20))
        z.writestr("../../escape.txt", "x")
    assert code(w.post(f"{p}/runs", harmful.getvalue(), status=400)) == "bad-movie"
    assert not (tmp_path / "escape.txt").exists()
    assert code(w.post(f"{p}/runs", b"PK\x03\x04 broken", status=400)) == "bad-movie"
    assert code(w.post(f"{p}/runs", b"hello", status=400)) == "bad-file"
    assert code(w.post(f"{p}/runs", b"", status=400)) == "no-file"
    d = json.loads(run_file(a_run(), tmp_path))
    bomb = dict(d, buttons=runs.packed(bytes(50 << 20)))
    assert code(w.post(f"{p}/runs", json.dumps(bomb).encode(), status=400)) == "bad-file"
    assert code(w.post(f"{p}/runs", run_file(a_run(driver="toad"), tmp_path), status=400)) == "other-race"
    assert w.get(f"{p}/runs")["total"] == 0

    # wrong setup
    bad = tmp_path / "europe.sfc"
    raw = bytearray(1 << 19)
    raw[0xFFC0:0xFFD0], raw[0xFFD9] = b"SUPER MARIO KART", 2
    bad.write_bytes(raw)
    got = w.post("/api/setup", dict(rom=str(bad)), status=400)["error"]
    assert "European" in got["text"]
    for wrong in (str(tmp_path / "nothing.sfc"), str(tmp_path / "game.zip"), str(tmp_path / "secret.txt")):
        assert code(w.post("/api/setup", dict(rom=wrong), status=400)) == "rom"
    assert code(w.post("/api/setup", dict(emulator=str(tmp_path)), status=400)) == "emulator"
    assert w.get("/api/setup")["rom"]["path"] == str(w.rom.resolve())


def test_a_rom_with_a_copier_header_gets_a_clean_copy(pretend, tmp_path):
    w = pretend
    headered = tmp_path / "with-header.smc"
    headered.write_bytes(bytes(512) + w.rom.read_bytes())
    got = w.post("/api/setup", dict(rom=str(headered), emulator=str(w.hawk)))
    assert got["rom"]["ok"] and "copier header" in got["note"]
    clean = Path(got["rom"]["path"])
    assert clean.parent == w.tool.data / "rom" and clean.read_bytes() == w.rom.read_bytes() and headered.stat().st_size == w.rom.stat().st_size + 512


def test_one_emulator_job_at_a_time_and_cancel(pretend, tmp_path):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p = "/api/projects/mc1-mario-5"
    FakeEmulator.hold = threading.Event()
    got = w.post(f"{p}/runs", run_file(a_run(), tmp_path), status=202)
    assert w.post("/api/setup/sample", status=409)["error"]["code"] == "busy"
    assert w.post(f"{p}/drive", status=409)["error"]["code"] == "busy"
    second = w.post(f"{p}/runs", run_file(a_run(500), tmp_path))            # kept, judged later
    assert second["job"] is None and "not judged yet" in second["note"]
    assert b"busy" in w.get("/projects/mc1-mario-5/first")
    FakeEmulator.hold.set()
    assert w.done(got["job"])["state"] == "done"
    FakeEmulator.hold = threading.Event()
    job = w.post("/api/setup/sample", status=202)
    assert w.post(f"/api/jobs/{job['id']}/cancel")["id"] == job["id"]
    assert w.done(job)["state"] == "cancelled"
    FakeEmulator.hold = None


def test_refused_and_unjudged_runs_stay_apart_from_the_search(pretend, tmp_path):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p, folder = "/api/projects/mc1-mario-5", w.tool.data / "projects" / "mc1-mario-5"
    lie = json.loads(run_file(a_run(600, first=1 | ITEM), tmp_path))
    lie.update(verified=True, time="0\"01", checks=[dict(way="power-on", equal=True)])
    for body, verdict in ((json.dumps(lie).encode(), "refused"), (run_file(a_run(650, first=129, seed=1), tmp_path), "trouble")):
        got = w.done(w.post(f"{p}/runs", body, status=202)["job"])
        assert got["result"]["verdict"]["verdict"] == verdict and got["result"]["verdict"]["reason"]
    listed = w.get(f"{p}/runs")["items"]
    assert [x["place"] for x in listed] == ["uploads", "uploads"] and not any(x["verified"] for x in listed)
    assert [x["verdict"] for x in listed] == ["refused", None] or [x["verdict"] for x in listed] == [None, "refused"]        # trouble says nothing about a run
    assert [x["reason"] for x in listed if x["verdict"] == "refused"] == ["the pretend judge says no"]
    assert not list((folder / "runs").glob("*.json")) and w.get(p)["best"] is None
    text = w.get("/projects/mc1-mario-5/results")
    assert b">Refused</span>" in text and b">Not judged</span>" in text and b"Judge" in text


def test_a_new_judge_voids_old_verdicts(pretend, tmp_path, monkeypatch):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p = "/api/projects/mc1-mario-5"
    good, bad = a_run(600, seed=1), a_run(550, first=1 | ITEM, seed=2)
    for run in (good, bad):
        w.done(w.post(f"{p}/runs", run_file(run, tmp_path), status=202)["job"])
    project = store.Project(w.tool.data / "projects" / "mc1-mario-5")
    assert project.refused(bad.id) and {x["id"]: x["verdict"] for x in w.get(f"{p}/runs")["items"]} == {good.id: "verified", bad.id: "refused"}

    real = store.judge_version()
    monkeypatch.setattr(store, "judge_version", lambda: real + "new")           # the judge's files have changed
    assert not project.refused(bad.id) and project.said(bad.id) == "refused"
    listed = {x["id"]: x for x in w.get(f"{p}/runs")["items"]}
    assert [listed[i]["verdict"] for i in (good.id, bad.id)] == [None, None] and listed[bad.id]["old_verdict"] == "refused" and listed[good.id]["old_verdict"] == "verified"
    assert b"older version of the judge" in w.get("/projects/mc1-mario-5/results") and w.get(p)["best_verified"] is None
    # judged again, now by the new judge; a run that the search had in runs/ stays there also when refused
    w.done(w.post(f"{p}/runs/{bad.id}/check", status=202))
    assert project.refused(bad.id)
    w.done(w.post(f"{p}/runs/{good.id}/check", status=202))
    assert w.get(p)["best_verified"]["id"] == good.id
    project.add(bad)                                                            # as the search does
    w.done(w.post(f"{p}/runs/{bad.id}/check", status=202))
    assert [store.run_id(f) for f in project.files()] == [bad.id, good.id] and w.get(p)["best"]["id"] == good.id


def test_judge_all_goes_on_after_a_refusal_and_can_be_cancelled(pretend, tmp_path):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p, project = "/api/projects/mc1-mario-5", store.Project(w.tool.data / "projects" / "mc1-mario-5")
    good, bad, more = a_run(600, seed=1), a_run(550, first=1 | ITEM, seed=2), a_run(580, seed=3)
    project.add(good)                                   # as the search does: not judged
    project.add(more)
    project.hold(bad)                                   # as an upload while the emulator was busy
    assert b"Judge all that are not judged (3)" in w.get("/projects/mc1-mario-5/results")
    FakeEmulator.hold = threading.Event()
    job = w.post(f"{p}/check", status=202)
    assert job["kind"] == "check-all" and w.post(f"{p}/check", status=409)["error"]["code"] == "busy"
    w.post(f"/api/jobs/{job['id']}/cancel")
    assert w.done(job)["state"] == "cancelled" and w.get(f"{p}/runs")["total"] == 3
    FakeEmulator.hold = None
    done = w.done(w.post(f"{p}/check", status=202))
    assert done["state"] == "done" and done["result"]["refused"] == 1 and done["result"]["total"] == done["result"]["verified"] + 1, done
    assert {x["id"]: x["verdict"] for x in w.get(f"{p}/runs")["items"]} == {good.id: "verified", more.id: "verified", bad.id: "refused"}
    assert b"Judge all" not in w.get("/projects/mc1-mario-5/results") and b"verified" in w.get(f"/jobs/{done['id']}")
    assert w.post(f"{p}/check", status=409)["error"]["code"] == "nothing"


# A server with a search that does nothing but ask what the user wants, through the real talk of a search (no card). The server only waits to be killed.
LONE_SEARCH = '''
import sys, time
from pathlib import Path
from kartsearch.core import store
from kartsearch.search.talk import Stopped, Talk
talk = Talk(store.Project(Path(sys.argv[1])), int(sys.argv[2]))
talk.begin()
try:
    while True:
        talk.share(); time.sleep(.05)
except Stopped as why:
    talk.finish(str(why))
'''
LONE_SERVER = '''
import os, sys, time
from pathlib import Path
from kartsearch.app.jobs import Searches
from kartsearch.core import store
data = Path(sys.argv[1])
project = store.Project(data / "projects" / "mc1-mario-5")
project.ask(want="run", share=.5, minutes=3)
searches = Searches(data, command=lambda folder: [sys.executable, sys.argv[2], str(folder), str(os.getpid())])
searches.start(project)
while True:
    time.sleep(1)
'''


def test_the_search_ends_when_the_server_is_killed(data):
    from kartsearch.platform import Parent
    project = store.Project.make("mc1", "mario", 5)
    (data / "search.py").write_text(LONE_SEARCH, encoding="utf-8")
    (data / "server.py").write_text(LONE_SERVER, encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]), KARTSEARCH_DATA=str(data))
    server = subprocess.Popen([sys.executable, str(data / "server.py"), str(data), str(data / "search.py")], env=env)
    try:
        until = time.time() + 30
        while project.status().get("state") != "running":
            assert time.time() < until and server.poll() is None, project.status()
            time.sleep(.1)
        search = Parent(project.status()["pid"])
        assert search.alive()
        server.kill()                                   # no chance to tidy up, as when its process is ended by force
        server.wait(10)
        until = time.time() + 15
        while search.alive():
            assert time.time() < until, "the search outlives its server"
            time.sleep(.1)
    finally:
        server.kill()
        project.ask(want="stop")
    assert project.status()["state"] == "stopped" and project.status()["why"] == "The program that started the search has ended"
    command = Searches(data).command(project.folder)    # and this is how the app itself names the program to watch
    assert command[command.index("--parent") + 1] == str(os.getpid())


def test_drivers_that_the_engine_cannot_search_yet(pretend, tmp_path, monkeypatch):
    from kartsearch.engine import known
    w = pretend
    set_up(w)
    monkeypatch.setattr(known, "DRIVERS", {"toad": "our copy of the rules does not know this kart yet"})      # as long as a driver was not solved
    drivers = {d["key"]: d for d in w.get("/api/choices")["drivers"]}
    assert not drivers["toad"]["search"] and drivers["toad"]["search_state"] == "search not possible yet" and "Toad" in drivers["toad"]["search_refusal"]
    assert drivers["mario"]["search"] and drivers["mario"]["search_refusal"] is None
    assert b"search not possible yet" in w.get("/choose")
    w.post("/api/projects", dict(map="mc1", driver="toad"))
    p = "/api/projects/mc1-toad-5"
    got = w.post(f"{p}/search", dict(want="run", minutes=3), status=409)["error"]
    assert got["code"] == "not-possible" and got["text"] == w.get(p)["search_refusal"]
    for page in ("improve", "first"):
        text = w.get(f"/projects/mc1-toad-5/{page}")
        assert b"No search with Toad yet" in text and b"Start the search" not in text
    monkeypatch.delitem(known.DRIVERS, "toad")                  # the engine has learnt it: everything opens by itself
    assert {d["key"]: d["search"] for d in w.get("/api/choices")["drivers"]}["toad"] and w.get(p)["search_refusal"] is None
    assert b"Start the search" in w.get("/projects/mc1-toad-5/improve")


def test_a_map_that_the_engine_cannot_search_yet(pretend, monkeypatch):
    from kartsearch.engine import known
    w = pretend
    set_up(w)
    monkeypatch.setattr(known, "MAPS", {"dp1": "our copy of the rules finds no way round it"})
    listed = {m["key"]: m for m in w.get("/api/choices")["maps"]}
    assert not listed["dp1"]["search"] and "Donut Plains 1" in listed["dp1"]["search_refusal"] and listed["mc1"]["search"] and listed["mc1"]["search_refusal"] is None
    text = w.get("/choose")
    assert b"search not possible yet" in text and b"No search on Donut Plains 1 yet" in text
    w.post("/api/projects", dict(map="dp1", driver="mario"))                    # driving, judging and watching stay open
    p = "/api/projects/dp1-mario-5"
    assert w.post(f"{p}/search", dict(want="run", minutes=3), status=409)["error"]["code"] == "not-possible"
    for page in ("improve", "first"):
        text = w.get(f"/projects/dp1-mario-5/{page}")
        assert b"No search on Donut Plains 1 yet" in text and b"Start the search" not in text


def queue_ends(w, patience=90):
    until = time.time() + patience
    while time.time() < until:
        q = w.get("/api/queue")
        if not q["on"]:
            return q
        time.sleep(.05)
    raise AssertionError(f"the queue does not end: {w.get('/api/queue')}")


def item_is(w, item, state, patience=90):
    until = time.time() + patience
    while time.time() < until:
        got = {i["id"]: i for i in w.get("/api/queue")["items"]}[item]
        if got["state"] == state:
            return got
        time.sleep(.05)
    raise AssertionError(f"the entry stays {got}: {w.get('/api/queue')}")


def four_projects(w):
    set_up(w)
    w.tool.queue.look = .05
    for driver in ("mario", "luigi", "toad"):
        w.post("/api/projects", dict(map="mc1", driver=driver))
    return lambda driver, minutes, share=.4: w.post("/api/queue/items", dict(project=f"mc1-{driver}-5", minutes=minutes, share=share))["item"]


def test_the_queue_works_through_and_goes_on_after_a_failure(pretend):
    w = pretend
    add = four_projects(w)
    assert w.post("/api/queue", dict(want="start"), status=409)["error"]["code"] == "nothing"
    assert w.post("/api/queue/items", dict(project="mc1-mario-5"), status=400)["error"]["code"] == "choice"        # never without a time limit
    first, broken, last = add("mario", .02), add("luigi", .5, .07), add("toad", .02)                               # share .07: the pretend search crashes
    assert w.post("/api/queue", dict(want="start"))["on"]
    q = queue_ends(w)
    got = {i["id"]: i for i in q["items"]}
    assert [got[i]["state"] for i in (first, broken, last)] == ["done", "failed", "done"] and q["message"] == "The queue is done.", q
    assert "Boom" in got[broken]["text"] and got[first]["used"] >= .015
    assert b"Boom" in w.get("/queue") and w.get("/api/projects/mc1-mario-5")["search"]["minutes"] == .02         # the same way as the button, with its limits


def test_the_queue_can_be_skipped_stopped_and_waits_after_a_restart(pretend, monkeypatch):
    from kartsearch.app.queue import Queue
    from kartsearch.engine import known
    w = pretend
    add = four_projects(w)
    a, b = add("mario", 5), add("luigi", 5)
    w.post("/api/queue", dict(want="start"))
    item_is(w, a, "running")
    w.until("mc1-mario-5", "running")
    w.post(f"/api/queue/items/{a}", dict(want="skip"))
    assert item_is(w, a, "skipped")["text"] == "You skipped it"
    item_is(w, b, "running")
    w.until("mc1-luigi-5", "running")
    time.sleep(.3)
    assert not w.post("/api/queue", dict(want="stop"))["on"]
    w.until("mc1-luigi-5", "stopped")
    assert item_is(w, b, "waiting")["used"] > 0                                     # what it has used is not given again

    again = Queue(w.tool)                                                           # as after a restart of the tool
    assert not again.on and [i["state"] for i in again.items] == ["skipped", "waiting"]

    w.post("/api/queue", dict(want="start"))                                        # Stop on the project's page ends the queue's work too
    item_is(w, b, "running")
    w.until("mc1-luigi-5", "running")
    w.post("/api/projects/mc1-luigi-5/search", dict(want="stop"))
    q = queue_ends(w)
    assert "You stopped the search" in q["message"] and item_is(w, b, "stopped")
    while w.tool.searches.running():                                               # its program is just ending
        time.sleep(.05)

    w.post("/api/projects/mc1-mario-5/search", dict(want="run", minutes=3))         # somebody's own search: the queue waits for it
    w.until("mc1-mario-5", "running")
    c = add("toad", .02)
    assert "waits until the other search" in w.post("/api/queue", dict(want="start"))["message"]
    assert item_is(w, c, "waiting") and w.get("/api/projects/mc1-mario-5")["search"]["minutes"] == 3              # and leaves it alone
    w.post("/api/projects/mc1-mario-5/search", dict(want="stop"))
    item_is(w, c, "done")
    queue_ends(w)                                                                  # still working until it has looked once more: an entry added before that starts at once

    monkeypatch.setattr(known, "DRIVERS", {"toad": "not yet"})                      # a rule of the button holds for the queue too
    d = add("toad", .02)
    w.post("/api/queue", dict(want="start"))
    queue_ends(w)
    assert "not yet" in item_is(w, d, "failed")["text"]
    w.post(f"/api/queue/items/{d}", dict(want="remove"))
    assert d not in [i["id"] for i in w.get("/api/queue")["items"]]
    assert w.post("/api/queue/items/abc123", dict(want="skip"), status=404)["error"]["code"] == "unknown-item"


def test_the_queue_stopped_and_started_within_a_second_goes_on(pretend):
    w = pretend
    a = four_projects(w)("mario", 5)
    project = store.Project(w.tool.data / "projects" / "mc1-mario-5")
    w.post("/api/queue", dict(want="start"))
    item_is(w, a, "running")
    w.until(project.id, "running")
    w.post("/api/queue", dict(want="stop"))
    w.until(project.id, "stopped")
    while w.tool.searches.running():
        time.sleep(.05)
    # as if the search that was stopped had begun a moment ago: its status still says "Stopped by the user" while the next one comes up
    store.write(project.folder / "status.json", project.status() | dict(began=time.time(), at=time.time()))
    used, again = w.tool.queue.items[0]["used"], time.time()
    w.post("/api/queue", dict(want="start"))
    w.until(project.id, "running")
    time.sleep(.3)                                                                  # several looks of the queue
    q = w.get("/api/queue")
    assert q["on"] and q["items"][0]["state"] == "running", q
    assert w.tool.queue.items[0]["used"] <= used + (time.time() - again) / 60          # the old search is not counted a second time
    w.post("/api/queue", dict(want="stop"))


def test_start_right_after_stop_starts_a_search_again(pretend):
    w = pretend
    four_projects(w)
    search = "/api/projects/mc1-mario-5/search"
    w.post(search, dict(want="run", share=.11))
    w.until("mc1-mario-5", "running")
    assert w.post(search, dict(want="stop"))["state"] == "stopping"
    time.sleep(.3)                                                                  # it has seen the stop
    w.post(search, dict(want="run", share=.4))
    w.until("mc1-mario-5", "running")
    time.sleep(2)                                                                   # longer than the old one takes to end
    assert w.get("/api/projects/mc1-mario-5")["search"]["state"] == "running"


def test_a_finish_while_carried_is_no_difference(pretend, tmp_path, monkeypatch):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    monkeypatch.setattr(FakeJudge, "carried", True)                                  # the game counts 581 frames for 580 driven ones
    p, run = "/api/projects/mc1-mario-5", a_run(580, seed=3)
    w.done(w.post(f"{p}/runs", run_file(run, tmp_path), status=202)["job"])
    kept = w.get(f"{p}/runs/{run.id}")
    assert kept["frames"] == 581 and kept["time"] == times.total(581)
    j = w.done(w.post(f"{p}/runs", movie_of(w, "mc1-mario-5", run.id), status=202, Content_Type="application/octet-stream")["job"])
    assert j["state"] == "done" and j["result"]["movie_frames"] == 580 and j["result"]["note"] is None, j
    assert j["result"]["run"] == run.id and w.get(f"{p}/runs")["total"] == 1       # and it is known as the same race
    words = [maps.buttons(x) for x in run.countdown + run.buttons]
    FakeEmulator.drives = [[(x, 133 if i >= 163 + 579 else 128) for i, x in enumerate(words)]]
    j = w.done(w.post(f"{p}/drive", status=202))
    assert j["state"] == "done" and j["result"]["driven_frames"] == 580 and j["result"]["note"] is None, j
    assert b"(581 frames)" in w.get(f"/jobs/{j['id']}")


def test_the_four_kinds_of_drivers_get_the_same(pretend, tmp_path):
    w = pretend
    set_up(w)
    got = w.post("/api/drivers", dict(map="mc1", minutes=.5, share=.4))
    assert got["id"] == "mc1/5" and [r["kind"] for r in got["rows"]] == ["heavy", "even", "quick", "light"] and all(r["queue"] == "waiting" for r in got["rows"])
    w.post("/api/drivers", dict(map="mc1", minutes=.5, share=.4))
    items = w.get("/api/queue")["items"]
    assert len(items) == 4 and {(i["minutes"], i["share"]) for i in items} == {(.5, .4)} and not w.get("/api/queue")["on"]
    run = a_run(600, driver="dkjr", seed=1)
    w.done(w.post("/api/projects/mc1-dkjr-5/runs", run_file(run, tmp_path), status=202)["job"])
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    w.done(w.post("/api/projects/mc1-mario-5/runs", run_file(a_run(660, seed=2), tmp_path), status=202)["job"])
    rows = {r["driver"]: r for r in w.get("/api/drivers?map=mc1&laps=5")["rows"]}
    assert rows["dkjr"]["behind_frames"] == 0 and rows["mario"]["behind_frames"] == 60 and rows["princess"]["best"] is None
    page = w.get("/drivers/mc1/5")
    assert b"One attempt each does not decide small differences" in page and b"Start the queue" in page and b"1.00 s (60 frames) behind" in page
    assert b"Best verified time" in page
    assert b"Put the four into the queue" in w.get("/drivers") and w.get("/drivers?map=mc1&laps=5")
    assert w.post("/api/drivers", dict(map="mc1"), status=400)["error"]["code"] == "choice"


def test_time_left_puts_the_fastest_tenths_together(pretend, monkeypatch):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p, project = "/api/projects/mc1-mario-5", store.Project(w.tool.data / "projects" / "mc1-mario-5")
    assert w.get(f"{p}/potential")["runs"] == 0 and b"No run of this project has been verified" in w.get("/projects/mc1-mario-5/left")

    def way(half1, half2):          # a straight way of 1000 pixels a lap: so many frames for the first half of each lap and for the second
        rows = []
        for n in range(5 * (half1 + half2) + 4):
            lap, r = divmod(n, half1 + half2)
            d = 1000 * lap + (500 * r / half1 if r <= half1 else 500 + 500 * (r - half1) / half2)
            rows.append((n, int((100 + d) * 65536), 500 << 16, 128, 0, 100, 0, 0))
        return np.array(rows, "i8")

    early, late = a_run(1000, seed=1), a_run(1050, seed=2)              # one is fast in the first half of a lap, one in the second
    ways = {early.id: way(80, 120), late.id: way(130, 80)}
    monkeypatch.setattr(FakeJudge, "trace", lambda self, run: ways[run.id])
    for n, (run, lap) in enumerate(((early, 200), (late, 210))):
        project.add(run)
        store.write(project.folder / "verdicts" / f"{run.id}.json", dict(verdict="verified", judge=store.judge_version(), crossings=[lap * (i + 1) for i in range(5)]))
        if n == 0:
            assert "at least two" in w.get(f"{p}/potential")["text"]
    got = w.get(f"{p}/potential")
    assert got["runs"] == 2 and got["best"]["id"] == early.id and abs(got["less_frames"] - 200) < 3, got                    # 40 frames a lap
    assert len(got["places"]) == 10 and all(x["tenth"] > 5 and abs(x["lost_frames"] - 8) < 1 and x["fastest_run"] == late.id for x in got["places"])
    assert got["ideal_time"] == times.total(ceil(got["ideal_frames"]))
    page = w.get("/projects/mc1-mario-5/left")
    assert b"It is no promise" in page and b"Where the best run loses most" in page


def test_maps_that_are_closed_or_not_confirmed_and_what_the_check_found(pretend, monkeypatch):
    from kartsearch.engine import known
    w = pretend
    set_up(w)
    listed = {m["key"]: m for m in w.get("/api/choices")["maps"]}
    assert listed["mc1"]["judge"] and listed["rr"]["judge"] and not listed["dp1"]["judge"] and listed["dp1"]["open"] and not listed["mc2"]["open"]
    monkeypatch.setattr(known, "MAPS", {"mc2": "a jump ramp"})
    text = w.get("/choose")
    assert b"races cannot be confirmed there yet" in text and b"The judge can confirm races on Mario Circuit 1 and Rainbow Road" in text
    assert b"No search on Mario Circuit 2 yet" not in text and b"can still be" in text
    store.write(w.tool.data / "maps" / "dp1.json", dict(format=1, map="dp1", driver="mario", equal=True, frames=900, made="today"))
    assert b"drove the same in 900 frames" in w.get("/choose")
    w.post("/api/projects", dict(map="dp1", driver="mario"))
    assert b"cannot confirm races on this map yet" in w.get("/projects/dp1-mario-5") and not w.get("/api/projects/dp1-mario-5")["judge_can_confirm"]

    project = store.Project(w.tool.data / "projects" / "dp1-mario-5")
    project.log("first run", "Family 1 begins with a run")
    page = w.get("/projects/dp1-mario-5/improve")
    assert b"Line 1 begins with a run" in page and b"Family" not in page


def test_the_queue_understands_what_the_real_talk_of_a_search_says(pretend):
    w = pretend                                     # the queue tells "done" from "stopped by the user" by the words of search/talk.py
    add = four_projects(w)
    (w.tmp / "talk.py").write_text(LONE_SEARCH, encoding="utf-8")
    w.tool.searches.command = lambda folder: [sys.executable, str(w.tmp / "talk.py"), str(folder), str(os.getpid())]
    first, second = add("mario", .03), add("luigi", 5)
    w.post("/api/queue", dict(want="start"))
    assert item_is(w, first, "done")["used"] >= .02
    item_is(w, second, "running")
    w.until("mc1-luigi-5", "running")
    w.post("/api/projects/mc1-luigi-5/search", dict(want="stop"))
    assert item_is(w, second, "stopped") and "You stopped the search" in queue_ends(w)["message"]


def test_the_places_where_a_shortcut_might_be(pretend):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p, project = "/api/projects/mc1-mario-5", store.Project(w.tool.data / "projects" / "mc1-mario-5")
    assert w.get(f"{p}/shortcuts") == dict(looked=False, places=[]) and b"Places where a shortcut might be" not in w.get("/projects/mc1-mario-5/improve")
    at = dict(at=[100, 200], to=[140, 200], pixels=40, saves=300, frames=72.0, nothing=8, possible=True)
    store.write(project.folder / "shortcuts.json", [at, dict(at, possible=False), dict(at, said="not found", won=0.0, searches=3, seconds=20.5),
                                                    dict(at, said="worked", won=60.0, searches=2, seconds=11.0, **{"with": "0123456789abcdef"}), dict(at, said="slower")])
    got = w.get(f"{p}/shortcuts")
    assert got["looked"] and len(got["places"]) == 5 and got["places"][3]["with"] == "0123456789abcdef"
    page = w.get("/projects/mc1-mario-5/improve")
    for words in (b"not tried yet", b"farther than a hop reaches", b"does not mean that there is none", b"1.00 s (60 frames) won in that lap", b"it is slower", b"3 pairs, 20.5 s of the card"):
        assert words in page, words
    assert b"impossible" not in page and b"/projects/mc1-mario-5/runs/0123456789abcdef" in page
    store.write(project.folder / "shortcuts.json", [])
    assert b"lists none on this map" in w.get("/projects/mc1-mario-5/improve")


def test_compare_follows_the_place_not_the_frame():
    way = lambda speed: np.array([[4 * (100 + min(i * speed, 800)), 400, 0, 0] for i in range(int(800 / speed) + 1)])
    a, b = way(2.0), way(1.6)
    got = compare(a, [200, 400], b, [250, 500])
    assert got["total"] == 100 and got["laps"] == 2
    half = [x for x in got["points"] if x["lap"] == 1 and x["tenth"] == 5][0]
    assert abs(half["frame"] - 100) < 1 and abs(half["gap"] - 25) < 1.5          # 100 frames of A are 125 of B
    assert abs(sum(t["change"] for t in got["tenths"]) - 100) < .01


def test_a_second_start_finds_the_first(pretend):
    w = pretend
    assert web.ours(w.port, w.tool.data) and not web.ours(w.port, w.tool.data / "other")
    server, url = web.listen(w.tool, w.port)
    assert server is None and url == f"http://127.0.0.1:{w.port}/"
    import socket
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        server, url = web.listen(w.tool, port, 5)
        assert server and server.server_address[1] != port
        server.server_close()


def test_search_startup_recovery_and_conflict_details(pretend):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    other = w.post("/api/projects", dict(map="rr", driver="dkjr"))["id"]
    p = "/api/projects/mc1-mario-5"

    # initially stopped with no saved session -> can_resume is False
    s0 = w.get(p)["search"]
    assert s0["state"] == "stopped" and s0["startup"] is None and s0["remaining_seconds"] is None and s0["can_resume"] is False

    # start search with a limit
    started = w.post(f"{p}/search", dict(want="run", share=.5, minutes=3))
    assert started["state"] == "starting" and started["startup"]["phase"] == "launching"
    running = w.until("mc1-mario-5", "running")
    assert running["startup"] is None and running["remaining_seconds"] is not None and 0 < running["remaining_seconds"] <= 180
    view = w.get("/projects/mc1-mario-5/improve")
    assert b"Time remaining" in view and b"Pause search" in view and b"Total drives tried" in view and b"600 drives this session" in view

    # resource conflict includes recovery metadata and active_project
    err = w.post(f"/api/projects/{other}/search", dict(want="run", minutes=3), status=409)["error"]
    assert err["code"] == "busy" and err["resource"] == "card" and err["recovery"] == "view-search" and err["active_project"] == "mc1-mario-5"
    token = re.search(rb'name="token" value="([0-9a-f]+)"', view)[1].decode()
    status, html, _ = w.ask("POST", f"/api/projects/{other}/search", urlencode(dict(token=token, want="run")).encode(),
                            {"Content-Type": "application/x-www-form-urlencoded"}, key=False)
    assert status == 409 and b'<a href="/projects/mc1-mario-5/improve">View active search</a>' in html

    # stop and save progress -> can_resume becomes True
    w.post(f"{p}/search", dict(want="stop"))
    w.until("mc1-mario-5", "stopped")
    store.write(w.tool.data / "projects" / "mc1-mario-5" / "search.json", dict(families=[dict(id=1)], jobs=2))
    assert w.get(p)["search"]["can_resume"] is True
    assert b"Resume search" in w.get("/projects/mc1-mario-5/improve")

    # emulator busy conflict includes active_job, active_kind, active_project, recovery
    FakeEmulator.hold = threading.Event()
    job = w.post(f"{p}/drive", status=202)
    err = w.post("/api/setup/sample", status=409)["error"]
    assert err["code"] == "busy" and err["resource"] == "emulator" and err["recovery"] == "view-job"
    assert err["active_job"] == job["id"] and err["active_kind"] == "drive" and err["active_project"] == "mc1-mario-5"
    FakeEmulator.hold.set()
    w.done(job)
    FakeEmulator.hold = None


def test_judge_outcomes_keep_valid_verdict_on_trouble(pretend, tmp_path, monkeypatch):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p = "/api/projects/mc1-mario-5"
    good = a_run(600, seed=1)
    first = w.done(w.post(f"{p}/runs", run_file(good, tmp_path), status=202)["job"])
    assert first["result"]["verdict"]["verdict"] == "verified"

    summary = w.get(f"{p}/runs")["items"][0]
    assert summary["verdict"] == "verified" and summary["last_attempt"]["outcome"] == "verified"

    # simulate a subsequent trouble verdict on the same run
    orig_check = FakeJudge.check

    def fail_with_trouble(self, run, picture=None):
        return dict(verdict="trouble", reason="emulator closed unexpectedly", frame=42, kind="timeout", judge=store.judge_version())

    monkeypatch.setattr(FakeJudge, "check", fail_with_trouble)
    trouble = w.done(w.post(f"{p}/runs/{good.id}/check", status=202))
    assert trouble["result"]["verdict"]["verdict"] == "trouble"

    # valid verdict stays intact while last_attempt surfaces the trouble outcome
    after = w.get(f"{p}/runs")["items"][0]
    assert after["verdict"] == "verified" and after["verified"] is True
    assert after["last_attempt"]["outcome"] == "trouble"
    assert after["last_attempt"]["reason"] == "emulator closed unexpectedly"
    assert after["last_attempt"]["frame"] == 42
    assert b"Latest check interrupted" in w.get("/projects/mc1-mario-5/results")
    detail = w.get(f"/projects/mc1-mario-5/runs/{good.id}")
    assert b"verified by the game" in detail and b"Latest judging attempt" in detail and b"First relevant frame 42" in detail
    monkeypatch.setattr(FakeJudge, "check", orig_check)


def test_runs_picker_search_and_comparability(pretend, tmp_path):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p = "/api/projects/mc1-mario-5"
    project = store.Project(w.tool.data / "projects" / "mc1-mario-5")

    verified = a_run(600, seed=1)
    w.done(w.post(f"{p}/runs", run_file(verified, tmp_path), status=202)["job"])

    # unjudged run with no path -> estimated time, not comparable
    est_no_way = runs.Run("mc1", "mario", 5, runs.STANDARD, bytes([1]) * 653, [130.0 * (i + 1) for i in range(5)], source="manual-search")
    project.add(est_no_way)

    # unjudged run with a saved path -> estimated time, comparable
    est_with_way = runs.Run("mc1", "mario", 5, runs.STANDARD, bytes([1, 5]) * 320 + bytes([1]), [128.0 * (i + 1) for i in range(5)], source="custom-line")
    project.add(est_with_way)
    project.put_path(est_with_way.id, np.zeros((10, 4), dtype="<u2"))

    # run missing lap crossings -> not comparable
    no_laps = runs.Run("mc1", "mario", 5, runs.STANDARD, bytes([1]) * 100, [], source="incomplete-run")
    project.hold(no_laps)

    got = w.get(f"{p}/runs/picker")
    assert got["total"] == 4
    by_id = {x["id"]: x for x in got["items"]}

    assert by_id[verified.id]["comparable"] is True and by_id[verified.id]["time_kind"] == "verified" and by_id[verified.id]["not_comparable_reason"] is None
    assert by_id[est_no_way.id]["comparable"] is False and by_id[est_no_way.id]["time_kind"] == "estimated" and "no saved path" in by_id[est_no_way.id]["not_comparable_reason"]
    assert by_id[est_with_way.id]["comparable"] is True and by_id[est_with_way.id]["time_kind"] == "estimated"
    assert by_id[no_laps.id]["comparable"] is False and by_id[no_laps.id]["time_kind"] is None and "lap crossings" in by_id[no_laps.id]["not_comparable_reason"]

    ready = w.get(f"{p}/runs/picker?ready_only=1")
    assert {x["id"] for x in ready["items"]} == {verified.id, est_with_way.id}

    filtered = w.get(f"{p}/runs/picker?q=custom-line")
    assert [x["id"] for x in filtered["items"]] == [est_with_way.id]
    picker = "/projects/mc1-mario-5/compare/pick"
    choices = w.get(picker)
    assert b"verified time" in choices and b"estimated time" in choices and b"missing lap crossings" in choices
    narrowed = w.get(f"{picker}?a={verified.id}&q=custom-line")
    assert b"Choose the comparison run" in narrowed and b"Use as comparison run" in narrowed and b"manual-search" not in narrowed
    assert f'/projects/mc1-mario-5/compare?a={verified.id}&amp;b={est_with_way.id}'.encode() in w.get(
        f"{picker}?a={verified.id}&b={est_with_way.id}")

    best_verified = w.get(p)["best_verified"]
    clock = best_verified["time"].replace("'", "′").replace('"', "″")
    assert b"1 matching run" in w.get(f"{picker}?{urlencode(dict(q=clock))}")
    results = w.get("/projects/mc1-mario-5/results")
    assert clock.encode() in results and b'class="numeric"' in results

    baseline = dict(best_verified=dict(best_verified, exact=best_verified["exact"] + 10))
    store.write(project.folder / "status.json", dict(state="stopped", baseline=baseline, best_verified=best_verified))
    improve = w.get("/projects/mc1-mario-5/improve")
    assert b"0.166 s faster this search" in improve
    assert improve.index(b"Best verified time") < improve.index(b"Search status")
    stale_best = dict(best_verified, exact=best_verified["exact"] + 1)
    store.write(project.folder / "status.json", dict(state="stopped", baseline=baseline, best_verified=stale_best))
    assert b"s faster this search" not in w.get("/projects/mc1-mario-5/improve")


def test_map_check_and_gpu_smoke_jobs(pretend, monkeypatch):
    w = pretend
    # GPU smoke test does not require ROM/emulator setup
    orig_gpu = service.Tool.gpu_check

    def fake_gpu(self):
        return orig_gpu(self, smoke=lambda job: dict(ok=True, name="Pretend GPU", compile_seconds=0.1, run_seconds=0.01, error=None))

    monkeypatch.setattr(service.Tool, "gpu_check", fake_gpu)
    gpu_job = w.post("/api/setup/gpu-check", {}, status=202)
    assert gpu_job["kind"] == "gpu-check"
    done_gpu = w.done(gpu_job)
    assert done_gpu["state"] == "done" and done_gpu["result"]["ok"] is True
    assert b"Test GPU" in w.get("/setup")
    assert b"GPU test passed" in w.get(f"/jobs/{gpu_job['id']}?back=/setup")

    # map-check validation
    assert w.post("/api/maps/check", dict(map="mc1", driver="dkjr", drives=0), status=400)["error"]["code"] == "choice"
    assert w.post("/api/maps/check", dict(map="bad", driver="dkjr", drives=5), status=400)["error"]["code"] == "choice"
    assert w.post("/api/maps/check", dict(map="mc1", driver="dkjr", drives=5), status=409)["error"]["code"] == "setup"

    set_up(w)
    orig_map_check = service.Tool.map_check

    def fake_map_check(self, map_, driver="dkjr", drives=12, seed=1):
        def checker(starts, rom, m, d, count, sd, folder=None, say=lambda text: None):
            say(f"Running drive 1 of {count}")
            say(f"1 of {count}: first difference in frame 12: speed")
            return dict(format=1, map=m, driver=d, equal=False, frames=12, drives=[{}] * count,
                        first=dict(frame=12, value="speed", drive=1))
        return orig_map_check(self, map_, driver, drives, seed, checker=checker)

    monkeypatch.setattr(service.Tool, "map_check", fake_map_check)
    mc_job = w.post("/api/maps/check", dict(map="mc1", driver="dkjr", drives=3), status=202)
    assert mc_job["kind"] == "map-check"
    done_mc = w.done(mc_job)
    assert done_mc["state"] == "done" and done_mc["result"]["equal"] is False and done_mc["result"]["first"]["frame"] == 12
    assert b"Run map check" in w.get("/choose")
    map_view = w.get(f"/jobs/{mc_job['id']}?back=/choose")
    assert b"First difference in drive 1, frame 12 (speed)" in map_view
    assert b"<dt>Drives compared</dt><dd>3</dd>" in map_view

    # both conflict with an active search
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    hold = threading.Event()
    gpu_running = orig_gpu(w.tool, smoke=lambda job: hold.wait(20))
    try:
        improve = w.get("/projects/mc1-mario-5/improve")
        assert b"GPU test in progress" in improve
        assert re.search(rb'<button [^>]*disabled=[^>]+>Start the search</button>', improve)
    finally:
        hold.set()
        w.done(gpu_running)
    w.post("/api/projects/mc1-mario-5/search", dict(want="run", minutes=3))
    w.until("mc1-mario-5", "running")
    err_mc = w.post("/api/maps/check", dict(map="mc1", driver="dkjr", drives=3), status=409)["error"]
    assert err_mc["code"] == "busy" and err_mc["resource"] == "card" and err_mc["active_project"] == "mc1-mario-5"
    err_gpu = w.post("/api/setup/gpu-check", {}, status=409)["error"]
    assert err_gpu["code"] == "busy" and err_gpu["resource"] == "card" and err_gpu["active_project"] == "mc1-mario-5"
    w.post("/api/projects/mc1-mario-5/search", dict(want="stop"))
    w.until("mc1-mario-5", "stopped")


def test_gpu_lease_cancelling_flag_and_durable_improvement(pretend, monkeypatch):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario"))
    p = "/api/projects/mc1-mario-5"

    # Hold a GPU diagnostic job open and verify search startup is blocked with owner + href
    entered, release = threading.Event(), threading.Event()
    orig_gpu = service.Tool.gpu_check

    def held_gpu(self):
        def work(job):
            entered.set()
            release.wait(10)
            return dict(ok=True, name="Pretend GPU", compile_seconds=0.1, run_seconds=0.01, error=None)
        return orig_gpu(self, smoke=work)

    monkeypatch.setattr(service.Tool, "gpu_check", held_gpu)
    gpu_job = w.post("/api/setup/gpu-check", {}, status=202)
    job_page = f"/jobs/{gpu_job['id']}"
    try:
        assert entered.wait(5)
        assert gpu_job["cancelling"] is False
        assert b"Cancel job" in w.get(job_page)

        err = w.post(f"{p}/search", dict(want="run", minutes=3), status=409)["error"]
        assert err["code"] == "busy" and err["resource"] == "card" and err["active_kind"] == "gpu-check"
        assert err["active_job"] == gpu_job["id"] and err["href"] == job_page
        token = re.search(rb'name="token" value="([0-9a-f]+)"', w.get(job_page))[1].decode()
        response, html, _ = w.ask("POST", f"{p}/search", urlencode(dict(token=token, want="run")).encode(),
                                  {"Content-Type": "application/x-www-form-urlencoded"}, key=False)
        assert response == 409 and f'<a href="{job_page}">View active job</a>'.encode() in html

        response, _, headers = w.ask("POST", f"/api{job_page}/cancel", urlencode(dict(token=token, next="/setup")).encode(),
                                     {"Content-Type": "application/x-www-form-urlencoded"}, key=False)
        assert response == 303 and headers["Location"] == f"{job_page}?back=/setup"
        cancelled = w.get(f"/api{job_page}")
        assert cancelled["state"] == "running" and cancelled["cancelling"] is True
        pending = w.get(headers["Location"])
        assert b"Cancellation requested." in pending and b"Cancel job" not in pending
        assert b'data-refresh="2"' in pending
        assert b">Cancelling</span>" in w.get("/setup")
    finally:
        release.set()
    done = w.done(gpu_job)
    assert done["state"] == "cancelled" and done["cancelling"] is False
    assert b">Cancelled</span>" in w.get(job_page)

    # Durable improvement baseline & latest comparable best from status.json
    project = store.Project(w.tool.data / "projects" / "mc1-mario-5")
    store.write(project.folder / "status.json", dict(
        state="stopped",
        baseline=dict(best=dict(id="a" * 16, exact=620.5, laps=['2"10'] * 5), best_verified=dict(id="a" * 16, exact=625.0),
                      at="2026-12-29 12:00:00"),
        best=dict(id="b" * 16, exact=610.0, laps=['2"05'] * 5),
        best_verified=dict(id="b" * 16, exact=612.5),
    ))
    imp = w.get(p)["search"]["improvement"]
    assert imp is not None
    assert imp["baseline"]["best"]["exact"] == 620.5
    assert imp["latest_best"]["exact"] == 610.0
    assert imp["gain_frames"] == 10.5
    assert imp["gain_verified_frames"] == 12.5
    view = w.get("/projects/mc1-mario-5/improve")
    assert b"Improvement this search" in view and b"0.174 s faster (10.5 frames)" in view and b"0.208 s faster (12.5 frames)" in view
    assert b"0.05 s faster" in view

    state = project.status()
    state["baseline"]["best_verified"] = None
    state["best"]["exact"] = 630.5
    store.write(project.folder / "status.json", state)
    view = w.get("/projects/mc1-mario-5/improve")
    assert b"0.166 s slower (10 frames)" in view and b"No starting time" in view


def test_court_records_background_judge_attempts(tmp_path):
    from kartsearch.search.court import Court

    class StubJudge:
        def __init__(self, outcome):
            self.outcome = outcome

        def check(self, run, picture=None):
            if self.outcome == "raise":
                raise RuntimeError("emulator crashed")
            if self.outcome == "trouble":
                return dict(verdict="trouble", reason="timeout", frame=12, kind="timeout")
            return dict(verdict=self.outcome, reason="ok" if self.outcome == "verified" else "bad", frame=5 if self.outcome == "refused" else None)

        def trace(self, run):
            return None

    run = a_run(600, seed=1)
    rows = np.zeros((610, 20), "i4")

    for outcome, expected in (("verified", "verified"), ("refused", "refused"), ("trouble", "trouble"), ("raise", "trouble")):
        folder = tmp_path / outcome
        folder.mkdir()
        court = Court(StubJudge(outcome), folder)
        if outcome in ("trouble", "raise"):
            with pytest.raises(RuntimeError):
                court.decide(run, rows)
        else:
            court.decide(run, rows)
        got = store.last_attempt(folder, run.id)
        assert got is not None and got["outcome"] == expected


@pytest.mark.emulator
def test_with_the_real_emulator(data, files, sample):
    """Sample check, upload of the run, its movie back in, an own drive (by script), watch, compare and export: all with BizHawk."""
    from kartsearch.core import files as users
    from kartsearch.platform.windows.emulator import Emulator

    class Scripted(Emulator):
        """Drives by itself instead of waiting for somebody."""
        words: list = []

        def drive(self, state, laps=5, seconds=None, test=None):
            return super().drive(state, laps, seconds=600, test=self.words)

    def emulator(folder):
        real = users.emulator(folder)
        return Scripted(real.folder, real.rom, real.work)
    run = runs.imported(sample.read_text(encoding="utf-8"))
    Scripted.words = run.words() + [0] * 200
    w = Web(service.Tool(data, emulator=emulator))
    try:
        assert w.post("/api/setup", dict(rom=files["rom"], emulator=files["emulator"]))["can_judge"]
        checked = w.done(w.post("/api/setup/sample", status=202), 600)
        assert checked["result"]["verdict"]["verdict"] == "verified", checked
        assert w.get("/api/setup")["sample"]["verdict"] == "verified"
        w.post("/api/projects", dict(map=run.map, driver=run.driver, laps=run.laps))
        p = f"/api/projects/{run.map}-{run.driver}-{run.laps}"
        got = w.done(w.post(f"{p}/runs", sample.read_bytes(), status=202)["job"], 600)
        assert got["result"]["verdict"]["verdict"] == "verified", got
        assert got["result"]["verdict"]["time"] == "49\"66"
        data_ = w.ask("GET", f"{p}/runs/{run.id}/movie")[1]
        got = w.done(w.post(f"{p}/runs", data_, status=202, Content_Type="application/octet-stream")["job"], 900)
        assert got["state"] == "done" and got["result"]["run"] == run.id and got["result"]["movie_frames"] == 2992 and got["result"]["note"] is None, got
        got = w.done(w.post(f"{p}/drive", status=202), 900)
        assert got["state"] == "done" and got["result"]["run"] == run.id and got["result"]["driven_frames"] == 2992, got
        got = w.done(w.post(f"{p}/runs/{run.id}/watch", dict(seconds=8), status=202), 200)
        assert got["state"] == "done", got
        compared = w.get(f"{p}/compare?a={run.id}&b={run.id}")
        assert compared["total"] == 0 and all(x["gap"] == 0 for x in compared["points"])
        assert json.loads(w.get(f"{p}/runs/{run.id}/file"))["id"] == run.id
        assert w.get(f"{p}/runs")["total"] == 1
        assert picture.read_png(w.get(f"{p}/picture.png")).shape == (1024, 1024, 3)
    finally:
        w.close()


def test_a_second_start_while_the_search_comes_up_leaves_it_alone(pretend):
    w = pretend
    project = store.Project(w.tool.data / "projects" / w.post("/api/projects", dict(map="mc1", driver="mario", laps=5))["id"])
    store.write(project.folder / "status.json", dict(state="stopped", began=time.time() - 100, at=time.time() - 50, why="Stopped by the user"))
    asleep = [sys.executable, "-c", "import time; time.sleep(30)"]                  # it has not written its first status yet
    w.tool.searches.command = lambda folder: asleep
    project.ask(want="run")
    w.tool.searches.start(project)
    first, began = w.tool.searches.procs[project.id], time.time()
    try:
        w.tool.searches.start(project)
        assert time.time() - began < 5 and w.tool.searches.procs[project.id] is first and first.poll() is None
    finally:
        first.kill()
        first.wait()


def test_stop_out_of_a_long_pause_makes_the_queue_wait(pretend):
    w = pretend
    a = four_projects(w)("mario", 5)
    item = next(i for i in w.tool.queue.items if i["id"] == a)
    item["state"], item["used"], w.tool.queue.on = "running", 5.0, True            # even if the time were used up, the user's word comes first
    now = time.time()
    w.tool.searches.state = lambda project: dict(state="stopped", why="Stopped by the user", began=now - 60, at=now, paused=0)
    w.tool.queue._watch(item)
    assert item["state"] == "stopped" and not w.tool.queue.on


def test_a_gpu_test_that_passes_ends_an_older_answer(data):
    says = [dict(ok=False, text="no card"), dict(ok=True, text="a card")]
    tool = service.Tool(data, emulator=FakeEmulator, card=lambda: says.pop(0))
    assert not tool.card()["ok"] and not tool.card()["ok"]
    job = tool.gpu_check(smoke=lambda job: dict(ok=True))
    until = time.time() + 5
    while tool.jobs.get(job["id"]).facts()["state"] not in ("done", "failed") and time.time() < until:
        time.sleep(.02)
    assert tool.card()["ok"]


def test_a_new_project_begins_with_the_share_of_the_set_up_page(pretend):
    w = pretend
    id_ = w.post("/api/projects", dict(map="mc1", driver="mario", laps=5))["id"]
    w.post("/api/setup", dict(share=.2))
    field = lambda: re.search(rb'<input[^>]*name="share"[^>]*>', w.get(f"/projects/{id_}/improve")).group()
    assert b'value="0.2"' in field()
    store.Project(w.tool.data / "projects" / id_).ask(want="stop", share=.7)        # and then with what it was searched with last
    assert b'value="0.7"' in field()


def test_a_new_share_holds_for_everything(pretend):
    """Set up is changed later: a search that runs, the project's pages, the queue and a new start all follow."""
    w = pretend
    a = four_projects(w)("luigi", 5)
    w.post("/api/projects/mc1-mario-5/search", dict(want="stop"))                   # a stop is no choice of a share
    w.post("/api/setup", dict(share=.4))
    shown = lambda page: re.search(rb'<input[^>]*name="share"[^>]*value="([^"]*)"', w.get(f"/projects/mc1-mario-5/{page}")).group(1)
    assert shown("improve") == shown("first") == b"0.4" and w.get("/api/projects/mc1-mario-5")["search"]["share"] == .4
    w.post("/api/projects/mc1-mario-5/search", dict(want="run", share=.6))
    w.until("mc1-mario-5", "running")
    w.post("/api/setup", dict(share=.2))
    assert w.get("/api/projects/mc1-mario-5")["search"]["share"] == .2
    assert next(i for i in w.get("/api/queue")["items"] if i["id"] == a)["share"] == .2
    w.post("/api/projects/mc1-mario-5/search", dict(want="stop"))
    w.until("mc1-mario-5", "stopped")
    assert shown("improve") == shown("first") == b"0.2"


def test_an_old_answer_of_the_card_does_not_outlive_a_test(data):
    tool = service.Tool(data, emulator=FakeEmulator, card=lambda: asked())
    run = lambda ok: tool.jobs.get(tool.gpu_check(smoke=lambda job: dict(ok=ok))["id"])

    def finished(job):
        until = time.time() + 5
        while job.facts()["state"] not in ("done", "failed") and time.time() < until:
            time.sleep(.02)

    def asked():                            # a test passes while the card is still asked
        finished(run(True))
        return dict(ok=False)
    assert not tool.card()["ok"]
    asked = lambda: dict(ok=True)
    assert tool.card()["ok"]
    asked = lambda: dict(ok=False)
    assert tool.card()["ok"]                # a good answer is kept
    finished(run(False))
    assert not tool.card()["ok"]            # until a test says something else


def test_a_verdict_that_comes_after_a_cancel_still_files_the_run(data):
    import types
    tool = service.Tool(data, emulator=FakeEmulator, card=lambda: dict(ok=True))
    p, run = store.Project.make("mc1", "mario", 5, data), a_run(600)
    p.hold(run)
    job = types.SimpleNamespace(say=lambda text: None, cancelled=threading.Event())
    job.cancelled.set()
    judge = types.SimpleNamespace(check=lambda run: dict(verdict="verified", crossings=run.crossings), trace=lambda run: None)
    tool._judged(job, p, run, judge)
    assert not p.held() and len(p.files()) == 1


def test_the_improve_page_graphs_the_last_half_hour(pretend):
    import json
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="mario", laps=5))
    project = w.tool.project_object("mc1-mario-5")
    now = time.time()
    lines = [
        dict(at=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 7200)), what="best", exact=3200, frames=3200),
        dict(at=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 60)), what="best", exact=2994, frames=2994),
    ]
    (project.folder / "log.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    improve = w.get("/projects/mc1-mario-5/improve")
    assert b"project-banner featured" in improve and b"Last 30 minutes" in improve and b"faster" in improve
    assert b'points="8.0,' in improve
    assert b"Last 30 minutes" not in w.get("/projects/mc1-mario-5/results")


def test_the_learned_search_has_a_button(pretend):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="dkjr", laps=5))
    page = w.get("/projects/mc1-dkjr-5/improve")
    assert b"Start the search" in page and b"Test learned search" in page and b"49&quot;66" in page
    assert b"Use when the route is uncertain." in page
    assert b"Use after the finder produces a solid first run." in page
    assert b"Use as a finishing pass after whole-race polishing." in page
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="learn", minutes=1))
    control = w.tool.project_object("mc1-dkjr-5").control()
    assert control["want"] == "run" and control["way"] == "learn"
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="stop"))
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="run", minutes=1))
    assert w.tool.project_object("mc1-dkjr-5").control()["way"] == "mixture"
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="stop"))


def test_the_adaptive_search_has_a_button_and_resumes_in_the_same_mode(pretend):
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="dkjr", laps=5))
    assert b"Start adaptive window search" in w.get("/projects/mc1-dkjr-5/improve")
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="adaptive", minutes=1))
    project = w.tool.project_object("mc1-dkjr-5")
    assert project.control()["want"] == "run" and project.control()["way"] == "adaptive"
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="pause"))
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="run", minutes=1))
    assert project.control()["way"] == "adaptive"
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="stop"))
    w.until("mc1-dkjr-5", "stopped")
    store.write(project.folder / "search.json", dict(jobs=1))
    page = w.get("/projects/mc1-dkjr-5/improve")
    assert b"Resume adaptive search" in page and b"Start standard search" in page
    assert b"Use as a finishing pass after whole-race polishing." in page
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="run", minutes=1))
    assert w.tool.project_object("mc1-dkjr-5").control()["way"] == "mixture"
    w.post("/api/projects/mc1-dkjr-5/search", dict(want="stop"))
def test_a_race_with_the_glitch_driver_is_kept_apart(pretend, monkeypatch):
    from types import SimpleNamespace
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="barcode"))
    p = store.Project(w.tool.data / "projects" / "mc1-barcode-5")
    run = runs.Run("mc1", "barcode", 5, bytes(runs.COUNTDOWN), bytes([1] * 284), [])
    rows = [[n, 900, 1 << 14, 500, 0, 127 + sum(n >= f for f in (12, 109, 160, 203, 234, 284)), 0, 1200, 0, 0] for n in range(1, 287)]
    asked = SimpleNamespace(emulator=SimpleNamespace(play=lambda words, go, state=None: dict(trace=rows)), get=lambda *a: SimpleNamespace(state=None))
    monkeypatch.setattr(service, "Starts", lambda *a: asked)
    out = w.tool._judged(SimpleNamespace(say=print), p, run, None)                    # no judge is needed: it is never asked
    v = out["verdict"]
    assert v["verdict"] == "refused" and "glitch" in v["reason"] and "(284 frames)" in v["reason"] and w.tool.unjudged("mc1-barcode-5") == 0
    kept = [runs.load(f) for f in p.held()]
    assert [(r.id, r.frames) for r in kept] == [(run.id, 284)]
    assert len(p.path(run.id)) == 285 and p.path(run.id)[5].tolist() == [3601, 2000, 1200, 0]
    assert store.last_attempt(p.folder, run.id)["reason"] == v["reason"]
    w.post("/api/maps/check", dict(map="mc1", driver="barcode"), status=409)
    assert len({maps.DRIVERS[k].kind for k in maps.KARTS}) == len(maps.KARTS)           # no run goes from one of these karts to another
    for k in maps.KARTS:
        made = w.post("/api/projects", dict(map="mc1", driver=k))
        assert w.get("/api/projects/" + made["id"])["driver"] == k                      # its address works
    assert w.get("/api/projects/mc1-barcode-5")["best"] is None and w.get("/projects/mc1-barcode-5", status=200)


def test_instant_finish_and_retry_queue(pretend, monkeypatch):
    from types import SimpleNamespace
    w = pretend
    set_up(w)
    w.post("/api/projects", dict(map="mc1", driver="instant", laps=5))
    p = store.Project(w.tool.data / "projects" / "mc1-instant-5")
    run = runs.Run("mc1", "instant", 5, bytes(runs.COUNTDOWN), bytes([1] * 12))
    rows = [[n, 900, 0, 500, 0, 132 if n < 12 else 133, 0, 1200, 0, 0] for n in range(1, 15)]
    asked = SimpleNamespace(emulator=SimpleNamespace(play=lambda *a, **k: dict(trace=rows)), get=lambda *a: SimpleNamespace(state=None))
    monkeypatch.setattr(service, "Starts", lambda *a: asked)
    p.hold(run)
    assert w.tool._unjudged(p, None) == [run.id]
    out = w.tool._judged(SimpleNamespace(say=lambda _: None), p, run, None)
    assert out["verdict"]["frame"] == 12
    saved = runs.load(p.held()[0])
    assert saved.crossings == [] and w.tool._unjudged(p, None) == []
    summary = w.tool._summary(p, saved, "uploads", None)
    assert summary["frames"] == 12 and summary["laps"] == []
    short = runs.Run("mc1", "instant", 1, bytes(runs.COUNTDOWN), bytes([1] * 12))
    _, verdict, _ = service.drive(short, asked)
    assert verdict["frame"] is None and "No five-lap" in verdict["reason"]
