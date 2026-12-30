"""Every function of the tool, with plain data in and out. It knows nothing of HTTP: server.py gives the addresses, pages.py the plain pages.

    tool = Tool()                       # the data folder is KARTSEARCH_DATA or tool/data
    tool.setup()                        # what is there and what is missing
    tool.new_project("mc1", "mario")    # and so on; what cannot be done raises Problem with a sentence for people"""
from __future__ import annotations

import functools
import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zlib
from contextlib import suppress
from dataclasses import replace
from math import ceil
from pathlib import Path

import numpy as np

from kartsearch.app.compare import compare, pieces
from kartsearch.app import thwomps
from kartsearch.app.queue import Queue
from kartsearch.app.jobs import Jobs, Problem, Searches
from kartsearch.core import files, maps, movie, picture, runs, store, times
from kartsearch.engine.known import search_refusal
from kartsearch.core.glitch import Starts, drive

TOOL = Path(__file__).resolve().parents[2]
SAMPLES = TOOL / "samples"
MAX_RUN_FILE, AFTER_FINISH = 128 << 10, 600         # bytes of an uploaded run file; neutral frames after a run, so that the result is seen
AFTER_VIDEO = 900                                   # neutral frames at the end of a video: the game's own table of the times comes about 420 frames after the finish
LONGEST_WINDOW = 3600                               # seconds after which an emulator window of the user is closed in any case
TROUBLES = 3                                        # checks in a row that may fail before "judge all" gives up
ROM_NAME = "Super Mario Kart (US version, not zipped, .sfc or .smc)"
REGIONS = {0: "the Japanese version", 2: "the European (PAL) version", 3: "a European (PAL) version", 9: "a European (PAL) version", 6: "a European (PAL) version"}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _path_text(text) -> str:
    """A path as people paste it: Windows puts quotes round it."""
    return str(text or "").strip().strip('"').strip()


def measured_maps() -> list[str]:
    """The maps on which it was measured what an honest race changes in the memory. Elsewhere the judge may answer "trouble" (core/judge.py)."""
    try:
        return list(json.loads((TOOL / "kartsearch" / "core" / "honest.json").read_text(encoding="utf-8"))["maps"])
    except (OSError, ValueError, KeyError):
        return []


def _free(path: Path) -> bool:
    """Whether a file can be replaced: Windows refuses while a player has it open."""
    try:
        os.rename(path, path)
        return True
    except OSError:
        return False


def card_facts() -> dict:
    """Asks in a program of its own, so that this one holds nothing on the card."""
    code = "import json, warnings; warnings.filterwarnings('ignore'); from kartsearch import platform; print(json.dumps(platform.card().facts()))"
    try:
        got = subprocess.run([sys.executable, "-c", code], cwd=TOOL, capture_output=True, text=True, timeout=90)
        if got.returncode:
            raise RuntimeError((got.stderr.strip().splitlines() or ["no answer"])[-1])
        return dict(ok=True, **json.loads(got.stdout.strip().splitlines()[-1]))
    except Exception as error:
        return dict(ok=False, error=str(error)[:400])


def card_smoke_script() -> str:
    """Subprocess script that compiles and runs a tiny CUDA C++17 kernel via CuPy without touching the server's process."""
    return (
        "import json, time, warnings\n"
        "warnings.filterwarnings('ignore')\n"
        "import cupy as cp\n"
        "from kartsearch import platform\n"
        "info = platform.card().facts()\n"
        "src = r'''\n"
        "extern \"C\" __global__ void smoke(int* out, int n) {\n"
        "    int i = blockIdx.x * blockDim.x + threadIdx.x;\n"
        "    if (i < n) out[i] = i * 3 + 7;\n"
        "}\n"
        "'''\n"
        "t0 = time.perf_counter()\n"
        "mod = cp.RawModule(code=src, options=('-std=c++17',))\n"
        "k = mod.get_function('smoke')\n"
        "compile_s = time.perf_counter() - t0\n"
        "n = 1024\n"
        "out = cp.zeros(n, dtype=cp.int32)\n"
        "t1 = time.perf_counter()\n"
        "k((4,), (256,), (out, n))\n"
        "cp.cuda.Device().synchronize()\n"
        "run_s = time.perf_counter() - t1\n"
        "got = out.get().tolist()\n"
        "ok = all(got[i] == i * 3 + 7 for i in range(n))\n"
        "print(json.dumps(dict(info, ok=bool(ok), compile_seconds=round(compile_s, 3), run_seconds=round(run_s, 3), error=None if ok else 'Output mismatch')))\n"
    )


def packages() -> dict:
    """The versions of the two Python packages that the tool needs."""
    out = {}
    for label, names in (("numpy", ("numpy",)), ("cupy", ("cupy-cuda12x", "cupy-cuda13x", "cupy"))):
        out[label] = None
        for name in names:
            try:
                out[label] = importlib.metadata.version(name)
                break
            except importlib.metadata.PackageNotFoundError:
                continue
    return out


class _NotYet:
    """Stands for the emulator where nothing may be started: it gives only the files that were made before."""

    def __init__(self, emulator):
        self.rom, self.core, self.sha256 = emulator.rom, emulator.core, emulator.sha256

    def start(self, way):
        raise Problem("no-start", "The start of this race has not been made yet. Judge a run of this project, or start its search, once", 409)


