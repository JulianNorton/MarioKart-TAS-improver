"""The user's own files: the ROM and the emulator. The page asks where they are; data/settings.json keeps it."""
from __future__ import annotations

import os
from pathlib import Path

from kartsearch.core import store


def _where(name: str, data: Path | None = None) -> Path:
    path = store.settings(data).get(name)
    if not path or not Path(path).exists():
        raise FileNotFoundError(f"The setup is not finished: {name} is missing")
    return Path(path)


def rom() -> bytes:
    return _where("rom").read_bytes()


def emulator(data: Path | None = None):
    """The emulator of this computer, with a folder of its own for this program's short-lived files."""
    from kartsearch.platform.windows.checked import Checked
    return Checked(_where("emulator", data), _where("rom", data), Path(data or store.folder()) / "work" / str(os.getpid()))
