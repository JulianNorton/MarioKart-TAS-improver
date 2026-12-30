"""BizHawk movies (.bk2): a zip file with "Header.txt" and "Input Log.txt", one line of buttons for every frame from power-on.

    m = read(data, rom_sha1)            # the buttons of a movie from a stranger, checked; ValueError says in words what is wrong
    data = write(words, rom_sha1)       # a movie that BizHawk 2.11.1 plays with its Snes9x core
    race(m.words, emulator, laps)       # where the race is in these buttons: the emulator plays them and looks

Buttons are words as the game reads them (core/maps.py). Only the Snes9x core can be used: a movie plays only in the core that recorded it, and BizHawk's other
SNES core stops at a window that asks for a chip file.

BizHawk runs BOOT frames before a script of ours can press anything, and a movie counts them too. So a movie has them in front of the buttons that the judge pressed: without
them all of it is a frame early, the game's chance (the Thwomps) comes out differently, and the kart may leave its line."""
from __future__ import annotations

import io
import json
import shutil
import zipfile
import zlib
from typing import NamedTuple

from kartsearch import APP_NAME
from kartsearch.core import maps
from kartsearch.core.runs import COUNTDOWN

# the buttons of a pad in the order of a movie's line: name, letter, bit of the game's word
PAD = (("Up", "U", maps.UP), ("Down", "D", maps.DOWN), ("Left", "L", maps.LEFT), ("Right", "R", maps.RIGHT), ("Select", "s", maps.SELECT), ("Start", "S", maps.START),
       ("Y", "Y", 0x4000), ("B", "B", maps.B), ("X", "X", 0x40), ("A", "A", maps.A), ("L", "l", maps.L), ("R", "r", maps.R))
CORE = "Snes9x"
BOOT = 1
SYNC = {"o": {"$type": "BizHawk.Emulation.Cores.Nintendo.SNES9X.Snes9x+SyncSettings, BizHawk.Emulation.Cores", "LeftPort": 1, "RightPort": 1}}
MAX_FILE, MAX_ENTRIES, MAX_UNPACKED, MAX_FRAMES = 5 << 20, 32, 16 << 20, 60000


class Movie(NamedTuple):
    words: list[int]        # the buttons of the first pad, frame by frame from power-on, the BOOT frames too
    header: dict


def _entry(z: zipfile.ZipFile, name: str, limit: int) -> str:
    info = z.getinfo(name)
    if info.file_size > limit:
        raise ValueError(f"'{name}' in the movie is far too large")
    with z.open(info) as f:
        data = f.read(limit + 1)
    if len(data) > limit:           # the size that the zip file claims can be a lie
        raise ValueError(f"'{name}' in the movie is far too large")
    return data.decode("utf-8-sig", "replace")


def _unzip(data: bytes) -> tuple[str, str]:
    """Header and input log of a movie. Nothing is ever unpacked to the disk."""
    if len(data) > MAX_FILE:
        raise ValueError("The movie file is far too large")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [i.filename for i in z.infolist()]
            if len(names) > MAX_ENTRIES or len(set(names)) != len(names) or any(i.flag_bits & 1 for i in z.infolist()) \
                    or any(n.startswith("/") or ".." in n or "\\" in n or ":" in n for n in names):
                raise ValueError("This zip file is not a normal movie: too many files, odd names or a password")
            if "Header.txt" not in names or "Input Log.txt" not in names:
                raise ValueError("This is not a BizHawk movie (.bk2): 'Header.txt' or 'Input Log.txt' is missing")
            return _entry(z, "Header.txt", 1 << 16), _entry(z, "Input Log.txt", MAX_UNPACKED)
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, EOFError, KeyError):
        raise ValueError("This is not a BizHawk movie (.bk2): the zip file is damaged") from None


def read(data: bytes, rom_sha1: str | None = None) -> Movie:
    head, log = _unzip(data)
    header = dict(line.strip().split(" ", 1) for line in head.splitlines() if " " in line.strip())
    if not header.get("MovieVersion", "").startswith("BizHawk"):
        raise ValueError("This is not a BizHawk movie")
    if header.get("Platform") != "SNES":
        raise ValueError("This movie is not of a Super Nintendo game")
    if header.get("Core") != CORE:
        raise ValueError(f"This movie was made with another core of the emulator ({header.get('Core', 'not named')[:40]}). A movie plays only in the core that made it, and this tool uses {CORE}. "
                         f"In BizHawk: Config > Preferred Cores > SNES > {CORE}, then record again")
    if header.get("StartsFromSavestate", "").lower() == "true":
        raise ValueError("This movie begins from a savestate. Only movies that begin at power-on can be used (File > Movie > Record Movie, record from: Power-On)")
    if header.get("StartsFromSaveram", "").lower() == "true":
        raise ValueError("This movie begins with saved game data. Only movies that begin at power-on with an empty cartridge memory can be used")
    sha1 = header.get("SHA1", "").upper()
    if sha1 and rom_sha1:
        if sha1 != rom_sha1.upper():
            raise ValueError("This movie was made with another game or another version of it than your ROM (US version of Super Mario Kart)")
    elif "super mario kart" not in header.get("GameName", "").lower():
        raise ValueError("This movie does not say that it is of Super Mario Kart")

    lines = log.splitlines()
    key = next((line for line in lines if line.startswith("LogKey:")), None)
    if key is None:
        raise ValueError("The movie's input log has no line that names its columns")
    groups = [g.split("|")[:-1] for g in key[len("LogKey:"):].split("#")[1:]]
    first = next((i for i, g in enumerate(groups) if {f"P1 {n}" for n, *_ in PAD} == set(g)), None)
    if first is None:
        raise ValueError("Controller 1 of this movie is not a normal SNES pad")
    bit = [dict((f"P1 {n}", b) for n, _, b in PAD)[name] for name in groups[first]]
    words = []
    for line in lines:
        if not line.startswith("|"):
            continue
        fields = line.split("|")[1:-1]
        if len(fields) != len(groups) or len(fields[first]) != len(bit):
            raise ValueError(f"Frame {len(words) + 1} of the movie's input log cannot be read")
        for names, field in zip(groups, fields):
            if any(c != "." and n in ("Reset", "Power") for n, c in zip(names, field)):
                raise ValueError(f"The movie presses Reset or Power in frame {len(words) + 1}")
        words.append(sum(b for b, c in zip(bit, fields[first]) if c != "."))
        if len(words) > MAX_FRAMES:
            raise ValueError(f"The movie is longer than {MAX_FRAMES} frames (16 minutes). Record only the menus and the race")
    if not words:
        raise ValueError("The movie has no frames")
    return Movie(words, header)


