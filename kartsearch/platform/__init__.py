"""What depends on the computer: the graphics card (nvidia/) and the operating system (windows/). Another system or card gets a folder of its own here, and a line below."""
from __future__ import annotations

import os


def card():
    """The module for this computer's graphics card. It must offer what nvidia/card.py offers: Card, free, give_back, full, lost and facts."""
    from kartsearch.platform.nvidia import card
    return card


class Parent:
    """The program that started us, or another one: is it still there? It is held by its handle, so that a new program with the same number is no mistake."""

    def __init__(self, pid: int):
        self.pid, self.handle = pid, None
        if os.name == "nt":
            import ctypes
            self.system = ctypes.WinDLL("kernel32")
            self.system.OpenProcess.restype = ctypes.c_void_p
            self.system.WaitForSingleObject.argtypes = ctypes.c_void_p, ctypes.c_uint32
            self.handle = self.system.OpenProcess(0x100000, False, pid)         # SYNCHRONIZE

    def alive(self) -> bool:
        if os.name == "nt":
            return bool(self.handle) and self.system.WaitForSingleObject(self.handle, 0) == 0x102       # still running
        try:
            os.kill(self.pid, 0)
            return True
        except OSError:
            return False


def only_one(path):
    """Holds a file for us alone until this program ends, however it ends. None: another program holds it."""
    file = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        return None
    return file
