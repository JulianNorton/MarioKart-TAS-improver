"""Step two of a video: the recorded pictures of a run become an MP4, with the controller and the lap times at their side or without.

    states = panel_states(rows, countdown, laps)
    make(pictures, states, sound, tail, out, work, encode, say)

The emulator only plays and records (platform/windows/film.py); everything is drawn here afterwards, which is much faster than drawing while it plays. With ffmpeg, only the panel is drawn
here, and ffmpeg scales the game and puts both together. Without it, whole pictures go into an AVI, which `encode` (the encoder of the operating system) turns into an MP4."""
from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from kartsearch.video import pad

FPS = (600988, 10000)           # of the console (NTSC)
SIZE, SMALLER = (2560, 1440), (1920, 1080)      # with ffmpeg, and without it: an AVI must stay under 2 GB
QUALITIES = (78, 65, 50, 35)     # of the pictures for the encoder of Windows, the best that fits
TOO_LONG = "This run is too long for the video encoder of Windows. Install ffmpeg (winget install Gyan.FFmpeg) and export again"
BITS = dict(B=15, Y=14, Select=13, Start=12, Up=11, Down=10, Left=9, Right=8, A=7, X=6, L=5, R=4)        # where a button stands in the word that the game reads
BACK, WHITE, GREY, BLACK, RED = (24, 24, 28), (255, 255, 255), (154, 154, 170), (0, 0, 0), (255, 64, 64)


def panel_states(rows, words, countdown: int, laps: int) -> tuple[list[tuple], int | None]:
    """What the panel shows in every frame: (race frame or None, presses per second, buttons, frames in which the game read something else than the run says, totals of the laps so far).
    rows: from the recorder. Also the race frame in which the last lap ended, or None."""
    out, presses, before, rate, differ, finish, totals = [], 0, 0, "-", 0, None, ()
    for (frame, word, lap, *sums), sent in zip(rows, words):
        race = frame - countdown
        differ += word != sent
        if finish is None and lap >= 128 + laps:
            finish = race
        if race > 0 and finish is None:
            presses += (word & ~before & 0xFFF0).bit_count()
            if race >= 60:                              # nothing is shown in the first second
                rate = str(int(presses / (race * .0166)))
        before = word
        done = min(max(lap - 128, 0), laps, 5)
        if len(totals) < done and sums[len(totals)] > (totals[-1] if totals else 0):
            totals += (sums[len(totals)],)
        out.append((None if race <= 0 else finish or race, rate, word, differ, totals))
    return out, finish


class Plain:
    """The game alone, in the same size as beside the panel."""

    def __init__(self, size):
        even = lambda v: round(v / 2) * 2               # what encoders want
        self.size = self.game = even(256 * 8 / 7 * size[1] / 224), size[1]


