"""The user's data folder: settings, and one folder for every project (a map, a driver, a number of laps). Programs talk to each other through its files only.

The folder is tool/data, or whatever KARTSEARCH_DATA says (tests always set it).

    data/settings.json                  where the ROM and the emulator are, and how much of the computer the search may use
    data/projects/<id>/project.json     what it is about
                       runs/*.json      every full run, fastest first by name; never deleted by the tool
                       uploads/*.json   runs from outside that the real game has not (yet) verified; the search does not see them
                       verdicts/*.json  what the judge said about a run; only the judge writes here
                       paths/*.bin      where the kart was in every frame of a run, for the page
                       status.json      what the search is doing now, about once a second
                       control.json     what the user wants: run, pause or stop, and the limits
                       log.jsonl        what happened, one line each
                       search.json      where the search stands, so that it goes on there after a stop"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

from kartsearch.core import maps, runs

DEFAULTS = dict(rom="", emulator="", share=.5)
RUN_ID = r"[0-9a-f]{16}"


def folder() -> Path:
    """The data folder of this program."""
    return Path(os.environ.get("KARTSEARCH_DATA") or Path(__file__).resolve().parents[2] / "data").resolve()


def __getattr__(name):
    if name == "FOLDER":            # asked every time, so that KARTSEARCH_DATA counts whenever it was set
        return folder()
    raise AttributeError(name)


def write(path: Path, data) -> None:
    """Whole or not at all, so that nobody ever reads half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.part")
    part.write_bytes(data if isinstance(data, bytes) else json.dumps(data, indent=1).encode())
    for wait in (0, .02, .05, .1, .3, 1):           # Windows refuses while somebody reads it
        time.sleep(wait)
        try:
            os.replace(part, path)
            return
        except PermissionError:
            continue
    part.unlink(missing_ok=True)


def read(path: Path, default=None):
    for wait in (0, .02, .05, .1, .3):
        time.sleep(wait)
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (PermissionError, UnicodeDecodeError, json.JSONDecodeError):
            continue
    return default


def record_attempt(folder: Path, run_id: str, verdict: dict) -> None:
    """Stores the latest judge attempt separately from verdicts/<id>.json so trouble never overwrites a valid verdict."""
    outcome = verdict.get("verdict") if verdict.get("verdict") in ("verified", "refused") else "trouble"
    write(Path(folder) / "attempts" / f"{run_id}.json", dict(
        outcome=outcome,
        reason=verdict.get("reason") or None,
        frame=verdict.get("frame"),
        kind=verdict.get("kind") or None,
        at=time.strftime("%Y-%m-%d %H:%M:%S"),
    ))


def last_attempt(folder: Path, run_id: str) -> dict | None:
    got = read(Path(folder) / "attempts" / f"{run_id}.json")
    return got if isinstance(got, dict) and got.get("outcome") in ("verified", "refused", "trouble") else None


def judge_version() -> str:
    """The version of the judge that is installed now (it changes with any of its files)."""
    from types import SimpleNamespace
    from kartsearch.core.judge import Judge
    return Judge(".", SimpleNamespace(emulator=None)).version


def settings(data: Path | None = None) -> dict:
    return DEFAULTS | read(Path(data or folder()) / "settings.json", {})


def save_settings(data: Path | None = None, **what) -> dict:
    new = settings(data) | what
    write(Path(data or folder()) / "settings.json", new)
    return new


def _listing(where: Path) -> list[Path]:
    """The run files of a folder, the fastest first. One look at the folder, also with thousands of them."""
    try:
        with os.scandir(where) as entries:
            found = []
            for e in entries:
                if e.name.endswith(".json"):
                    first = e.name.split("-")[0]
                    found.append((int(first) if first.isdigit() else 1 << 30, e.stat().st_mtime, e.name))
    except FileNotFoundError:
        return []
    return [where / name for *_, name in sorted(found)]


