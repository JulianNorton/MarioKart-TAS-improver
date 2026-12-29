"""What an export of a video needs from Windows: BizHawk that records, the video encoder that is part of Windows, and the Explorer.

This stands apart from emulator.py and player.lua on purpose: those two belong to the judge, and a change there would make every verdict old."""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

from kartsearch.platform.windows import emulator as windows

HERE = Path(__file__).resolve().parent
TAIL = 10                       # frames that are played after the last picture, so that all of the sound is written


def record(em, words, state, say=lambda frame: None) -> dict:
    """Step one: plays `words` from `state` (file, map number, driver number), as fast as the computer can. say(frame) hears how far it is, and may stop it with an exception.
    Gives pictures (one PNG for every frame), rows (frame, buttons that the game read, lap counter, the game's total after laps 1 to 5), sound (a WAV file), lead (so many frames of sound come before the run;
    after it come TAIL or more) and folder, which the caller removes."""
    out = em.work / f"film-{time.strftime('%H%M%S')}-{time.perf_counter_ns() % 10 ** 9:09}"
    (out / "SNES/SaveRAM").mkdir(parents=True)
    try:
        paths = [{"Type": t, "Path": (out / "SNES").as_posix() if t == "Base" else p, "System": "SNES"} for t, p in windows.FOLDERS.items()]
        paths += [{"Type": t, "Path": out.as_posix(), "System": "Global_NULL"} for t in windows.SHARED]
        settings = windows.SETTINGS | {"PathEntries": {"Paths": paths, "UseRecentForRoms": False, "LastRomPath": "."}}
        (out / "config.ini").write_text(json.dumps(settings, indent=1), encoding="utf-8")
        (out / "words.txt").write_text("\n".join(map(str, words)) + "\n")
        (out / "job.lua").write_text(f'return {{state="countdown.State", map={state[1]}, driver={state[2]}, tail={TAIL}}}\n')
        shutil.copyfile(state[0], out / "countdown.State")
        shutil.copyfile(HERE / "film.lua", out / "script.lua")
        (out / "run.lua").write_text('JOB = "."\ndofile("script.lua")\n')
        look = subprocess.STARTUPINFO()
        look.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        look.wShowWindow = 7                            # minimized, and the window in front stays in front
        clean = {k: v for k, v in os.environ.items() if not k.upper().startswith(("COR_", "CORECLR_", "COMPLUS_", "DOTNET_"))}
        process = subprocess.Popen([str(em.exe), f"--config={out / 'config.ini'}", f"--lua={out / 'run.lua'}", "--dump-type=wave", f"--dump-name={out / 'sound.wav'}", str(em.rom)],
                                   cwd=em.folder, startupinfo=look, env=clean)
        em.running.append(process)                      # so that em.stop() ends it like any other
        if em.leash:
            ctypes.windll.kernel32.AssignProcessToJobObject(wintypes.HANDLE(em.leash), wintypes.HANDLE(int(process._handle)))
        try:
            _wait(process, out, say)
        finally:
            em._end(process)
        status = (out / "status.txt").read_text(errors="replace")
        if status != "done":
            raise windows.EmulatorError(f"BizHawk: {status}")
        rows = [tuple(map(int, line.split(","))) for line in (out / "film.csv").read_text().split()]
        pictures = [out / f"frame-{i:05d}.png" for i in range(1, len(words) + 1)]
        missing = [p.name for p in pictures if not p.exists()]
        if missing or len(rows) != len(words):
            raise windows.EmulatorError(f"BizHawk did not leave a picture of every frame ({len(missing)} of {len(words)} are missing)")
        return dict(pictures=pictures, rows=rows, sound=out / "sound.wav", lead=int((out / "lead.txt").read_text()), folder=out)
    except OSError as error:
        shutil.rmtree(out, ignore_errors=True)
        raise windows.EmulatorError(f"The recording did not work: {error}") from None
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise


