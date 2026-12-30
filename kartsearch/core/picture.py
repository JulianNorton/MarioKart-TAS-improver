"""The map as a picture, drawn from the console's picture memory. It is made on the user's computer and stays there."""
from __future__ import annotations

import struct
import zlib

import numpy as np


def png(pixels: np.ndarray, level: int = 9) -> bytes:
    """[y][x][red, green, blue] as a PNG file."""
    height, width, _ = pixels.shape
    raw = np.concatenate([np.zeros((height, 1), "u1"), pixels.astype("u1").reshape(height, -1)], 1).tobytes()
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(raw, level)) + part(b"IEND", b"")


def track(vram: bytes, cgram: bytes) -> np.ndarray:
    """The whole map, 1024 by 1024 pixels: 128 by 128 tiles of 8 by 8 pixels, as the console's turning background holds them."""
    memory = np.frombuffer(vram, "u1").reshape(-1, 2)
    tiles, shapes = memory[:128 * 128, 0].reshape(128, 128), memory[:256 * 64, 1].reshape(256, 8, 8)
    colour = np.frombuffer(cgram, "<u2")
    colours = np.stack([(colour >> s & 31) * 255 // 31 for s in (0, 5, 10)], 1).astype("u1")
    return colours[shapes[tiles].transpose(0, 2, 1, 3).reshape(1024, 1024)]


CLEAR, IN_THE_WAY = (185, 185, 185), (255, 0, 170)


def thwomps(pixels: np.ndarray, places, colours) -> None:
    """Draws squares of 8 by 8 pixels, the size in which a Thwomp can be touched, with a white and a black frame; one in the way gets a wide pink frame too. Neighbours keep their own square."""
    for grow, frame in ((10, IN_THE_WAY), (4, (255, 255, 255)), (3, (0, 0, 0)), (0, None)):
        for (x, y), colour in zip(places, colours):
            if grow == 10 and colour != IN_THE_WAY:
                continue
            pixels[max(y - 4 - grow, 0):y + 4 + grow, max(x - 4 - grow, 0):x + 4 + grow] = frame or (0, 0, 0)
            if frame is None:
                pixels[max(y - 3, 0):y + 3, max(x - 3, 0):x + 3] = colour


def read_png(data: bytes) -> np.ndarray:
    """The other way round, for the pictures that png() wrote (8 bit colour, no filters): [y][x][red, green, blue]."""
    at, size, body = 8, None, []
    while at + 12 <= len(data):
        length, kind = struct.unpack(">I4s", data[at:at + 8])
        if kind == b"IHDR":
            size = struct.unpack(">IIBBBBB", data[at + 8:at + 21])
        elif kind == b"IDAT":
            body.append(data[at + 8:at + 8 + length])
        at += 12 + length
    if not size or size[2:] != (8, 2, 0, 0, 0):
        raise ValueError("This picture was not made by this tool")
    width, height = size[:2]
    rows = np.frombuffer(zlib.decompress(b"".join(body)), "u1").reshape(height, 1 + 3 * width)
    if rows[:, 0].any():
        raise ValueError("This picture was not made by this tool")
    return rows[:, 1:].reshape(height, width, 3).copy()


def line(pixels: np.ndarray, points, colour, thick: int = 1) -> None:
    """Draws a line through points (x, y), in pixels of the picture. Jumps of more than 64 pixels (a lift back onto the track) are left open."""
    p = np.asarray(points, "f4").reshape(-1, 2)
    if len(p) < 2:
        return
    a, b = p[:-1], p[1:]
    keep = np.abs(b - a).max(1) <= 64
    a, b = a[keep], b[keep]
    if not len(a):
        return
    steps = int(np.abs(b - a).max()) + 2
    t = np.linspace(0, 1, steps, dtype="f4")[None, :, None]
    dots = np.rint(a[:, None] + (b - a)[:, None] * t).astype(int).reshape(-1, 2)
    height, width = pixels.shape[:2]
    for dy in range(thick):
        for dx in range(thick):
            x, y = dots[:, 0] + dx - thick // 2, dots[:, 1] + dy - thick // 2
            ok = (x >= 0) & (x < width) & (y >= 0) & (y < height)
            pixels[y[ok], x[ok]] = colour
