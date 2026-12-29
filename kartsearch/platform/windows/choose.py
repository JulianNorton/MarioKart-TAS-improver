"""The Windows window for choosing a file. PowerShell shows it, because not every Python comes with a library for windows."""
from __future__ import annotations

import subprocess

WHAT = {"rom": ("Choose your ROM of Super Mario Kart (US version)", "SNES ROM (*.sfc, *.smc)|*.sfc;*.smc|All files|*.*"),
        "emulator": ("Choose EmuHawk.exe in your folder of BizHawk 2.11.1", "BizHawk (EmuHawk.exe)|EmuHawk.exe")}
SHOW = """[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
$above = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true; ShowInTaskbar = $false }
$window = New-Object System.Windows.Forms.OpenFileDialog -Property @{ Title = '%s'; Filter = '%s' }
if ($window.ShowDialog($above) -eq 'OK') { [Console]::Write($window.FileName) }"""          # TopMost: else it opens behind the browser


def ask(what: str, limit: float = 600) -> str:
    """The path that the user chose, or "" if they closed the window."""
    got = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", SHOW % WHAT[what]], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=limit,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    if got.returncode or got.stderr.strip():
        raise OSError((got.stderr.strip().splitlines() or ["it did not open"])[0])
    return got.stdout.strip("\ufeff\r\n")