def _wait(process, out: Path, say) -> None:
    """Until status.txt is there. A slow computer may take as long as it needs, as long as new frames come."""
    last, since, seen = None, time.monotonic(), False
    while not (out / "status.txt").exists() or not (out / "status.txt").stat().st_size:
        if process.poll() is not None:
            raise windows.EmulatorError("BizHawk: it was closed before it was done")
        time.sleep(.1)
        t = time.monotonic()
        try:
            now = (out / "alive.txt").read_text()
        except OSError:                                 # not there yet, or being written at this moment
            now = last
        say(int(now) if now else 0)
        if now and now != last:
            last, since, seen = now, t, True
        elif t - since > (windows.PATIENCE if seen else windows.FIRST):
            asks = [text for ask, text in windows.windows(process.pid) if ask]
            raise windows.EmulatorError(f"BizHawk showed no new frame for {t - since:.0f} seconds and was ended" + (f". It was waiting behind a window: \"{asks[0]}\"" if asks else ""))


ENCODE = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Media.Transcoding.MediaTranscoder, Windows.Media, ContentType=WindowsRuntime]
$null = [Windows.Media.MediaProperties.MediaEncodingProfile, Windows.Media, ContentType=WindowsRuntime]
$methods = [System.WindowsRuntimeSystemExtensions].GetMethods() | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
function Wait-Op($op, $type) {
  $m = $methods | ? { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
  $t = $m.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(); $t.Result
}
$source = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($args[0])) ([Windows.Storage.StorageFile])
$folder = Wait-Op ([Windows.Storage.StorageFolder]::GetFolderFromPathAsync((Split-Path $args[1]))) ([Windows.Storage.StorageFolder])
$target = Wait-Op ($folder.CreateFileAsync((Split-Path $args[1] -Leaf), 'ReplaceExisting')) ([Windows.Storage.StorageFile])
$mp4 = [Windows.Media.MediaProperties.MediaEncodingProfile]::CreateMp4('HD1080p')
$mp4.Video.Width = [int]$args[2]; $mp4.Video.Height = [int]$args[3]; $mp4.Video.Bitrate = 24000000
$mp4.Video.FrameRate.Numerator = [int]$args[4]; $mp4.Video.FrameRate.Denominator = [int]$args[5]
$mp4.Video.PixelAspectRatio.Numerator = 1; $mp4.Video.PixelAspectRatio.Denominator = 1
$coder = [Windows.Media.Transcoding.MediaTranscoder]::new()
$ready = Wait-Op ($coder.PrepareFileTranscodeAsync($source, $target, $mp4)) ([Windows.Media.Transcoding.PrepareTranscodeResult])
if (-not $ready.CanTranscode) { throw "cannot encode: $($ready.FailureReason)" }
$m = $methods | ? { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncActionWithProgress`1' } | Select-Object -First 1
$m.MakeGenericMethod([double]).Invoke($null, @($ready.TranscodeAsync())).Wait()
"""


def encode(avi: Path, mp4: Path, size: tuple[int, int], fps: tuple[int, int], say=lambda: None) -> None:
    """An AVI to an MP4, with what is part of Windows. say() is called now and then, and may stop it with an exception."""
    script, said = avi.with_suffix(".ps1"), avi.with_suffix(".txt")
    script.write_text(ENCODE, encoding="utf-8-sig")
    with open(said, "wb") as log:
        process = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), str(avi), str(mp4), *map(str, (*size, *fps))],
                                   stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            while process.poll() is None:
                say()
                time.sleep(.2)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(10)
    if process.returncode:
        raise RuntimeError("The video encoder of Windows did not work: " + " ".join(said.read_text(encoding="utf-8", errors="replace").split())[:400])


def show(file: Path) -> None:
    """Opens the folder in the Explorer, with the file marked."""
    subprocess.Popen(["explorer", f"/select,{file}"])