def run_id(path: Path) -> str:
    """The name of the run in a run file, from the file's name."""
    return path.stem.rpartition("-")[2]


class Project:
    def __init__(self, folder: Path):
        self.folder = Path(folder).resolve()
        self.info = read(self.folder / "project.json")
        if not self.info:
            raise FileNotFoundError(f"There is no project in {folder}")

    @property
    def id(self) -> str:
        return self.folder.name

    @classmethod
    def make(cls, map_: str, driver: str, laps: int = 5, folder: Path | None = None) -> "Project":
        """The project of this map, driver and number of laps. An existing one is opened."""
        if map_ not in maps.MAPS or driver not in maps.DRIVERS or not 1 <= laps <= 5:
            raise ValueError("Choose a map, a driver and 1 to 5 laps")
        path = _data(folder) / "projects" / f"{map_}-{driver}-{laps}"
        if not (path / "project.json").is_file():
            write(path / "project.json", dict(map=map_, driver=driver, laps=laps, made=time.strftime("%Y-%m-%d %H:%M:%S")))
        return cls(path)

    @classmethod
    def all(cls, folder: Path | None = None) -> list["Project"]:
        out = []
        for p in sorted((_data(folder) / "projects").glob("*/project.json")):
            try:
                out.append(cls(p.parent))
            except FileNotFoundError:           # half written or broken: not a project
                continue
        return out

    # ---- runs
    def _keep(self, run: runs.Run, where: str) -> Path:
        """Writes the run and removes its older files: a run has one file, in runs/ or in uploads/."""
        if (run.map, run.driver, run.laps) != (self.info["map"], self.info["driver"], self.info["laps"]):
            raise ValueError("This run belongs to another map, driver or number of laps")
        path = run.save(self.folder / where)
        for old in [p for sub in ("runs", "uploads") for p in (self.folder / sub).glob(f"*-{run.id}.json")]:
            if old != path:
                old.unlink(missing_ok=True)
        return path

    def add(self, run: runs.Run, rows: np.ndarray | None = None) -> Path:
        """Keeps a run, and its way for the page: x, y in quarter pixels, speed and state of every frame."""
        if rows is not None:
            from kartsearch.engine.world import C
            k = rows[:run.frames + 1]
            way = np.stack([(k[:, C["x"]] >> 14).clip(0, 65535), (k[:, C["y"]] >> 14).clip(0, 65535), (k[:, C["v"]] >> 16).clip(0, 65535),
                            (k[:, C["state"]] == 0x12) + 2 * (k[:, C["air"]] > 0) + 4 * (k[:, C["slip"]] != 0)], 1)
            self.put_path(run.id, way)
        return self._keep(run, "runs")

    def hold(self, run: runs.Run) -> Path:
        """Keeps a run that the search must not see: from outside and not verified, or refused."""
        return self._keep(run, "uploads")

    def files(self) -> list[Path]:
        """All runs, the fastest first."""
        return _listing(self.folder / "runs")

    def held(self) -> list[Path]:
        return _listing(self.folder / "uploads")

    def said(self, id_: str) -> str | None:
        """What the kept verdict says, of whatever age. Only Judge.verdict() says whether it still holds."""
        got = read(self.folder / "verdicts" / f"{id_}.json")
        return got.get("verdict") if isinstance(got, dict) else None

    def refused(self, id_: str) -> bool:
        """Refused by the judge as it is now. A refusal of an older version of the judge is void: the run may be judged again."""
        got = read(self.folder / "verdicts" / f"{id_}.json")
        return isinstance(got, dict) and got.get("verdict") == "refused" and got.get("judge") == judge_version()

    def uncounted(self) -> set[str]:
        """Runs that do not count: the search made them from a run that the judge refused (or they are that run), and the judge has not verified them itself."""
        known = read(self.folder / "search.json")
        if not isinstance(known, dict):
            return set()
        ids = set(known.get("odd") or ()) | set(known.get("made_from_odd") or ())
        if not ids:
            return ids
        now = judge_version()

        def verified(id_: str) -> bool:
            got = read(self.folder / "verdicts" / f"{id_}.json")
            return isinstance(got, dict) and got.get("verdict") == "verified" and got.get("judge") == now
        return {i for i in ids if not verified(i)}

    def best(self) -> runs.Run | None:
        """The fastest run that can count (not refused, and not made from a refused one), by its exact finish."""
        same, first, out = [], None, self.uncounted()
        for p in self.files():
            frames = p.name.split("-")[0]
            if same and frames != first:
                break
            if run_id(p) not in out and not self.refused(run_id(p)):
                try:
                    same.append(runs.load(p))
                    first = frames
                except (ValueError, KeyError, OSError):
                    continue
        return min(same, key=lambda r: r.exact) if same else None

    def find(self, id_: str) -> tuple[Path, runs.Run]:
        if not re.fullmatch(RUN_ID, id_):
            raise ValueError("This is no name of a run")
        for sub in ("runs", "uploads"):
            for p in (self.folder / sub).glob(f"*-{id_}.json"):
                return p, runs.load(p)
        raise FileNotFoundError("There is no such run")

    def put_path(self, id_: str, way) -> None:
        """way: rows of x, y (quarter pixels), speed, state flags."""
        write(self.folder / "paths" / f"{id_}.bin", np.asarray(way).astype("<u2").tobytes())

    def path(self, id_: str) -> np.ndarray | None:
        if not re.fullmatch(RUN_ID, id_):
            raise ValueError("This is no name of a run")
        try:
            raw = (self.folder / "paths" / f"{id_}.bin").read_bytes()
        except FileNotFoundError:
            return None
        return np.frombuffer(raw[:len(raw) // 8 * 8], "<u2").reshape(-1, 4)

    # ---- the talk between the page and the search
    def control(self) -> dict:
        """What the user wants. Until a share is chosen for this project, it is the one of the Set up page."""
        return dict(want="stop", share=settings(self.folder.parent.parent)["share"], until=None, minutes=None) | read(self.folder / "control.json", {})

    def ask(self, **what) -> None:
        write(self.folder / "control.json", read(self.folder / "control.json", {}) | what)

    def status(self) -> dict:
        return read(self.folder / "status.json", {})

    def log(self, what: str, text: str, **more) -> None:
        with open(self.folder / "log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(at=time.strftime("%Y-%m-%d %H:%M:%S"), what=what, text=text, **more)) + "\n")

    def lines(self, last: int = 200) -> list[dict]:
        try:
            with open(self.folder / "log.jsonl", "rb") as f:            # only the end of a long log is read
                f.seek(0, os.SEEK_END)
                f.seek(max(f.tell() - 2000 * last, 0))
                text = f.read().decode("utf-8", "replace").splitlines()[-last:]
        except FileNotFoundError:
            return []
        out = []
        for t in text:
            if t.startswith("{") and t.endswith("}"):
                try:
                    out.append(json.loads(t))
                except json.JSONDecodeError:
                    continue
        return out

    def best_times(self) -> list[tuple[float, float]]:
        """Best finishes from the recent log, as (time, frames). The page keeps the last 30 minutes of these."""
        path = self.folder / "log.jsonl"
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(f.tell() - 4_000_000, 0))
                raw = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return []
        out = []
        for line in raw:
            if not (line.startswith("{") and line.endswith("}")):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("what") != "best":
                continue
            try:
                when = time.mktime(time.strptime(str(row.get("at")), "%Y-%m-%d %H:%M:%S"))
                exact = float(row.get("exact", row.get("frames")))
            except (TypeError, ValueError, OverflowError):
                continue
            out.append((when, exact))
        return out


def _data(given: Path | None) -> Path:
    return Path(given) if given else folder()