def write(words, rom_sha1: str) -> bytes:
    """A movie from power-on with these buttons on controller 1. words: as the emulator gets them from us, so the BOOT frames are put in front."""
    header = dict(MovieVersion="BizHawk v2.0.0", Author=APP_NAME, emuVersion="Version 2.11.1", OriginalEmuVersion="Version 2.11.1", Platform="SNES",
                  GameName="Super Mario Kart (USA)", SHA1=rom_sha1.upper(), Core=CORE, rerecordCount=0)
    words = list(words)  # Inspecting the pads must not consume an input iterator.
    pads = 2 if any(w > 0xFFFF for w in words) else 1           # pad 1 + 65536 * pad 2: only the way to the glitch driver uses the second one
    key = "LogKey:#Reset|Power|" + "".join("#" + "".join(f"P{i + 1} {n}|" for n, *_ in PAD) for i in range(pads))
    log = ["[Input]", key] + ["|..|" + "".join("".join(c if w >> 16 * i & b else "." for _, c, b in PAD) + "|" for i in range(pads)) for w in [0] * BOOT + list(words)] + ["[/Input]"]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Header.txt", "".join(f"{k} {v}\n" for k, v in header.items()))
        z.writestr("SyncSettings.json", json.dumps(SYNC))
        z.writestr("Input Log.txt", "\n".join(log) + "\n")
    return out.getvalue()


def clock(ram: bytes) -> int:
    """How many frames the race clock of the game shows. It is kept as decimal digits, in ten thousandths of a second; a frame is 166 of them."""
    bcd = lambda b: (b >> 4) * 10 + (b & 15)
    units = bcd(ram[0x104]) * 600000 + bcd(ram[0x102]) * 10000 + bcd(ram[0x101]) * 100 + bcd(ram[0x100])
    return round(units / 166)


def _play(emulator, words, go: int) -> dict:
    got = emulator.play(words, go)
    if got.get("folder"):
        shutil.rmtree(got["folder"], ignore_errors=True)
    return got


def race(words: list[int], emulator, laps: int = 5, say=lambda text: None) -> dict:
    """The emulator plays the movie. Gives the map and the driver, where GO is, the buttons of the countdown and of the race, the finish, and the way of the kart."""
    words = words[BOOT:]
    say("The emulator plays the movie to find the race in it")
    trace = _play(emulator, words, 0)["trace"]                      # rows: frame, x high, x low, y high, y low, lap counter ...; here from power-on
    found = None
    for i in range(1, len(trace)):
        if trace[i][5] == 128 and trace[i - 1][5] == 127:           # over the start line, shortly after GO
            for r in trace[i:]:
                if r[5] >= 128 + laps:
                    found = (trace[i][0], r[0])
                    break
                if r[5] < 127:                                      # the race was left
                    break
        if found:
            break
    if not found:
        raise ValueError(f"The movie does not finish a race of {laps} laps: it must begin at power-on, choose a time trial in the menus and drive to the finish")
    inside, finish = found
    say("Finding the frame of GO")
    elapsed = clock(_play(emulator, words[:inside], inside)["ram"])
    go = inside - elapsed + 1
    if not COUNTDOWN <= go < inside:
        raise ValueError("The race in this movie does not begin like a time trial (its clock does not fit)")
    ram = _play(emulator, words[:go], go)["ram"]
    if clock(ram) != 1:
        raise ValueError("The race clock of this movie does not run evenly (a paused race?), so GO cannot be found")
    map_ = next((k for k, m in maps.MAPS.items() if m.number == ram[0x124]), None)
    driver = next((k for k, d in maps.DRIVERS.items() if d.number == ram[0x1012]), None)
    if map_ is None or driver is None:
        raise ValueError("The movie's race is on a map or with a driver that the tool does not know")
    frames = finish - go
    used = words[go - COUNTDOWN:finish]
    if any(w & maps.START for w in used):
        raise ValueError("The movie pauses the race (Start). A run has no pause; record again without it")
    pads = bytes(maps.pad(w) for w in words[go - COUNTDOWN:finish])
    return dict(map=map_, driver=driver, go=go, frames=frames, countdown=pads[:COUNTDOWN], buttons=pads[COUNTDOWN:],
                positions=[(r[1] << 16 | r[2], r[3] << 16 | r[4]) for r in trace if go < r[0] <= finish])
