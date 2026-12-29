"""BizHawk on Windows: starts the unmodified emulator with the unmodified game, in the background, and lets player.lua press the buttons.

    e = Emulator(folder of BizHawk, ROM, folder for its short-lived files)
    e.start(words)                      # plays the way through the menus: the countdown state, the map's picture data and the number of frames to GO
    e.play(words, go, state)            # plays all buttons: what the kart did in every frame from GO on, and the console's memory at GO
    e.race(words, go, finish, state)    # for the judge: all of the console's memory in every frame from GO to the finish
    e.watch(words, go, state)           # shows a run
    e.drive(state)                      # lets the user drive

A state is always given as (file, number of the map, number of the driver), so that player.lua can see whether it was really loaded.
bizhawk.json holds the hashes of all program files of this version (manifest.py makes it from an archive), and the names of its hotkeys, so that all of them can be switched off."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
COUNTDOWN = 163                 # frames before GO in which a run's buttons begin
ROM = "2ada8919688087be60a6a48cace8f877add60c45d2e5d09e2442faa55be62a49"      # SHA-256 of the US version
KNOWN = json.loads((HERE / "bizhawk.json").read_text(encoding="utf-8"))
VERSION = KNOWN["version"]
CORE = "Snes9x"
TRACE = "frame x_high x_low y_high y_low lap checkpoint speed way state".split()        # the columns of a trace of play()
LONG_WORK, LONG_FILE = 185, 255                        # letters in the path of the folder for short-lived files, and in that of a file. Tried: 190 and 255 work, 200 and 262 do not
PATIENCE, FIRST = 30, 90        # seconds without a new frame, and until the first one, before we believe that nothing will come any more
KEYS = "Up Down Left Right Select Start Y X B A L R".split()
PAD = {"P1 Left": "Left, J1 POV1L, X1 DpadLeft, X1 LStickLeft", "P1 Right": "Right, J1 POV1R, X1 DpadRight, X1 LStickRight", "P1 Y": "A, J1 B1, X1 X", "P1 X": "S, J1 B4, X1 Y",
       "P1 B": "Z, J1 B2, X1 A", "P1 A": "X, J1 B3, X1 B", "P1 L": "W, J1 B5, X1 LeftShoulder", "P1 R": "E, J1 B6, X1 RightShoulder"}      # BizHawk's usual keys, only those that a run knows
SILENT = {f"P{n} {k}": "" for n in (1, 2) for k in KEYS + ["Mouse Left", "Mouse Right", "Trigger", "Cursor", "Turbo", "Pause"]} | {"Reset": "", "Power": ""}
SNES = "BizHawk.Emulation.Cores.Nintendo.SNES9X.Snes9x"
SETTINGS = {
    "LastWrittenFrom": VERSION, "FirstBoot": False, "UpdateAutoCheckEnabled": False, "SkipOutdatedOsCheck": True, "SkipSuperuserPrivsCheck": True, "SkipRATelemetryWarning": True,
    "StartPaused": False, "RunInBackground": True, "SoundEnabled": False, "SpeedPercent": 3200, "PreferredCores": {"SNES": CORE}, "SkipWaterboxIntegrityChecks": False,
    "Rewind": {"UseCompression": False, "UseDelta": False, "Enabled": False, "AllowSlowStates": False, "BufferSize": 512, "UseFixedRewindInterval": False, "TargetFrameLength": 600,
               "TargetRewindInterval": 5, "AllowOutOfOrderStates": True, "BackingStore": 0},
    "CoreSyncSettings": {SNES: {"$type": f"{SNES}+SyncSettings, BizHawk.Emulation.Cores", "LeftPort": 1, "RightPort": 1}},
    # nothing from outside: no hotkeys, no second pad, no reset button, no cheats, no state that loads itself
    "HotkeyBindings": dict.fromkeys(KNOWN["hotkeys"], ""), "AcceptBackgroundInput": False, "AcceptBackgroundInputControllerOnly": False, "OpposingDirPolicy": 2,
    "AllTrollers": {"SNES Controller": SILENT}, "AllTrollersAutoFire": {"SNES Controller": {}}, "AllTrollersAnalog": {"SNES Controller": {}},
    "AutoLoadLastSaveSlot": False, "AutoSaveLastSaveSlot": False, "BackupSaveram": False, "RAAutostart": False, "RACheevosActive": False, "DontTryOtherCores": True,
    "Cheats": {"DisableOnLoad": True, "LoadFileByGame": False, "AutoSaveOnClose": False, "Recent": {"recentlist": [], "MAX_RECENT_FILES": 8, "AutoLoad": False, "Frozen": False}},
}
FOLDERS = {"Base": "./SNES", "ROM": "./ROM", "Savestates": "./State", "Save RAM": "./SaveRAM", "Screenshots": "./Screenshots", "Cheats": "./Cheats"}
SHARED = ("Base", "ROM", "Firmware", "Movies", "Movie backups", "A/V Dumps", "Tools", "Lua", "Watch (.wch)", "Debug Logs", "Macros", "Multi-Disk Bundles", "External Tools")


class EmulatorError(RuntimeError):
    """The emulator did not do its job. It says nothing about a run."""


_hashes: dict[Path, tuple] = {}


def sha256(path: Path) -> str:
    """The hash of a file. It is read again only when its size or date has changed."""
    path = Path(path)
    s = path.stat()
    known = _hashes.get(path)
    if not known or known[0] != (s.st_size, s.st_mtime_ns):
        with open(path, "rb") as f:
            known = _hashes[path] = (s.st_size, s.st_mtime_ns), hashlib.file_digest(f, "sha256").hexdigest()
    return known[1]


def _state(state) -> dict:
    """state: (file, map number, driver number)."""
    return dict(state="countdown.State", map=state[1], driver=state[2], files={"countdown.State": state[0]}) if state else {}


# ---- Windows
class _Limits(ctypes.Structure):         # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("sizes", ctypes.c_size_t * 2), ("active", wintypes.DWORD), ("affinity", ctypes.c_size_t),
                ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD), ("counters", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]


def _leash() -> int | None:
    """A Windows job: every program in it ends when this one ends, however that happens."""
    k = ctypes.WinDLL("kernel32")
    k.CreateJobObjectW.restype = wintypes.HANDLE
    job, limits = k.CreateJobObjectW(None, None), _Limits(flags=0x2000)
    return job if job and k.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(limits), ctypes.sizeof(limits)) else None


def alive(pid: int) -> bool:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    handle, code = k.OpenProcess(0x1000, False, pid), wintypes.DWORD()
    if not handle:
        return ctypes.get_last_error() == 5             # it runs, but belongs to somebody else
    try:
        return bool(k.GetExitCodeProcess(wintypes.HANDLE(handle), ctypes.byref(code))) and code.value == 259
    finally:
        k.CloseHandle(wintypes.HANDLE(handle))


def windows(pid: int) -> list[tuple[bool, str]]:
    """The open windows of a program that we started: is it a question that waits for an answer, and what is written in it."""
    u, out = ctypes.windll.user32, []
    each = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def text(window) -> str:
        size, buffer = ctypes.c_size_t(), ctypes.create_unicode_buffer(1000)
        u.SendMessageTimeoutW(wintypes.HWND(window), 0x0D, 1000, buffer, 2, 200, ctypes.byref(size))
        return " ".join(buffer.value.split())

    def top(window, _):
        owner, name = wintypes.DWORD(), ctypes.create_unicode_buffer(64)
        u.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
        if owner.value == pid and u.IsWindowVisible(wintypes.HWND(window)):
            u.GetClassNameW(wintypes.HWND(window), name, 64)
            parts = [text(window)]
            if name.value == "#32770":
                u.EnumChildWindows(wintypes.HWND(window), each(lambda child, _: parts.append(text(child)) or True), 0)
            out.append((name.value == "#32770", ": ".join(p for p in parts if p)[:600]))
        return True
    u.EnumWindows(each(top), 0)
    return out


class Emulator:
    def __init__(self, folder, rom, work):
        self.folder, self.rom, self.work = Path(folder).resolve(), Path(rom).resolve(), Path(work).resolve()
        self.exe, self.core = self.folder / "EmuHawk.exe", self.folder / "dll/snes9x.wbx.zst"
        self.running, self.leash = [], _leash()
        self.sweep()

    sha256 = staticmethod(sha256)

    # ---- the files
    def unknown(self) -> list[str]:
        """Program files of the emulator that are missing, changed, or not part of it."""
        here = {p.name: p for p in self.folder.glob("*") if p.suffix.lower() in (".exe", ".dll", ".config") and p.is_file()}
        here |= {f"dll/{p.relative_to(self.folder / 'dll').as_posix()}": p for p in (self.folder / "dll").rglob("*") if p.is_file()}
        return sorted(n for n in KNOWN["files"] if n not in here or sha256(here[n]) != KNOWN["files"][n]) + sorted(n for n in here if n not in KNOWN["files"] and n not in KNOWN["others"])

    def problems(self) -> list[str]:
        """What is wrong with the files, in words for the page. Empty: all is well."""
        out = []
        if not self.exe.is_file() or not self.core.is_file():
            out.append(f"There is no BizHawk {VERSION} in {self.folder} (EmuHawk.exe and dll/snes9x.wbx.zst)")
        elif bad := self.unknown():
            out.append(f"This is not an unchanged BizHawk {VERSION}: {', '.join(bad[:5])}{f' and {len(bad) - 5} more' if len(bad) > 5 else ''} in {self.folder}. Unpack the official archive into an empty folder")
        if not self.rom.is_file():
            out.append(f"There is no file {self.rom}")
        elif sha256(self.rom) != ROM:
            out.append(f"{self.rom.name} is not the US version of Super Mario Kart that this tool knows")
        if len(str(self.work)) > LONG_WORK:
            out.append(f"The path of the tool's data folder is too long for BizHawk, by {len(str(self.work)) - LONG_WORK} letters: {self.work.parent}. Move the tool to a folder with a shorter path")
        for path, add in ((self.rom, 0), (self.folder, 1 + max(map(len, KNOWN["files"])))):
            if len(str(path)) + add > LONG_FILE:
                out.append(f"This path is too long for BizHawk, by {len(str(path)) + add - LONG_FILE} letters: {path}. Move it to a folder with a shorter path")
        return out

    def facts(self) -> dict:
        """For the setup page, and for a verdict: what a run is driven with. The key changes when any of these files does."""
        problems = self.problems()
        rom = sha256(self.rom) if self.rom.is_file() else None
        key = hashlib.sha256(json.dumps([rom, ROM, KNOWN["files"], CORE, problems]).encode()).hexdigest()[:16]
        return dict(ok=not problems, problems=problems, emulator=f"BizHawk {VERSION}", core=CORE, folder=str(self.folder), files=len(KNOWN["files"]), rom=rom, rom_file=str(self.rom), key=key)

    # ---- a job
    def run_job(self, kind: str, words, show: bool = False, sound: bool = False, seconds: float | None = None, script: Path = HERE / "player.lua", keys: dict | None = None,
                files: dict | None = None, **job) -> Path:
        """One job. Gives the folder with what it left; whoever gets it removes it. seconds: end it then, without an error. files: copied into the folder first, by name.
        BizHawk runs a script in the script's own folder. So the script and all files lie there, and Lua only sees their bare names: it could not open a path with letters of another alphabet."""
        out = self.work / f"{kind}-{time.strftime('%H%M%S')}-{time.perf_counter_ns() % 10 ** 9:09}"
        (out / "SNES/SaveRAM").mkdir(parents=True)              # empty: the game begins without save data, as from the shop
        settings = SETTINGS | {"SoundEnabled": sound}
        if keys:
            settings |= {"AllTrollers": {"SNES Controller": SILENT | keys}}
        paths = [{"Type": t, "Path": (out / "SNES").as_posix() if t == "Base" else p, "System": "SNES"} for t, p in FOLDERS.items()]
        settings["PathEntries"] = {"Paths": paths + [{"Type": t, "Path": out.as_posix(), "System": "Global_NULL"} for t in SHARED], "UseRecentForRoms": False, "LastRomPath": "."}
        (out / "config.ini").write_text(json.dumps(settings, indent=1), encoding="utf-8")
        (out / "words.txt").write_text("\n".join(map(str, words)) + "\n")
        lua = lambda v: "{" + ",".join(map(str, v)) + "}" if isinstance(v, (list, tuple)) else json.dumps(v)
        (out / "job.lua").write_text("return {" + ", ".join(f"{k}={lua(v)}" for k, v in (dict(job, kind=kind)).items() if v is not None) + "}\n", encoding="utf-8")
        for name, source in {**(files or {}), "script.lua": script}.items():
            shutil.copyfile(source, out / name)
        (out / "run.lua").write_text('JOB = "."\ndofile("script.lua")\n', encoding="utf-8")
        look = subprocess.STARTUPINFO()
        look.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        look.wShowWindow = 1 if show else 7                     # 7: minimized, and the window in front stays in front
        clean = {k: v for k, v in os.environ.items() if not k.upper().startswith(("COR_", "CORECLR_", "COMPLUS_", "DOTNET_"))}       # these would load foreign code into the emulator
        try:
            process = subprocess.Popen([str(self.exe), f"--config={out / 'config.ini'}", f"--lua={out / 'run.lua'}", str(self.rom)], cwd=self.folder, startupinfo=look, env=clean)
            self.running.append(process)
            if self.leash:
                ctypes.windll.kernel32.AssignProcessToJobObject(wintypes.HANDLE(self.leash), wintypes.HANDLE(int(process._handle)))
            try:
                self._wait(process, out, show, seconds)
            finally:
                self._end(process)
            status = (out / "status.txt").read_text(errors="replace") if (out / "status.txt").exists() else "it was closed before it was done"
            if status != "done" and (status.startswith("error") or not show and not seconds):
                raise EmulatorError(f"BizHawk: {status}")
            return out
        except OSError as error:
            shutil.rmtree(out, ignore_errors=True)
            raise EmulatorError(f"BizHawk could not be started: {error}") from None
        except BaseException:
            shutil.rmtree(out, ignore_errors=True)
            raise

    def _wait(self, process, out: Path, show: bool, seconds: float | None) -> None:
        """Until the emulator is done. A slow computer may take as long as it needs, as long as new frames come."""
        last, began, looked, seen = None, time.monotonic(), 0.0, False
        since = began
        while True:
            try:
                process.wait(.1)
                return
            except subprocess.TimeoutExpired:
                pass
            t = time.monotonic()
            if seconds and t - began > seconds:
                return
            try:
                now = (out / "alive.txt").stat().st_mtime_ns
            except OSError:
                now = last
            if now != last:
                last, since, seen = now, t, True
                continue
            if show and seen or t - since < 5 or t - looked < 1:                # the user may take a break; a window that asks something is looked for after five seconds
                continue
            looked, there = t, windows(process.pid)
            if t - since > (PATIENCE if seen else FIRST) or not show and any(asks for asks, _ in there):
                said = [text for asks, text in sorted(there, reverse=True) if asks or not text.startswith(("Super Mario Kart", "BizHawk", "Lua Console"))]
                raise EmulatorError(f"BizHawk showed no new frame for {t - since:.0f} seconds and was ended. " +
                                    (f"It was waiting behind a window: \"{said[0]}\"" if said else "Perhaps it was waiting behind a window, or the computer was asleep"))

    def _end(self, process) -> None:
        if process.poll() is None:
            process.kill()
            process.wait(10)
        if process in self.running:
            self.running.remove(process)

    def stop(self) -> None:
        """Ends the emulators that this object started, and only those."""
        for process in list(self.running):
            self._end(process)

    def start(self, way) -> dict:
        """way: the buttons from power-on until the map is chosen. Gives frames (from there to GO), map and driver numbers, and the files."""
        out = self.run_job("start", way, countdown=COUNTDOWN)
        frames, map_, driver = map(int, (out / "start.txt").read_text().split())
        return dict(frames=frames, map=map_, driver=driver, state=out / "countdown.State", vram=out / "vram.bin", cgram=out / "cgram.bin", folder=out)

    def play(self, words, go: int, state=None, shots=(), after: int | None = None) -> dict:
        """words: all buttons, from power-on or from `state`; `go` of them come before GO. Gives the trace from GO on (rows as in TRACE), the memory at GO and the pictures."""
        out = self.run_job("play", words, go=go, **_state(state), shots=list(shots), after=after)
        rows = [tuple(map(int, line.split(","))) for line in (out / "trace.csv").read_text().split()]
        return dict(trace=rows, ram=(out / "go.ram").read_bytes(), result=out / "result.png" if after else None, shots=[out / f"shot-{n}.png" for n in shots], folder=out)

    def race(self, words, go: int, finish: int, state=None, after: int = 600, picture: bool = False) -> dict:
        """For the judge. Plays until the lap counter shows `finish` (or the buttons end), then presses nothing for `after` frames, so that the game writes its record list. Gives
        memory: for every frame from GO on the 256-byte pages of work RAM (page 0-511) and cartridge RAM (512-519) that have changed, the first frame whole,
        ram, cart: both after these frames, facts: what the emulator says about itself, and hashes of all of the console's memories, picture: a PNG of the screen after these frames."""
        out = self.run_job("race", words, go=go, finish=finish, after=after, picture=picture or None, **_state(state))
        try:
            facts = dict(line.split("\t", 1) for line in (out / "facts.txt").read_text(encoding="utf-8").splitlines())
            return dict(picture=(out / "result.png").read_bytes() if picture else None, memory=(out / "memory.bin").read_bytes(), facts=facts, ram=(out / "after.ram").read_bytes(), cart=(out / "after.cart").read_bytes())
        except (OSError, ValueError) as error:
            raise EmulatorError(f"BizHawk did not leave its files: {error}") from None
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def watch(self, words, go: int, state=None, fast_until: int | None = None, seconds: float | None = None) -> None:
        """Shows a run at normal speed in a window. Returns when the window is closed, or after so many seconds."""
        shutil.rmtree(self.run_job("play", words, show=True, sound=True, seconds=seconds, go=go, **_state(state), watch=True, fast_until=fast_until), ignore_errors=True)

    def drive(self, state, laps: int = 5, seconds: float | None = None, test=None) -> list[tuple[int, int]]:
        """Somebody drives, from the countdown state on, with the keys of their own BizHawk. Gives (buttons, lap counter) of every frame, also when the window was closed early or after so many
        seconds. test: buttons that are pressed instead, at full speed and in a minimized window."""
        try:
            own = json.loads((self.folder / "config.ini").read_text(encoding="utf-8"))["AllTrollers"]["SNES Controller"]
            keys = {k: str(own.get(k) or v) for k, v in PAD.items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            keys = PAD
        out = self.run_job("drive", test or [], show=test is None, sound=test is None, seconds=seconds, keys=keys if test is None else None, laps=laps, test=test is not None or None, **_state(state))
        lines = (out / "driven.csv").read_text().split("\n")[:-1] if (out / "driven.csv").exists() else []
        shutil.rmtree(out, ignore_errors=True)
        return [tuple(map(int, line.split(",")))[1:] for line in lines if line.count(",") == 2]

    def sweep(self) -> None:
        """Removes what programs left behind that did not end well: the folder `work` holds one folder for every program, named by its number."""
        for folder in self.work.parent.glob("*") if self.work.parent.name == "work" else ():
            if folder.name.isdigit() and folder != self.work and not alive(int(folder.name)):
                shutil.rmtree(folder, ignore_errors=True)

    def clean(self) -> None:
        """Removes the short-lived files."""
        shutil.rmtree(self.work, ignore_errors=True)