class Panel:
    """Draws the panel at the right side. All places are in 1/676 of its width, those of the 2560 x 1440 picture."""

    def __init__(self, size, art: Path, laps: int):
        width, height = self.size = size
        scale = min(height / 224, width / (348 * 8 / 7))                # a pixel of the console is 8/7 as wide as high
        self.game, self.wide, self.laps = (round(256 * 8 / 7 * scale), round(224 * scale)), round(92 * 8 / 7 * scale), laps
        self.left, self.top = (width - self.game[0] - self.wide) // 2, (height - self.game[1]) // 2
        self.unit = u = self.wide / 676
        self.at = round(26 * u), round(500 * u)
        box = round(624 * u), round(326 * u)
        load = lambda name: Image.open(art / f"{name}.png").convert("RGBA")
        self.base = load("base").resize(box, Image.LANCZOS)
        self.buttons = {name: load(name).resize(box, Image.LANCZOS) for name in BITS}
        self.letters = {c: load(f"g{ord(c)}") for c in pad.GLYPHS}
        self.fonts, self.sized, self.last = {}, {}, {}
        self.still = Image.new("RGB", (self.wide, self.game[1]), BACK)
        draw = ImageDraw.Draw(self.still)
        for x, y, w, h, color in ((138, 890, 400, 76, BLACK), (60, 1320, 556, 5, WHITE), (60, 1331, 556, 5, WHITE)):
            draw.rectangle((round(x * u), round(y * u), round((x + w) * u) - 1, round((y + h) * u) - 1), fill=color)
        self._letters(self.still, 166, 904, "LAP TIME", 6)
        self._letters(self.still, 56, 1364, "TOTAL", 4)
        self._words(draw, 312, "AVERAGE BUTTONS PER SECOND", 34, GREY)

    def _words(self, draw, y, text, size, color) -> None:
        if size not in self.fonts:
            try:
                self.fonts[size] = ImageFont.truetype("arialbd.ttf", max(1, round(size * self.unit)))
            except OSError:
                self.fonts[size] = ImageFont.load_default(max(1, round(size * self.unit)))
        draw.text((self.wide / 2, y * self.unit), text, font=self.fonts[size], fill=color, anchor="mm")

    def _letters(self, image, x, y, text, p) -> None:
        """In the blocky letters of the lap table; p: the size of one of their pixels."""
        for c in text:
            w = {"'": 2, '"': 5, " ": 3}.get(c, 7)
            if c != " ":
                key = c, p
                if key not in self.sized:
                    self.sized[key] = self.letters[c].resize((max(1, round((w + 2) * p * self.unit)), max(1, round(9 * p * self.unit))), Image.NEAREST)
                image.paste(self.sized[key], (round((x - p) * self.unit), round((y - p) * self.unit)), self.sized[key])
            x += (w + 1) * p

    def draw(self, state) -> Image.Image:
        race, rate, word, differ, totals = state
        got = self.last.get(state)
        if got is not None:
            return got
        image = self.still.copy()
        draw = ImageDraw.Draw(image)
        self._words(draw, 150, "COUNTDOWN" if race is None else "RACE FRAME", 34, GREY)
        if race is not None:
            self._words(draw, 212, str(race), 66, WHITE)
        self._words(draw, 374, rate, 66, WHITE)
        if differ:
            self._words(draw, 1420, f"differs: {differ}", 36, RED)
        clock = lambda t: f"{t // 6000}'{t // 100 % 60:02d}\"{t % 100:02d}"
        for k, total in enumerate(totals):
            self._letters(image, 80, 990 + k * 66, f"L{k + 1}", 7)
            self._letters(image, 262, 990 + k * 66, clock(total - (totals[k - 1] if k else 0)), 7)
        if len(totals) >= self.laps:
            self._letters(image, 262, 1352, clock(totals[-1]), 7)
        image.paste(self.base, self.at, self.base)
        for name, bit in BITS.items():
            if word >> bit & 1:
                image.paste(self.buttons[name], self.at, self.buttons[name])
        if len(self.last) > 8:                          # only a state that stays, as after the finish, comes again
            self.last = {}
        self.last[state] = image
        return image


# ---- sound
def read_sound(path: Path, frames: int, lead: int) -> tuple[int, int, bytes]:
    """(rate, channels, 16-bit samples) of exactly these frames. The run begins after `lead` frames. Do not count from the end: the emulator runs on for a moment until it is ended, never for
    equally long. The sizes in the header stay 0 when the emulator is ended, so they are not used."""
    raw = Path(path).read_bytes()
    channels, rate = struct.unpack_from("<HI", raw, raw.index(b"fmt ") + 10)
    data, block = raw[raw.index(b"data") + 8:], 2 * channels
    begin, wanted = round(lead * rate * FPS[1] / FPS[0]), round(frames * rate * FPS[1] / FPS[0])
    if len(data) < (begin + wanted) * block:
        raise RuntimeError(f"The sound is too short: {(len(data) // block - begin) / rate:.1f} of {wanted / rate:.1f} seconds")
    return rate, channels, data[begin * block:(begin + wanted) * block]


def chunk(tag: bytes, data: bytes) -> bytes:
    return tag + struct.pack("<I", len(data)) + data + b"\0" * (len(data) & 1)


def write_wav(path: Path, rate: int, channels: int, sound: bytes) -> None:
    body = b"WAVE" + chunk(b"fmt ", struct.pack("<HHIIHH", 1, channels, rate, rate * 2 * channels, 2 * channels, 16)) + chunk(b"data", sound)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