class Tool:
    def __init__(self, data: Path | None = None, judge=None, emulator=None, card=None, search=None):
        """judge(folder, starts), emulator(data), card() and search(folder) stand for the real ones; tests give their own."""
        self.data = Path(data or store.folder()).resolve()
        self.data.mkdir(parents=True, exist_ok=True)
        self.jobs, self.searches = Jobs(), Searches(self.data, search)
        self._judge, self._emulator, self._card = judge, emulator or files.emulator, card or card_facts
        self._cache: dict = {}
        self._card_tests = 0
        self._emulators, self._making, self._choosing, self._gpu_lock = {}, threading.Lock(), threading.Lock(), threading.Lock()
        self._pieces: dict = {}                         # the tenths of a judged run, measured against another: worked out once
        self.queue = Queue(self)

    def close(self) -> None:
        """Ends what this object has started."""
        self.queue.close()
        self.jobs.close()
        self.searches.close()
        shutil.rmtree(self.data / "work" / str(os.getpid()), ignore_errors=True)

    # ---- the computer
    def emulator(self):
        """One object for as long as the paths stay the same: it is what knows the emulator programs that are running."""
        s = store.settings(self.data)
        key = (s["rom"], s["emulator"])
        with self._making:
            try:
                if key not in self._emulators:
                    self._emulators[key] = self._emulator(self.data)
            except FileNotFoundError as error:
                raise Problem("setup", f"{error}. Open the Set up page and give the paths of your ROM and your BizHawk folder", 409) from None
            return self._emulators[key]

    def judge(self, folder: Path, emulator):
        if self._judge:
            return self._judge(folder, Starts(self.data / "starts", emulator))
        from kartsearch.core.judge import Judge
        return Judge(folder, Starts(self.data / "starts", emulator))

    def card(self) -> dict:
        """What the card says of itself. A good answer holds until a test fails, a bad one for half a minute only."""
        got, until = self._cache.get("card") or (None, 0)
        if got and (got.get("ok") or time.time() < until):
            return got
        tests = self._card_tests
        got = self._card()
        if tests == self._card_tests:                   # a test that ended meanwhile knows better
            self._cache["card"] = got, time.time() + 30
        return got

    def _rom_check(self, path: str) -> dict:
        from kartsearch.platform.windows.emulator import ROM
        if not path:
            return dict(path="", ok=False, text="No ROM is chosen yet")
        p = Path(path)
        try:
            stat = p.stat()
            key = ("rom", path, stat.st_mtime_ns, stat.st_size)
            if key not in self._cache:
                self._cache[key] = p.is_file() and stat.st_size <= 8 << 20 and _sha256(p.read_bytes()) == ROM
        except OSError:
            return dict(path=path, ok=False, text=f"There is no file {path}")
        ok = self._cache[key]
        return dict(path=path, ok=ok, text="US version of Super Mario Kart" if ok else "This is not the US version of Super Mario Kart that the tool knows")

    def _emulator_check(self, folder: str, rom_ok: bool) -> dict:
        if not folder:
            return dict(path="", ok=False, problems=["No BizHawk folder is chosen yet"], facts=None)
        f = Path(folder)
        if not (f / "EmuHawk.exe").is_file() or not (f / "dll" / "snes9x.wbx.zst").is_file():
            return dict(path=folder, ok=False, problems=[f"There is no BizHawk 2.11.1 in {folder} (EmuHawk.exe and dll/snes9x.wbx.zst)"], facts=None)
        if not rom_ok:
            return dict(path=folder, ok=True, problems=[], facts=None)
        key = ("emulator", folder, store.settings(self.data)["rom"])
        got = self._cache.get(key)
        if not got or time.time() - got[0] > 60:
            try:
                facts = self.emulator().facts()
                got = (time.time(), list(facts.get("problems", [])), facts)
            except Exception as error:
                got = (time.time(), [f"The emulator could not be checked: {error}"], None)
            self._cache[key] = got
        return dict(path=folder, ok=not got[1], problems=got[1], facts=got[2])

    def setup(self) -> dict:
        s = store.settings(self.data)
        rom = self._rom_check(s["rom"])
        emulator = self._emulator_check(s["emulator"], rom["ok"])
        card, got = self.card(), packages()
        missing = []
        if not rom["ok"]:
            missing.append(f"ROM: {rom['text']}. You need your own copy of {ROM_NAME}")
        missing += [f"Emulator: {p}" for p in emulator["problems"]]
        missing += [f"Python package {name} is not installed (start the tool with start.cmd)" for name, v in got.items() if not v]
        if not card.get("ok"):
            missing.append(f"Graphics card: no usable Nvidia card was found ({card.get('error', '')}). The search needs one; judging and watching do not")
        return dict(share=s["share"], rom=rom, emulator=emulator, card=card, packages=got, sample=self.sample(), missing=missing,
                    can_judge=rom["ok"] and emulator["ok"], ready=rom["ok"] and emulator["ok"] and bool(card.get("ok")) and all(got.values()), data=str(self.data))

    def set_setup(self, rom=None, emulator=None, share=None) -> dict:
        """Saves what was given, but only if all of it is good. Empty fields are left as they are."""
        from kartsearch.platform.windows.emulator import ROM
        new, note, copy = {}, None, None
        rom, emulator = _path_text(rom), _path_text(emulator)
        if rom:
            path = Path(rom)
            if path.suffix.lower() in (".zip", ".7z", ".rar"):
                raise Problem("rom", "This is an archive. Unpack it first and give the path of the .sfc or .smc file")
            if not path.is_file():
                raise Problem("rom", f"There is no file {rom}")
            if path.stat().st_size > 8 << 20:
                raise Problem("rom", f"{path.name} is too large for this game")
            raw = path.read_bytes()
            if len(raw) % 1024 == 512:          # a header that copiers put in front
                raw = raw[512:]
                copy = raw
            if _sha256(raw) != ROM:
                if len(raw) >= 0x10000 and raw[0xFFC0:0xFFD0] == b"SUPER MARIO KART" and raw[0xFFD9] != 1:
                    raise Problem("rom", f"This is {REGIONS.get(raw[0xFFD9], 'another region')} of Super Mario Kart. Only the US version works")
                raise Problem("rom", "This is not the US version of Super Mario Kart that the tool knows (another game, a changed copy or a damaged one)")
            new["rom"] = str(path.resolve())
        if emulator:
            folder = Path(emulator)
            if folder.name.lower() == "emuhawk.exe":
                folder = folder.parent
            if not (folder / "EmuHawk.exe").is_file() or not (folder / "dll" / "snes9x.wbx.zst").is_file():
                raise Problem("emulator", f"There is no BizHawk 2.11.1 in {folder}: give the folder that holds EmuHawk.exe")
            new["emulator"] = str(folder.resolve())
        if share not in (None, ""):
            new["share"] = self._share(share)
        if copy is not None and "rom" in new:
            clean = self.data / "rom" / "smk.sfc"
            store.write(clean, copy)
            new["rom"] = str(clean)
            note = f"The file has a copier header of 512 bytes. A clean copy was made: {clean}"
        other = "share" in new and new["share"] != store.settings(self.data)["share"]
        store.save_settings(self.data, **new)
        self._cache.clear()
        if other:                                       # a new share holds for everything: also for a search that runs, and for what waits in the queue
            for p in store.Project.all(self.data):
                if "share" in store.read(p.folder / "control.json", {}):
                    p.ask(share=new["share"])
            self.queue.share(new["share"])
        return dict(self.setup(), note=note)

    def choose_file(self, what: str) -> dict:
        """Opens a window of Windows on this computer in which the user chooses the ROM or EmuHawk.exe, and saves the choice. It waits for the user."""
        from kartsearch.platform.windows import choose
        if what not in choose.WHAT:
            raise Problem("choice", "what is rom or emulator")
        if not self._choosing.acquire(blocking=False):
            raise Problem("busy", "A window for choosing a file is open already. Look behind your other windows", 409)
        try:
            path = choose.ask(what)
        except (OSError, subprocess.SubprocessError) as error:
            raise Problem("choose", f"The window for choosing a file did not work ({error}). Type or paste the path instead") from None
        finally:
            self._choosing.release()
        return self.set_setup(**{what: path}) if path else dict(self.setup(), note="Nothing was chosen")

    @staticmethod
    def _share(share) -> float:
        try:
            v = float(share)
        except (TypeError, ValueError):
            raise Problem("share", "The share of the card is a number from 0.05 to 1") from None
        if not .05 <= v <= 1:
            raise Problem("share", "The share of the card is a number from 0.05 to 1")
        return v

    # ---- the sample run: proof that the judge works on this computer
    def _sample_run(self) -> runs.Run:
        file = next(iter(sorted(SAMPLES.glob("*.json"))), None)
        if not file:
            raise Problem("sample", "The sample run is missing from the tool's folder 'samples'", 500)
        return replace(runs.imported(file.read_text(encoding="utf-8")), source=f"sample run {file.stem}")

    def sample(self) -> dict:
        """What is known about the sample run: its name and the stored verdict."""
        try:
            run = self._sample_run()
        except Exception as error:
            return dict(verdict=None, error=str(error))
        v = None
        try:
            v = self.judge(self.data / "sample", self.emulator()).verdict(run)
        except Exception:
            pass                # without setup there is no verdict
        return dict(map=maps.MAPS[run.map].name, driver=maps.DRIVERS[run.driver].name, laps=run.laps, verdict=v.get("verdict") if v else None,
                    time=v.get("time") if v else None, reason=v.get("reason") if v else None)

    def sample_check(self) -> dict:
        run, em = self._sample_run(), self.emulator()
        judge = self.judge(self.data / "sample", em)

        def work(job):
            job.say("The real game drives the sample run twice (about a minute)")
            return dict(verdict=judge.check(run))
        return self.jobs.start("sample", work, "Judging the sample run", emulator=em).facts()

    def _gpu_owner(self) -> dict | None:
        """Returns conflict metadata for whoever currently holds the GPU lease (a search or a GPU job)."""
        other = self.searches.running()
        if other:
            return dict(resource="card", recovery="view-search", active_project=other, active_job=None, active_kind="search", href=f"/projects/{other}/improve")
        job = self.jobs.running()
        if job and job.kind in ("map-check", "gpu-check"):
            return dict(resource="card", recovery="view-job", active_project=job.project, active_job=job.id, active_kind=job.kind, href=f"/jobs/{job.id}")
        return None

    def _require_card_free(self, allow_project: str | None = None) -> None:
        owner = self._gpu_owner()
        if owner is None:
            return
        if allow_project and owner["active_kind"] == "search" and owner["active_project"] == allow_project:
            return
        if owner["active_kind"] == "search":
            msg = f"The card is busy with the search of the project {owner['active_project']}. Stop that one first"
        else:
            msg = f"The card is busy with another job ({owner['active_kind']}). Wait until it is done, or cancel it"
        raise Problem("busy", msg, 409, detail=owner)

    def gpu_check(self, smoke=None) -> dict:
        """Runs a small CUDA compile+execute smoke test in a subprocess. Does not require ROM or emulator."""
        def run_default(job):
            job.say("Compiling and running a small test kernel on the graphics card")
            proc = subprocess.Popen([sys.executable, "-c", card_smoke_script()], cwd=TOOL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            deadline = time.time() + 120
            while proc.poll() is None:
                if job.cancelled.is_set():
                    proc.kill()
                    proc.wait(5)
                    job.say("Cancelled")
                if time.time() > deadline:
                    proc.kill()
                    proc.wait(5)
                    raise Problem("trouble", "The GPU smoke test timed out after 120 seconds", 409)
                time.sleep(0.1)
            out, err = proc.communicate()
            if proc.returncode:
                msg = (err.strip().splitlines() or out.strip().splitlines() or ["no answer"])[-1]
                raise Problem("gpu", f"The GPU smoke test failed: {msg[:400]}", 409)
            return json.loads(out.strip().splitlines()[-1])

        def work(job):
            try:
                return (smoke or run_default)(job)
            finally:                                    # whatever it says: an older answer is over
                self._card_tests += 1
                self._cache.pop("card", None)
        with self._gpu_lock:
            self._require_card_free()
            return self.jobs.start("gpu-check", work, "Testing the graphics card").facts()

    def map_check(self, map_: str, driver: str = "dkjr", drives=12, seed=1, checker=None) -> dict:
        """Runs mapcheck.check as a background job with progress and cancellation."""
        if map_ not in maps.MAPS:
            raise Problem("choice", "Choose a map")
        if driver not in maps.DRIVERS:
            raise Problem("choice", "Choose a driver")
        if driver in maps.KARTS:
            raise Problem("not-possible", search_refusal(driver), 409)
        try:
            count = int(drives)
            if not 1 <= count <= 200:
                raise ValueError
        except (TypeError, ValueError):
            raise Problem("choice", "The drive count is a number from 1 to 200") from None
        try:
            seed = int(seed)
        except (TypeError, ValueError):
            raise Problem("choice", "seed must be an integer") from None
        setup = self.setup()
        if not setup["ready"]:
            raise Problem("setup", "The map check cannot start yet. " + "; ".join(setup["missing"]), 409)
        em = self.emulator()

        def work(job):
            from kartsearch.search import mapcheck
            job.say(f"Preparing map check for {maps.MAPS[map_].name} with {maps.DRIVERS[driver].name} ({count} drives)")
            fn = checker or functools.partial(mapcheck.check, share=store.settings(self.data)["share"])
            result = fn(Starts(self.data / "starts", em), files.rom(), map_, driver, count, seed, folder=self.data, say=job.say)
            return result
        with self._gpu_lock:
            self._require_card_free()
            return self.jobs.start("map-check", work, f"Checking {maps.MAPS[map_].name} ({count} drives)", emulator=em).facts()

    # ---- projects
    def choices(self) -> dict:
        able = next((k for k in maps.DRIVERS if search_refusal(k) is None), "")     # with such a driver only a map's own reason is left
        measured = measured_maps()
        return dict(maps=[dict(key=k, name=m.name, cup=m.cup, state=m.state, ready=m.state == "ready", search=search_refusal(able, k) is None, search_refusal=search_refusal(able, k),
                               open="not known" not in m.state, judge=k in measured, check=self._map_check(k)) for k, m in maps.MAPS.items()],
                    drivers=[self._driver(k, d) for k, d in maps.DRIVERS.items()], laps=[5, 4, 3, 2, 1])

    def _map_check(self, key: str) -> dict | None:
        """What tools/check_map.py found: whether our copy of the rules and the game drove the same on this map."""
        got = store.read(self.data / "maps" / f"{key}.json")
        if not isinstance(got, dict) or got.get("format") != 1:
            return None
        return dict(equal=got.get("equal"), driver=got.get("driver"), frames=got.get("frames"), made=got.get("made"), why=got.get("why"), first=got.get("first"))

    def _driver(self, key: str, d) -> dict:
        why = search_refusal(key)                       # the engine knows what it cannot do yet; only the real game judges, so everything else stays open
        return dict(key=key, name=d.name, kind=d.kind, search=why is None, search_state="ready" if why is None else "search not possible yet", search_refusal=why)

    def project_object(self, id_: str) -> store.Project:
        for p in store.Project.all(self.data):
            if p.id == id_:
                return p
        raise Problem("unknown-project", "There is no such project", 404)

    def new_project(self, map_: str, driver: str, laps=5) -> dict:
        try:
            laps = int(laps)
        except (TypeError, ValueError):
            raise Problem("choice", "The number of laps is 1 to 5") from None
        if map_ not in maps.MAPS or driver not in maps.DRIVERS or not 1 <= laps <= 5:
            raise Problem("choice", "Choose a map, a driver and 1 to 5 laps")
        if any(w in maps.MAPS[map_].state for w in ("not known",)):
            raise Problem("choice", f"{maps.MAPS[map_].name} is not possible yet: {maps.MAPS[map_].state}")
        return self.project(store.Project.make(map_, driver, laps, self.data).id)

    def projects(self, limit: int = 100, after: str = "") -> dict:
        every = store.Project.all(self.data)
        if after:
            every = [p for p in every if p.id > after]
        return dict(items=[self._project_facts(p) for p in every[:limit]], next=every[limit - 1].id if len(every) > limit else None)

    def project(self, id_: str) -> dict:
        return self._project_facts(self.project_object(id_))

    def _project_facts(self, p: store.Project) -> dict:
        m, d = maps.MAPS[p.info["map"]], maps.DRIVERS[p.info["driver"]]
        judge = self._quiet_judge(p)
        best = p.best()
        return dict(id=p.id, map=p.info["map"], map_name=m.name, map_state=m.state, driver=p.info["driver"], driver_name=d.name, driver_kind=d.kind, laps=p.info["laps"],
                    made=p.info.get("made"), runs=len(p.files()) + len(p.held()), best=self._summary(p, best, "runs", judge) if best else None,
                    best_verified=self._best_verified(p, judge), search=self.searches.state(p), search_refusal=search_refusal(p.info["driver"], p.info["map"]),
                    judge_can_confirm=p.info["map"] in measured_maps())

    def _quiet_judge(self, p: store.Project):
        """A judge for reading verdicts, or None while the setup is not finished."""
        try:
            return self.judge(p.folder, self.emulator())
        except Exception:
            return None

    def _verdict(self, judge, run) -> dict | None:
        if judge is None:
            return None
        try:
            return judge.verdict(run)
        except Exception:
            return None

    def _best_verified(self, p: store.Project, judge) -> dict | None:
        try:
            judged = {f.stem for f in (p.folder / "verdicts").glob("*.json")}
        except OSError:
            return None
        if not judged or judge is None:
            return None
        for path in p.files():
            if store.run_id(path) in judged and (store.read(p.folder / "verdicts" / f"{store.run_id(path)}.json") or {}).get("verdict") == "verified":
                try:
                    run = runs.load(path)
                except (ValueError, KeyError, OSError):
                    continue
                if (self._verdict(judge, run) or {}).get("verdict") == "verified":
                    return self._summary(p, run, "runs", judge)
        return None

    # ---- runs
    def _crossings(self, p: store.Project, run: runs.Run, v: dict | None) -> list[float]:
        if run.driver == "instant":
            return []  # The debug switch skips laps rather than recording crossings.
        if v and v.get("verdict") == "verified" and v.get("crossings"):
            return [float(c) for c in v["crossings"][:run.laps]]
        return run.crossings[:run.laps]

    def _record_attempt(self, p: store.Project, run_id: str, v: dict) -> None:
        store.record_attempt(p.folder, run_id, v)

    def _last_attempt(self, p: store.Project, run_id: str) -> dict | None:
        return store.last_attempt(p.folder, run_id)

    def _has_usable_way(self, p: store.Project, run_id: str, v: dict | None) -> bool:
        way_file = p.folder / "paths" / f"{run_id}.bin"
        try:
            if way_file.is_file() and way_file.stat().st_size >= 8:
                return True
        except OSError:
            pass
        if v and v.get("trace"):
            trace_file = p.folder / "traces" / f"{run_id}.bin"
            try:
                if trace_file.is_file() and trace_file.stat().st_size > 0:
                    return True
            except OSError:
                pass
        return False

    def _summary(self, p: store.Project, run: runs.Run, place: str, judge) -> dict:
        v = self._verdict(judge, run)
        crossings = self._crossings(p, run, v)
        whole = len(crossings) >= run.laps
        attempt = self._last_attempt(p, run.id) or {}
        instant_finish = attempt.get("frame") if run.driver == "instant" and run.laps == 5 and attempt.get("kind") == "glitch" else None
        end = crossings[-1] if whole else instant_finish
        cut = [0, *(ceil(c) for c in crossings)]
        return dict(id=run.id, time=times.total(ceil(end)) if end is not None else None, frames=ceil(end) if end is not None else None,
                    exact=end, laps=times.laps(crossings) if whole else [], lap_frames=[b - a for a, b in zip(cut, cut[1:])] if whole else [],
                    source=run.source, made=run.made,
                    verdict=v.get("verdict") if v else None, reason=v.get("reason") if v else None, verified=bool(v) and v.get("verdict") == "verified",
                    old_verdict=p.said(run.id) if judge is not None and v is None else None, counted=run.id not in p.uncounted() and (v or {}).get("verdict") != "refused", place=place,
                    last_attempt=self._last_attempt(p, run.id))

    def runs_picker(self, id_: str, q: str = "", ready_only: str = "", limit: int = 50, after: str = "") -> dict:
        """Searchable run picker across the project with comparison-readiness and verified vs estimated time distinction."""
        p = self.project_object(id_)
        needle = (q or "").strip().lower()
        only_ready = str(ready_only).lower() in ("1", "true", "yes")
        every = [(f, "runs") for f in p.files()] + [(f, "uploads") for f in p.held()]
        judge = self._quiet_judge(p)
        matched = []
        for f, place in every:
            try:
                run = runs.load(f)
            except (ValueError, KeyError, OSError, zlib.error):
                item = dict(id=store.run_id(f), time=None, frames=None, exact=None, time_kind=None, source="this file cannot be read",
                            made="", verdict=None, verified=False, old_verdict=None, counted=False, place=place,
                            comparable=False, not_comparable_reason="This run file cannot be read")
            else:
                v = self._verdict(judge, run)
                crossings = self._crossings(p, run, v)
                whole = len(crossings) >= run.laps
                attempt = self._last_attempt(p, run.id) or {}
                instant_finish = attempt.get("frame") if run.driver == "instant" and run.laps == 5 and attempt.get("kind") == "glitch" else None
                end = crossings[-1] if whole else instant_finish
                verified = bool(v) and v.get("verdict") == "verified"
                has_way = self._has_usable_way(p, run.id, v)
                comparable = whole and has_way
                if not whole:
                    reason = "This run is missing lap crossings"
                elif not has_way:
                    reason = "This run has no saved path or game trace yet: judge it first"
                else:
                    reason = None
                item = dict(id=run.id, time=times.total(ceil(end)) if end is not None else None, frames=ceil(end) if end is not None else None,
                            exact=end, time_kind=("verified" if verified else "estimated") if end is not None else None,
                            source=run.source, made=run.made, verdict=v.get("verdict") if v else None, verified=verified,
                            old_verdict=p.said(run.id) if judge is not None and v is None else None,
                            counted=run.id not in p.uncounted() and (v or {}).get("verdict") != "refused",
                            place=place, comparable=comparable, not_comparable_reason=reason)
            if only_ready and not item["comparable"]:
                continue
            if needle:
                haystack = " ".join(str(item.get(k) or "") for k in ("id", "source", "time", "verdict", "place")).lower()
                if needle not in haystack:
                    continue
            matched.append(item)
        start = 0
        if after:
            start = next((i + 1 for i, item in enumerate(matched) if item["id"] == after), None)
            if start is None:
                raise Problem("unknown-run", "There is no run with the name given in 'after'", 404)
        page = matched[start:start + limit]
        return dict(items=page, total=len(matched), next=page[-1]["id"] if page and start + limit < len(matched) else None, query=q or "")

    def runs(self, id_: str, limit: int = 50, after: str = "") -> dict:
        p = self.project_object(id_)
        every = [(f, "runs") for f in p.files()] + [(f, "uploads") for f in p.held()]
        start = 0
        if after:
            start = next((i + 1 for i, (f, _) in enumerate(every) if store.run_id(f) == after), None)
            if start is None:
                raise Problem("unknown-run", "There is no run with the name given in 'after'", 404)
        judge, items = self._quiet_judge(p), []
        for f, place in every[start:start + limit]:
            try:
                items.append(self._summary(p, runs.load(f), place, judge))
            except (ValueError, KeyError, OSError, zlib.error):
                items.append(dict(id=store.run_id(f), time=None, frames=None, exact=None, laps=[], lap_frames=[], source="this file cannot be read", made="", verdict=None, reason=None,
                                  verified=False, old_verdict=None, counted=False, place=place, last_attempt=None))
        return dict(items=items, total=len(every), next=items[-1]["id"] if items and start + limit < len(every) else None)

    def _find(self, id_: str, run_id: str) -> tuple[store.Project, runs.Run, str]:
        p = self.project_object(id_)
        try:
            path, run = p.find(run_id)
        except FileNotFoundError:
            raise Problem("unknown-run", "There is no such run in this project", 404) from None
        except (ValueError, KeyError, zlib.error):
            raise Problem("unknown-run", "There is no such run, or its file cannot be read", 404) from None
        return p, run, path.parent.name

    def run(self, id_: str, run_id: str) -> dict:
        p, run, place = self._find(id_, run_id)
        judge = self._quiet_judge(p)
        return dict(self._summary(p, run, place, judge), project=p.id, parent=run.parent, wait=run.wait, check=self._verdict(judge, run),
                    has_way=p.path(run.id) is not None)

    def run_file(self, id_: str, run_id: str) -> tuple[str, bytes]:
        p, run, _ = self._find(id_, run_id)
        path, _ = p.find(run_id)
        return f"{run.map}-{run.driver}-{path.stem}.json", path.read_bytes()

    def _way(self, p: store.Project, run: runs.Run, judge) -> np.ndarray | None:
        """x, y (quarter pixels), speed and flags of every frame from GO on; from the run's file, or from what the judge saw."""
        way = p.path(run.id)
        if way is not None and len(way):
            return way
        try:
            trace = judge.trace(run) if judge else None
        except Exception:
            return None
        if trace is None or not len(trace):
            return None
        t = np.asarray(trace).astype("i8")
        if t[0, 0] > 0:
            t = np.concatenate([t[:1], t])          # row 0 is GO itself
        return np.stack([(t[:, 1] >> 14).clip(0, 65535), (t[:, 2] >> 14).clip(0, 65535), t[:, 5].clip(0, 65535), ((t[:, 7] & 255) == 0x12).astype("i8")], 1).astype("<u2")

    def path(self, id_: str, run_id: str) -> dict:
        p, run, _ = self._find(id_, run_id)
        way = self._way(p, run, self._quiet_judge(p))
        if way is None:
            raise Problem("no-way", "The way of this run is not known yet: judge it first", 404)
        return dict(run=run.id, columns=["x", "y", "speed", "flags"], points=[[x / 4, y / 4, int(v), int(f)] for x, y, v, f in way.tolist()])

    def compare(self, id_: str, a: str, b: str) -> dict:
        out = []
        for run_id in (a, b):
            p, run, _ = self._find(id_, run_id)
            judge = self._quiet_judge(p)
            way, crossings = self._way(p, run, judge), self._crossings(p, run, self._verdict(judge, run))
            if way is None or len(crossings) < run.laps:
                raise Problem("no-way", f"Run {run.id} cannot be compared yet: judge it first", 409)
            out.append((run, way, crossings, self._summary(p, run, "", judge)))
        (_, wa, ca, sa), (_, wb, cb, sb) = out
        got = compare(wa, ca, wb, cb)
        total = got["total"]
        said = "At the finish the second run is " + ("exactly as fast as the first." if total == 0 else f"{times.gap(abs(total))} {'slower' if total > 0 else 'faster'} than the first.")
        return dict(a=sa, b=sb, text=said, **got)

    def potential(self, id_: str) -> dict:
        """The sum of the fastest tenths of a lap over all runs that the judge has verified, against the best of them. Only what the game did counts, never our copy."""
        p = self.project_object(id_)
        judge = self._quiet_judge(p)
        seen = []
        for f in p.files():
            if (store.read(p.folder / "verdicts" / f"{store.run_id(f)}.json") or {}).get("verdict") != "verified":
                continue
            try:
                run = runs.load(f)
                v = self._verdict(judge, run)
                if not v or v.get("verdict") != "verified":
                    continue
                trace = np.asarray(judge.trace(run)).astype("i8")
                if trace[0, 0] > 0:
                    trace = np.concatenate([trace[:1], trace])
                way = np.stack([trace[:, 1] >> 14, trace[:, 2] >> 14], 1).astype("f8")
                seen.append((float(v["crossings"][run.laps - 1]), run.id, way, [float(c) for c in v["crossings"][:run.laps]]))
            except (ValueError, KeyError, OSError, IndexError, TypeError, zlib.error):
                continue
        out = dict(runs=len(seen), best=None, ideal_frames=None, ideal_time=None, less_frames=None, less_seconds=None, places=[], text="")
        if not seen:
            return dict(out, text="No run of this project has been verified by the game yet, so there is nothing to add up.")
        exact, best_id, way, crossings = min(seen, key=lambda s: s[0])
        table = {}
        for _, run_id, other, cuts in seen:
            key = (judge.version if hasattr(judge, "version") else "", best_id, run_id)
            if key not in self._pieces:
                self._pieces[key] = pieces(way, crossings, other, cuts)
            table[run_id] = self._pieces[key]
        own, lowest = table[best_id], []
        for i, mine in enumerate(own):
            got = [(t[i], run_id) for run_id, t in table.items() if i < len(t) and t[i] is not None]
            lowest.append(min(got + ([(mine, best_id)] if mine is not None else []), default=(None, None)))
        lost = [(mine - low, i, run_id) for i, (mine, (low, run_id)) in enumerate(zip(own, lowest)) if mine is not None and low is not None and mine > low]
        less = sum(x[0] for x in lost)
        ideal = exact - less
        places = [dict(lap=i // 10 + 1, tenth=i % 10 + 1, lost_frames=round(d, 2), lost_seconds=round(d * times.SECONDS, 3), fastest_run=run_id) for d, i, run_id in
                  sorted(lost, reverse=True)[:10] if d >= 0.005]
        best = self._summary(p, p.find(best_id)[1], "runs", judge)
        said = (f"Only one run has been verified, so there is nothing to put together yet: this needs at least two." if len(seen) < 2 else
                f"If every tenth of a lap were as fast as the fastest ever seen: {times.total(ceil(ideal))}, {times.gap(less)} less than the best run.")
        return dict(out, best=best, ideal_frames=round(ideal, 2), ideal_time=times.total(ceil(ideal)), less_frames=round(less, 2), less_seconds=round(less * times.SECONDS, 3),
                    places=places, text=said)

    # ---- the queue, and the four kinds of drivers side by side (C3, C4)
    def queue_facts(self) -> dict:
        names = {p.id: p for p in store.Project.all(self.data)}
        out = []
        for item in list(self.queue.items):
            p = names.get(item["project"])
            title = f"{maps.MAPS[p.info['map']].name}, {maps.DRIVERS[p.info['driver']].name}, {p.info['laps']} laps" if p else item["project"]
            out.append(dict(id=item["id"], project=item["project"], name=title, minutes=item["minutes"], share=item["share"], state=item["state"],
                            used=round(item["used"], 2), text=item["text"]))
        return dict(on=self.queue.on, message=self.queue.message, items=out)

    def queue_set(self, want: str) -> dict:
        if want == "start":
            self.queue.start()
        elif want == "stop":
            self.queue.stop()
        else:
            raise Problem("choice", "want is start or stop")
        return self.queue_facts()

    def queue_add(self, project: str, minutes, share=None) -> dict:
        item = self.queue.add(project, minutes, share)
        return dict(self.queue_facts(), item=item["id"])

    def queue_item(self, item: str, want: str) -> dict:
        if want == "skip":
            self.queue.skip(item)
        elif want == "remove":
            self.queue.remove(item)
        else:
            raise Problem("choice", "want is skip or remove")
        return self.queue_facts()

    def _four(self, map_: str) -> list[tuple[str, str]]:
        """One driver of each of the four kinds (drivers of a kind drive exactly alike), one that can be searched."""
        out = {}
        for key, d in maps.DRIVERS.items():
            if d.kind not in out and search_refusal(key, map_) is None:
                out[d.kind] = key
        return list(out.items())

    def drivers_start(self, map_: str, laps=5, minutes=None, share=None) -> dict:
        """Projects for the four kinds on this map, each put into the queue with exactly the same minutes and share. The queue starts when the user says so."""
        if map_ not in maps.MAPS:
            raise Problem("choice", "Choose a map")
        if why := search_refusal(next((k for k in maps.DRIVERS if search_refusal(k) is None), ""), map_):
            raise Problem("not-possible", why, 409)
        share = self._share(share) if share not in (None, "") else store.settings(self.data)["share"]
        try:
            minutes, laps = float(minutes), int(laps)
            if not 0.01 <= minutes <= 1e5:
                raise ValueError
        except (TypeError, ValueError):
            raise Problem("choice", "Give the number of minutes that each of the four gets, and 1 to 5 laps") from None
        projects = [self.new_project(map_, driver, laps)["id"] for _, driver in self._four(map_)]
        for item in [i for i in self.queue.items if i["project"] in projects and i["state"] == "waiting"]:
            self.queue.remove(item["id"])               # an entry that still waits would give one of the four more time than the others
        for project in projects:
            self.queue.add(project, minutes, share)
        return dict(self.drivers(map_, laps), id=f"{map_}/{laps}")

    def drivers(self, map_: str, laps=5) -> dict:
        if map_ not in maps.MAPS or str(laps) not in ("1", "2", "3", "4", "5"):
            raise Problem("choice", "Choose a map and 1 to 5 laps")
        have = {p.id: p for p in store.Project.all(self.data)}
        rows = []
        for kind, driver in self._four(map_):
            p = have.get(f"{map_}-{driver}-{int(laps)}")
            row = dict(kind=kind, driver=driver, driver_name=maps.DRIVERS[driver].name, project=p.id if p else None, best=None, behind_frames=None, behind_seconds=None,
                       queue=None, searched_seconds=0)
            if p:
                row["best"] = self._best_verified(p, self._quiet_judge(p))
                row["searched_seconds"] = round((store.read(p.folder / "search.json", {}) or {}).get("spent", 0))
                row["queue"] = next((i["state"] for i in reversed(self.queue.items) if i["project"] == p.id), None)
            rows.append(row)
        fastest = min((r["best"]["frames"] for r in rows if r["best"]), default=None)
        for r in rows:
            if r["best"]:
                r["behind_frames"] = r["best"]["frames"] - fastest
                r["behind_seconds"] = round(r["behind_frames"] * times.SECONDS, 3)
        return dict(map=map_, map_name=maps.MAPS[map_].name, laps=int(laps), judge_can_confirm=map_ in measured_maps(), rows=rows,
                    text="One attempt each does not decide small differences: the search is partly chance, and a second attempt may turn a few frames round.")

    # ---- judging, uploads, own drive, watching
    def _judged(self, job, p: store.Project, run: runs.Run, judge, text: str = "The real game drives the run twice (about a minute or two)") -> dict:
        """Lets the judge drive the run and files it by the answer."""
        if run.driver in maps.KARTS:                   # such a race never counts beside the normal ones, so the judge is not asked; the real game only gives the time
            job.say("The real game drives the run once")
            run, verdict, way = drive(run, Starts(self.data / "starts", self.emulator(), job.say))
            p.put_path(run.id, way)
            p.hold(run)
            self._record_attempt(p, run.id, verdict)
            p.log("refused", verdict["reason"], id=run.id, frame=verdict.get("frame"))
            return dict(run=run.id, verdict=verdict)
        job.say(text)
        v = judge.check(run)
        if job.cancelled.is_set() and v.get("verdict") != "verified":      # a verdict that came all the same is on the disk, so the run is filed by it
            return dict(run=run.id, verdict=v)
        self._record_attempt(p, run.id, v)
        if v.get("verdict") == "verified":
            crossings = [float(c) for c in v["crossings"][:run.laps]]
            if [ceil(c) for c in run.crossings[:run.laps]] != [ceil(c) for c in crossings]:
                run = replace(run, crossings=crossings)
            if p.path(run.id) is None:
                way = self._way(p, run, judge)
                if way is not None:
                    p.put_path(run.id, way)
            p.add(run)
            p.log("verified", f"The real game drove {v.get('time', run.time)} twice, once from power-on ({run.source})", id=run.id)
        elif v.get("verdict") == "refused":
            if not self._known(p, run.id):              # a run of the search stays where it is, so that a new judge finds it again
                p.hold(run)
            p.log("refused", f"A run was refused: {v.get('reason')}", id=run.id, frame=v.get("frame"))
        else:
            p.log("trouble", f"A check did not work: {v.get('reason')}", id=run.id)
        return dict(run=run.id, verdict=v)

    def check(self, id_: str, run_id: str) -> dict:
        p, run, _ = self._find(id_, run_id)
        em = self.emulator()
        judge = self.judge(p.folder, em)
        return self.jobs.start("check", lambda job: self._judged(job, p, run, judge), "Judging a run", p.id, run.id, em).facts()

    def _unjudged(self, p: store.Project, judge) -> list[str]:
        """The runs about which no verdict holds, the fastest first."""
        if p.info["driver"] in maps.KARTS:
            return [store.run_id(f) for f in p.files() + p.held()
                    if (store.last_attempt(p.folder, store.run_id(f)) or {}).get("kind") != "glitch"]
        out = []
        for f in p.files() + p.held():
            id_ = store.run_id(f)
            if p.said(id_) is not None:             # only then is it worth looking whether that still holds
                try:
                    if self._verdict(judge, runs.load(f)):
                        continue
                except (ValueError, KeyError, OSError):
                    continue
            out.append(id_)
        return out

    def unjudged(self, id_: str) -> int:
        p = self.project_object(id_)
        judge = self._quiet_judge(p)
        return len(self._unjudged(p, judge)) if judge else 0

    def check_all(self, id_: str) -> dict:
        """One job that judges, one after the other, every run that has no verdict. It goes on after a refusal and can be cancelled."""
        p = self.project_object(id_)
        em = self.emulator()
        judge = self.judge(p.folder, em)
        ids = self._unjudged(p, judge)
        if not ids:
            raise Problem("nothing", "Every run of this project is judged already", 409)

        def work(job):
            count, in_a_row = dict(verified=0, refused=0, trouble=0), 0
            for n, run_id in enumerate(ids, 1):
                text = f"Judging run {n} of {len(ids)}; so far {count['verified']} verified, {count['refused']} refused"
                job.say(text)
                try:
                    _, run = p.find(run_id)
                except (OSError, ValueError, KeyError):
                    continue
                if self._verdict(judge, run):       # the search has judged it meanwhile
                    continue
                v = self._judged(job, p, run, judge, text)["verdict"]
                kind = v.get("verdict") if v.get("verdict") in ("verified", "refused") else "trouble"
                count[kind] += 1
                in_a_row = in_a_row + 1 if kind == "trouble" else 0
                if in_a_row >= TROUBLES and not job.cancelled.is_set():
                    raise Problem("trouble", f"The check did not work {TROUBLES} times in a row ({v.get('reason')}). Nothing is known about the runs that are left", 409)
            return dict(total=len(ids), **count)
        return self.jobs.start("check-all", work, "Judging all runs that are not judged", p.id, None, em).facts()

    def _known(self, p: store.Project, run_id: str) -> bool:
        return any((p.folder / "runs").glob(f"*-{run_id}.json"))

    def _same_race(self, p: store.Project, run: runs.Run, frames: int) -> runs.Run | None:
        """A run of the project with the same buttons up to the finish. (What is pressed after it does not count, so a movie may bring other bytes there.)
        frames: driven until the finish. A kept run is named by the game's count, which is one more if the kart was carried over the line."""
        for f in p.files() + p.held():
            if f.name.split("-")[0] in (str(frames), str(frames + 1), "open"):
                try:
                    old = runs.load(f)
                except (ValueError, OSError):
                    continue
                if old.wait == run.wait and old.countdown == run.countdown and old.buttons[:frames] == run.buttons[:frames]:
                    return old
        return None

    def _matches(self, p: store.Project, map_: str, driver: str, laps: int) -> None:
        same_kind = maps.DRIVERS[driver].kind == maps.DRIVERS[p.info["driver"]].kind
        if map_ != p.info["map"] or not same_kind or laps != p.info["laps"]:
            raise Problem("other-race", f"This run is {maps.MAPS[map_].name} with {maps.DRIVERS[driver].name}, {laps} laps; the project is {maps.MAPS[p.info['map']].name} with "
                          f"{maps.DRIVERS[p.info['driver']].name}, {p.info['laps']} laps. Make a project for it on the Choose page")

    def upload(self, id_: str, data: bytes) -> dict:
        """A run file or a BizHawk movie from anybody. Nothing in it is believed; the real game decides."""
        p = self.project_object(id_)
        if data[:2] == b"PK" and p.info["driver"] in maps.KARTS:
            raise Problem("bad-movie", "Movies with a glitch driver cannot be read: they are too long and need both controllers. Upload the run file (.json) of this tool")
        if not data:
            raise Problem("no-file", "No file was sent: choose a run file (.json) or a BizHawk movie (.bk2)")
        return self._upload_movie(p, data) if data[:2] == b"PK" else self._upload_run(p, self._read_run(data), "uploaded run file")

    def _read_run(self, data: bytes) -> runs.Run:
        if len(data) > MAX_RUN_FILE:
            raise Problem("too-large", "This file is far too large for a run file", 413)
        try:
            return runs.imported(data.decode("utf-8-sig"))
        except (ValueError, OverflowError) as error:
            why = f" ({error})" if not isinstance(error, (json.JSONDecodeError, UnicodeDecodeError)) else ""
            raise Problem("bad-file", f"This is not a run file of this tool (.json) and not a BizHawk movie (.bk2){why}") from None

    def _upload_run(self, p: store.Project, run: runs.Run, source: str) -> dict:
        self._matches(p, run.map, run.driver, run.laps)
        if run.driver != p.info["driver"]:
            run = runs.Run(run.map, p.info["driver"], run.laps, run.countdown, run.buttons, [], source=source, wait=run.wait)
        else:
            run = replace(run, source=source)
        if not self._known(p, run.id):
            p.hold(run)
        try:
            return dict(run=run.id, job=self.check(p.id, run.id), note=None)
        except Problem as problem:
            if problem.code not in ("busy", "setup"):
                raise
            return dict(run=run.id, job=None, note=f"The run is kept, but not judged yet. {problem.text}. Judge it on the Results page later")

    def _upload_movie(self, p: store.Project, data: bytes) -> dict:
        em = self.emulator()
        try:
            got = movie.read(data, hashlib.sha1(Path(em.rom).read_bytes()).hexdigest())
        except ValueError as error:
            raise Problem("bad-movie", str(error)) from None
        judge = self.judge(p.folder, em)

        def work(job):
            try:
                race = movie.race(got.words, em, p.info["laps"], job.say)
            except ValueError as error:
                raise Problem("bad-movie", str(error)) from None
            self._matches(p, race["map"], race["driver"], p.info["laps"])
            run = runs.Run(race["map"], p.info["driver"], p.info["laps"], race["countdown"], race["buttons"], [], source="BizHawk movie")
            run = self._same_race(p, run, race["frames"]) or run
            if not self._known(p, run.id):
                p.hold(run)
            out = self._judged(job, p, run, judge)
            return dict(out, movie_frames=race["frames"], note=self._movie_note(race, run, out["verdict"], judge))
        return dict(run=None, job=self.jobs.start("movie", work, "Reading a movie", p.id, None, em).facts(), note=None)

    def _movie_note(self, race: dict, run: runs.Run, v: dict, judge) -> str | None:
        """Did the race go from our own start as it went in the movie?"""
        try:
            trace = judge.trace(run)
        except Exception:
            trace = None
        differs = None
        if trace is not None:
            for row, (x, y) in zip(np.asarray(trace).astype("i8")[1:], race["positions"]):        # row 0 of the trace is GO itself
                if (int(row[1]) & 0xFFFFFFFF, int(row[2]) & 0xFFFFFFFF) != (x, y):
                    differs = int(row[0])
                    break
        finish = v.get("driven") if v.get("verdict") == "verified" else None        # not "frames": a lap that ends while the kart is carried counts one more
        if differs is None and finish in (None, race["frames"]):
            return None
        return (f"From the tool's own start the race goes differently from the movie" + (f" from frame {differs} on" if differs is not None else "") +
                f": in the movie it finishes after {race['frames']} frames" + (f", from our start after {finish}" if finish else "") +
                ". Thwomps and other chance things depend on the time spent in the menus")

    def earlier(self, id_: str) -> list[dict]:
        """Runs of other projects that can be taken over: same map, drivers of the same kind, at least as many laps."""
        p = self.project_object(id_)
        kind = maps.DRIVERS[p.info["driver"]].kind
        out = []
        for other in store.Project.all(self.data):
            if other.id != p.id and other.info["map"] == p.info["map"] and maps.DRIVERS[other.info["driver"]].kind == kind and other.info["laps"] >= p.info["laps"]:
                best = other.best()
                if best:
                    out.append(dict(project=other.id, run=best.id, time=best.time if best.crossings else None, driver=maps.DRIVERS[best.driver].name, laps=best.laps, source=best.source))
        return out

    def take(self, id_: str, from_project: str, run_id: str) -> dict:
        p = self.project_object(id_)
        other, run, _ = self._find(from_project, run_id)
        kinds = maps.DRIVERS[run.driver].kind, maps.DRIVERS[p.info["driver"]].kind
        if run.map != p.info["map"] or kinds[0] != kinds[1] or run.laps < p.info["laps"]:
            raise Problem("other-race", "This run cannot be taken over: it must be on the same map, with a driver of the same kind and at least as many laps")
        laps, buttons = p.info["laps"], run.buttons
        if laps < run.laps and len(run.crossings) >= laps:
            buttons = buttons[:ceil(run.crossings[laps - 1]) + 3]
        new = runs.Run(run.map, p.info["driver"], laps, run.countdown, buttons, [], source="", wait=run.wait)
        return self._upload_run(p, new, f"taken from the project {other.id}")

    def drive(self, id_: str, seconds=None) -> dict:
        p = self.project_object(id_)
        seconds, em = self._seconds(seconds) or LONGEST_WINDOW, self.emulator()
        judge = self.judge(p.folder, em)
        map_, driver, laps = p.info["map"], p.info["driver"], p.info["laps"]

        def work(job):
            job.say("Getting the start of the race")
            start = Starts(self.data / "starts", em, job.say).get(map_, driver)
            job.say("Click into the emulator window and press the space bar (gamepad: Start): then the countdown begins. The window closes by itself a few seconds after the finish")
            rows = em.drive(start.state, laps, seconds=seconds)
            job.say("Reading what you drove")
            run = runs.driven(map_, driver, laps, rows)
            if run is None:
                raise Problem("not-finished", "The race was not finished, so nothing is kept. Drive all laps and leave the window open until it closes by itself")
            frames = len(run.buttons)
            if any(w & maps.START for w, _ in rows[:runs.COUNTDOWN + frames]):
                raise Problem("paused", "The race was paused (Start). A run has no pause, so nothing is kept")
            if not self._known(p, run.id):
                p.hold(run)
            out = self._judged(job, p, run, judge)
            v = out["verdict"]
            note = None
            if v.get("verdict") == "verified" and v.get("driven") not in (None, frames):
                note = f"You finished after {frames} frames; the replay of your buttons finishes after {v['driven']} (Up and Down are not kept)"
            return dict(out, driven_frames=frames, note=note)
        return self.jobs.start("drive", work, "Your own drive", p.id, None, em).facts()

    @staticmethod
    def _seconds(seconds) -> float | None:
        """After so many seconds an emulator window is closed by itself; empty: it waits for the user (an hour at most)."""
        if seconds in (None, ""):
            return None
        try:
            v = float(seconds)
        except (TypeError, ValueError):
            v = 0
        if not 1 <= v <= 3600:
            raise Problem("choice", "seconds is a number from 1 to 3600")
        return v

    def watch(self, id_: str, run_id: str, seconds=None) -> dict:
        p, run, _ = self._find(id_, run_id)
        seconds, em = self._seconds(seconds) or LONGEST_WINDOW, self.emulator()

        def work(job):
            job.say("Getting the start of the race")
            start = Starts(self.data / "starts", em, job.say).get(run.map, run.driver, run.wait)
            job.say("The run plays in the emulator window. Close the window when you have seen enough")
            em.watch(run.words() + [0] * AFTER_FINISH, runs.COUNTDOWN, state=start.state, seconds=seconds)
            return dict(run=run.id)
        return self.jobs.start("watch", work, "Showing a run", p.id, run.id, em).facts()

    # ---- videos of a run: one with the controller and the lap times at the side, one without
    @staticmethod
    def _overlay(value) -> bool:
        """With the overlay, unless it is said otherwise."""
        if value in (None, "", True, "with"):
            return True
        if value in (False, "without"):
            return False
        raise Problem("choice", "overlay is with or without")

    def video_kind(self, id_: str, run_id: str) -> str | None:
        """with, or without, when this run has a saved video. with wins if both exist."""
        got = self.videos(id_, run_id)
        return "with" if got["with"] else "without" if got["without"] else None

    def videos(self, id_: str, run_id: str) -> dict:
        """Where the videos of a run lie; None where there is none."""
        p, run, _ = self._find(id_, run_id)
        out = {}
        for kind in ("with", "without"):                # by the number of the run: its time may have become known since
            path = max((self.data / "videos").glob(f"{p.id}-*-{run.id}-{kind}-overlay.mp4"), key=lambda f: f.stat().st_mtime, default=None)
            out[kind] = dict(file=str(path), bytes=path.stat().st_size) if path else None
        return out

    def video_file(self, id_: str, run_id: str, overlay=None) -> Path:
        got = self.videos(id_, run_id)["with" if self._overlay(overlay) else "without"]
        if not got:
            raise Problem("no-video", "There is no such video of this run yet. Export it first", 404)
        return Path(got["file"])

    def show_video(self, id_: str, run_id: str, overlay=None) -> dict:
        from kartsearch.platform.windows import film
        path = self.video_file(id_, run_id, overlay)
        film.show(path)
        return dict(file=str(path))

    def make_video(self, id_: str, run_id: str, overlay=None) -> dict:
        """The run as an MP4. First the emulator plays and records it, then the pictures are put together, with the overlay or without."""
        p, run, _ = self._find(id_, run_id)
        overlay, em = self._overlay(overlay), self.emulator()
        try:
            from kartsearch.platform.windows import film as recorder
            from kartsearch.video import film
        except ImportError:
            raise Problem("packages", "The Python package Pillow is missing. Close the tool and start start.cmd again: it installs what is missing", 409) from None

        def work(job):
            job.say("Getting the start of the race")
            start = Starts(self.data / "starts", em, job.say).get(run.map, run.driver, run.wait)
            words = run.words() + [0] * AFTER_VIDEO
            if shutil.disk_usage(self.data).free < 3 << 30:
                raise Problem("disk", "There is too little space on the disk of the data folder: an export needs 3 GB for a while")
            far = lambda step, i: job.say(step + ("" if i is None else f" ({100 * i // len(words)} %)"))
            got = recorder.record(em, words, start.state, lambda i: far("Step 1 of 2: BizHawk plays the run and records every frame", i))
            try:
                states, finish = film.panel_states(got["rows"], words, runs.COUNTDOWN, run.laps)
                time_ = f"{times.total(finish)}-{finish}".replace("'", "m").replace('"', "s") if finish else "open"
                kind = "with" if overlay else "without"
                out, old = self.data / "videos" / f"{p.id}-{time_}-{run.id}-{kind}-overlay.mp4", self.videos(id_, run_id)[kind]
                if old and not _free(Path(old["file"])):        # a player has it open: the new one goes beside it
                    out = out.with_name(f"{p.id}-{time_}-{time.strftime('%Y%m%d%H%M%S')}-{run.id}-{kind}-overlay.mp4")
                step = "Step 2 of 2: adding the controller and the lap times" if overlay else "Step 2 of 2: making the video"
                by = film.make(got["pictures"], states, got["sound"], got["lead"], run.laps, out, got["folder"], recorder.encode, lambda i: far(step, i), film.find_ffmpeg(), overlay)
                for other in out.parent.glob(f"{p.id}-*-{run.id}-{kind}-overlay.mp4"):
                    if other != out:
                        with suppress(OSError):
                            other.unlink()
            finally:
                shutil.rmtree(got["folder"], ignore_errors=True)
            note = None if finish else "The game did not count a finish in this run, so the video shows no total time"
            return dict(run=run.id, video=dict(file=str(out), bytes=out.stat().st_size, encoder=by, overlay=overlay, finish=finish), note=note)
        return self.jobs.start("video", work, "Making a video", p.id, run.id, em).facts()

    def movie(self, id_: str, run_id: str) -> tuple[str, bytes]:
        """The run as a BizHawk movie from power-on."""
        p, run, _ = self._find(id_, run_id)
        em = self.emulator()
        start = Starts(self.data / "starts", _NotYet(em)).get(run.map, run.driver, run.wait)
        words = list(start.way) + run.words() + [0] * AFTER_FINISH
        return f"{run.map}-{run.driver}-{run.frames if run.crossings else 'open'}-{run.id}.bk2", movie.write(words, hashlib.sha1(Path(em.rom).read_bytes()).hexdigest())

    # ---- the search
    def search(self, id_: str, want: str, share=None, minutes=None) -> dict:
        p = self.project_object(id_)
        if want not in ("run", "pause", "stop", "learn", "adaptive"):
            raise Problem("choice", "Choose run, learn, adaptive, pause or stop")
        way = want if want in ("learn", "adaptive") else "mixture"
        if want in ("learn", "adaptive"):
            want = "run"
        ask = dict(want=want)
        if share not in (None, ""):
            ask["share"] = self._share(share)
        if want == "run":
            if why := search_refusal(p.info["driver"], p.info["map"]):
                raise Problem("not-possible", why, 409)
            setup = self.setup()
            if not setup["ready"]:
                raise Problem("setup", "The search cannot start yet. " + "; ".join(setup["missing"]), 409)
            try:
                minutes = float(minutes) if minutes not in (None, "") else None
                if minutes is not None and not 0 <= minutes <= 1e7:
                    raise ValueError
            except (TypeError, ValueError):
                raise Problem("choice", "The time limit is a number of minutes, or empty for none") from None
            ask = dict(dict(share=p.control()["share"]), **ask, minutes=minutes or None, until=None, way=way)
            with self._gpu_lock:                                        # one at a time: a second request must not take the search that the first one starts for the one that ends
                current = self.searches.state(p)
                if current["state"] == "stopping":       # first let it end, then start anew
                    self.searches.wait_for_end(p.id)
                self._require_card_free(allow_project=p.id)
                if current["state"] in ("starting", "running", "pausing", "paused"):
                    ask["way"] = current["way"]
                p.ask(**ask)
                self.searches.start(p)
        else:
            if want == "pause" and self.searches.state(p)["state"] not in ("starting", "running", "pausing", "paused"):
                raise Problem("not-running", "No search is running for this project", 409)
            p.ask(**ask)
        return self.searches.state(p)

    def shortcuts(self, id_: str) -> dict:
        """The places where a shortcut might be on this map, as the search has listed and tried them. looked: false while nobody has."""
        got = store.read(self.project_object(id_).folder / "shortcuts.json")
        keys = ("at", "to", "pixels", "saves", "frames", "nothing", "possible", "said", "won", "with", "searches", "seconds")
        return dict(looked=isinstance(got, list), places=[{k: place.get(k) for k in keys} for place in got if isinstance(place, dict)] if isinstance(got, list) else [])

    def log(self, id_: str, limit: int = 100) -> dict:
        return dict(items=self.project_object(id_).lines(limit))

    def best_marks(self, id_: str) -> list[tuple[float, float]]:
        """Best finishes from the project's log, for the progress graph."""
        return self.project_object(id_).best_times()

    def lines(self, id_: str) -> dict:
        """What is being tried right now and the best run so far, as lines on the map (pixels of map.png)."""
        p = self.project_object(id_)
        state = self.searches.state(p)
        tried = []
        if state["state"] in ("running", "pausing", "paused"):
            for line in state.get("lines") or []:
                tried.append([[x / 4, y / 4] for x, y in line])
        best, way = p.best(), None
        if best:
            way = p.path(best.id)
        at = (state.get("job") or {}).get("at") if state["state"] in ("running", "pausing", "paused") else None
        places = self._thwomps(p)
        laps = [thwomps.laps_through(place, way[:, :2] / 4, best.crossings) if way is not None else [] for place in places]
        return dict(state=state["state"], lines=tried, at=at, best=(way[:, :2] / 4).tolist() if way is not None else [], best_run=best.id if best else None,
                    thwomps=[dict(at=list(place), laps=n) for place, n in zip(places, laps)])

    def _thwomps(self, p: store.Project) -> list[tuple[int, int]]:
        """Where the Thwomps of the project's map stand. They are read from the user's ROM."""
        key = ("thwomps", p.info["map"])
        if key not in self._cache:
            try:
                got = thwomps.places(Path(self.emulator().rom).read_bytes(), p.info["map"])
            except (Problem, OSError, IndexError):          # no ROM is chosen yet
                return []
            self._cache[key] = got
        return self._cache[key]

    def _map_file(self, p: store.Project) -> Path:
        try:
            start = Starts(self.data / "starts", _NotYet(self.emulator())).get(p.info["map"], p.info["driver"])
        except Problem:
            raise Problem("no-map", "The picture of the map is made when the first run of this project is judged or its search starts", 404) from None
        return start.picture

    def has_map(self, id_: str) -> bool:
        try:
            self._map_file(self.project_object(id_))
            return True
        except Problem:
            return False

    def map_png(self, id_: str) -> bytes:
        """The map with its Thwomps, without any run."""
        p = self.project_object(id_)
        data, places = self._map_file(p).read_bytes(), self._thwomps(p)
        if not places:
            return data
        pixels = picture.read_png(data)
        picture.thwomps(pixels, places, [picture.CLEAR] * len(places))
        return picture.png(pixels, 1)

    def picture_png(self, id_: str) -> bytes:
        """The map with the best run (white), the lines being tried now (yellow) and the Thwomps drawn into it: pink where the best run goes through from lap 2 on, else grey."""
        p = self.project_object(id_)
        file = self._map_file(p)
        key = ("map", str(file), file.stat().st_mtime_ns)
        if key not in self._cache:
            self._cache[key] = picture.read_png(file.read_bytes())
        pixels, got = self._cache[key].copy(), self.lines(id_)
        if got["best"]:
            picture.line(pixels, got["best"], (0, 0, 0), 5)
            picture.line(pixels, got["best"], (255, 255, 255), 3)
        for line in got["lines"]:
            picture.line(pixels, line, (255, 230, 0), 2)
        picture.thwomps(pixels, [t["at"] for t in got["thwomps"]], [picture.IN_THE_WAY if t["laps"] else picture.CLEAR for t in got["thwomps"]])
        if got["at"]:
            x, y = got["at"]
            picture.line(pixels, [(x - 9, y), (x + 9, y)], (255, 0, 0), 5)
            picture.line(pixels, [(x, y - 9), (x, y + 9)], (255, 0, 0), 5)
        return picture.png(pixels, 1)

    # ---- jobs
    def job(self, id_: str) -> dict:
        return self.jobs.get(id_).facts()

    def all_jobs(self) -> dict:
        return dict(items=[j.facts() for j in reversed(list(self.jobs.all.values()))])

    def cancel(self, id_: str) -> dict:
        return self.jobs.cancel(id_).facts()