# ---- with ffmpeg
def find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found or not os.environ.get("LOCALAPPDATA"):
        return found
    winget = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WinGet"              # winget installs it there; a window that was open before does not find it yet
    return next((str(p) for p in (winget / "Links/ffmpeg.exe", *winget.glob("Packages/Gyan.FFmpeg*/*/bin/ffmpeg.exe")) if p.is_file()), None)


def _with_ffmpeg(ffmpeg: str, folder: Path, panel: Panel | Plain, states, sound: Path, out: Path, work: Path, say) -> str:
    hidden = dict(creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    fps, (w, h), (gw, gh) = f"{FPS[0]}/{FPS[1]}", panel.size, panel.game
    probe = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1", "-c:v", "h264_nvenc", "-f", "null", "-"]
    card = subprocess.run(probe, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=60, **hidden).returncode == 0
    codec = (["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "19", "-b:v", "0"] if card else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]) + ["-maxrate", "24M", "-bufsize", "48M"]
    # setsar: else the pixels of the console's picture make players squeeze the video
    plain = isinstance(panel, Plain)
    if plain:
        both, side = f"[0:v]scale={gw}:{gh}:flags=neighbor,setsar=1[v]", []
    else:
        both = f"[0:v]scale={gw}:{gh}:flags=neighbor,pad={w}:{h}:{panel.left}:{panel.top}:black[game];[game][1:v]overlay={panel.left + gw}:{panel.top}:shortest=1,setsar=1[v]"
        side = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{panel.wide}x{gh}", "-framerate", fps, "-i", "pipe:0"]
    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "warning", "-framerate", fps, "-start_number", "1", "-i", str(folder).replace("\\", "/").replace("%", "%%") + "/frame-%05d.png",
               *side, "-i", str(sound), "-filter_complex", both, "-map", "[v]", "-map", "1:a" if plain else "2:a",
               *codec, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "-frames:v", str(len(states)), str(out)]
    said = work / "ffmpeg.txt"
    trouble = lambda: RuntimeError("ffmpeg did not work: " + " ".join(said.read_text(encoding="utf-8", errors="replace").split())[-400:])
    with open(said, "wb") as log:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log, stderr=log, **hidden)
        try:
            for i, state in enumerate([] if plain else states):
                if i % 30 == 0:
                    say(i)
                process.stdin.write(panel.draw(state).tobytes())
            process.stdin.close()
            while True:
                say(None if plain else len(states))
                try:
                    process.wait(.5)
                    break
                except subprocess.TimeoutExpired:
                    pass
        except OSError:                                 # it ended before it had everything
            process.wait(10)
            raise trouble() from None
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(10)
    if process.returncode:
        raise trouble()
    return "ffmpeg, encoder of the graphics card" if card else "ffmpeg"


# ---- without ffmpeg
def write_avi(path: Path, jpegs, count: int, size, rate: int, channels: int, sound: bytes) -> None:
    """JPEG pictures and sound as an AVI, written piece by piece."""
    (width, height), block = size, 2 * channels
    total, largest = len(sound) // block, 0

    def stream(kind, handler, scale, speed, length, sample, form):
        head = struct.pack("<4s4sIHHIIIIIIiI4H", kind, handler, 0, 0, 0, 0, scale, speed, 0, length, 0, -1, sample, 0, 0, width if kind == b"vids" else 0, height if kind == b"vids" else 0)
        return chunk(b"LIST", b"strl" + chunk(b"strh", head) + chunk(b"strf", form))
    main = struct.pack("<14I", round(1e6 * FPS[1] / FPS[0]), 0, 0, 0x10, count, 0, 2, 0, width, height, 0, 0, 0, 0)
    head = chunk(b"LIST", b"hdrl" + chunk(b"avih", main)
                 + stream(b"vids", b"MJPG", FPS[1], FPS[0], count, 0, struct.pack("<IiiHH4sIiiII", 40, width, height, 1, 24, b"MJPG", width * height * 3, 0, 0, 0, 0))
                 + stream(b"auds", b"\0\0\0\0", block, rate * block, total, block, struct.pack("<HHIIHH", 1, channels, rate, rate * block, block, 16)))
    index, position, done = [], 4, 0
    with open(path, "wb") as f:
        f.write(b"RIFF\0\0\0\0AVI " + head)
        movie = f.tell()
        f.write(b"LIST\0\0\0\0movi")
        for i, jpeg in enumerate(jpegs, 1):
            largest, end = max(largest, len(jpeg)), round(total * i / count)
            for tag, data in ((b"00dc", jpeg), (b"01wb", sound[done * block:end * block])):
                index.append(struct.pack("<4sIII", tag, 0x10, position, len(data)))
                f.write(chunk(tag, data))
                position += 8 + len(data) + (len(data) & 1)
            done = end
            if position > 2 ** 31 - 2 ** 24:
                raise RuntimeError(TOO_LONG)
        ends = f.tell()
        f.write(chunk(b"idx1", b"".join(index)))
        # the sizes that are known only now: of the file, of the pictures' part, and of the largest picture (in the main header and in that of the pictures)
        for at, value in ((4, f.tell() - 8), (movie + 4, ends - movie - 8), (24 + 8 + 28, largest), (24 + 8 + 56 + 20 + 32, largest)):
            f.seek(at)
            f.write(struct.pack("<I", value))


def _without_ffmpeg(pictures, panel: Panel | Plain, states, sound, out: Path, work: Path, encode, say) -> str:
    def whole(picture, side, quality) -> bytes:
        with Image.open(picture) as raw:
            game = raw.convert("RGB").resize(panel.game, Image.NEAREST)
        canvas, data = game, io.BytesIO()
        if side:
            canvas = Image.new("RGB", panel.size, BLACK)
            canvas.paste(game, (panel.left, panel.top))
            canvas.paste(side, (panel.left + panel.game[0], panel.top))
        canvas.save(data, "JPEG", quality=quality, subsampling=2)
        return data.getvalue()

    side = lambda i: None if isinstance(panel, Plain) else panel.draw(states[i])
    some = [len(pictures) * (2 * k + 1) // 32 for k in range(16)]               # an AVI holds 2 GB: a long race gets a lower quality
    for quality in QUALITIES:
        if sum(len(whole(pictures[i], side(i), quality)) for i in some) / len(some) * len(pictures) + len(sound[2]) < 1.75e9:
            break
    else:
        raise RuntimeError(TOO_LONG)

    def jpegs():
        waiting = []
        with ThreadPoolExecutor(workers := min(8, os.cpu_count() or 4)) as pool:
            for i, picture in enumerate(pictures):
                if i % 30 == 0:
                    say(i)
                waiting.append(pool.submit(whole, picture, side(i), quality))
                if len(waiting) >= 3 * workers:
                    yield waiting.pop(0).result()
            yield from (w.result() for w in waiting)
    avi = work / "video.avi"
    write_avi(avi, jpegs(), len(pictures), panel.size, *sound)
    encode(avi, out, panel.size, FPS, lambda: say(len(states)))
    return "video encoder of Windows"


def make(pictures, states, sound: Path, lead: int, laps: int, out: Path, work: Path, encode, say=lambda frame: None, ffmpeg: str | None = None, overlay: bool = True) -> str:
    """Writes the video whole or not at all. say(frame) hears how far it is (None: it cannot be said), and may stop it with an exception. Gives the name of what encoded it."""
    rate, channels, samples = read_sound(sound, len(pictures), lead)
    size = SIZE if ffmpeg else SMALLER
    panel = Panel(size, pad.write(work / "pad"), laps) if overlay else Plain(size)
    part = work / "video.mp4"
    if ffmpeg:
        wav = work / "cut.wav"
        write_wav(wav, rate, channels, samples)
        by = _with_ffmpeg(ffmpeg, Path(pictures[0]).parent, panel, states, wav, part, work, say)
    else:
        by = _without_ffmpeg(pictures, panel, states, (rate, channels, samples), part, work, encode, say)
    if not part.is_file() or part.stat().st_size < 10000:
        raise RuntimeError("The encoder left no video")
    out.parent.mkdir(parents=True, exist_ok=True)
    os.replace(part, out)
    return by
