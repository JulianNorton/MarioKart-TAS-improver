"""Draws the controller for a video, as PNG layers.

    write(folder, colors) -> base.png, and one transparent <Button>.png per button with only what changes
    when it is pressed, and g<code>.png, the characters of the lap table.

Coordinates below are those of a 390 x 172 picture of a real pad; SCALE turns them into pixels and
SMOOTH is the oversampling that softens the edges.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

SCALE, SMOOTH = 1.6, 4           # base.png is 624 x 326: the panel is 676 wide on a 2560x1440 screen
SIZE = (390, 204)
HEADROOM = 18                    # above the pad's picture, for L and R
BUTTONS = ("B", "Y", "Select", "Start", "Up", "Down", "Left", "Right", "A", "X", "L", "R")
BODY, DARK, INK, LIT = (208, 206, 202), (58, 58, 66), (84, 82, 94), (255, 214, 0)
FACE = {  # concave: X and Y; convex: A and B
    "us": {"X": (170, 154, 224), "Y": (170, 154, 224), "A": (84, 58, 160), "B": (84, 58, 160)},
    "color": {"X": (42, 88, 200), "Y": (34, 138, 68), "A": (208, 52, 44), "B": (224, 176, 16)},
}
AT = {"X": (301, 57), "Y": (263, 93), "A": (337, 91), "B": (299, 127)}
LETTERS = {"X": (325, 35), "Y": (238, 111), "A": (360, 68), "B": (275, 148)}
RADIUS = 17                      # all four face buttons
UNIT = SCALE * SMOOTH
MIDDLE = 195                     # the pad is symmetric about this
GLYPH_PIXEL = 8
# The lap table's own blocky letters, 7 rows high.
GLYPHS = {
    "0": (" ##### ", "##   ##", "##   ##", "##   ##", "##   ##", "##   ##", " ##### "),
    "1": ("  ##   ", " ###   ", "  ##   ", "  ##   ", "  ##   ", "  ##   ", "###### "),
    "2": (" ##### ", "##   ##", "     ##", "   ### ", " ###   ", "##     ", "#######"),
    "3": ("###### ", "     ##", "     ##", "  #### ", "     ##", "     ##", "###### "),
    "4": ("   ### ", "  #### ", " ## ## ", "##  ## ", "#######", "    ## ", "    ## "),
    "5": ("###### ", "##     ", "###### ", "     ##", "     ##", "##   ##", " ##### "),
    "6": (" ##### ", "##     ", "##     ", "###### ", "##   ##", "##   ##", " ##### "),
    "7": ("#######", "##   ##", "    ## ", "   ##  ", "  ##   ", "  ##   ", "  ##   "),
    "8": (" ##### ", "##   ##", "##   ##", " ##### ", "##   ##", "##   ##", " ##### "),
    "9": (" ##### ", "##   ##", "##   ##", " ######", "     ##", "     ##", " ##### "),
    "L": ("##     ", "##     ", "##     ", "##     ", "##     ", "##     ", "#######"),
    "A": ("  ###  ", " ## ## ", "##   ##", "##   ##", "#######", "##   ##", "##   ##"),
    "P": ("###### ", "##   ##", "##   ##", "###### ", "##     ", "##     ", "##     "),
    "T": ("###### ", "  ##   ", "  ##   ", "  ##   ", "  ##   ", "  ##   ", "  ##   "),
    "I": ("###### ", "  ##   ", "  ##   ", "  ##   ", "  ##   ", "  ##   ", "###### "),
    "M": ("##   ##", "### ###", "#######", "## # ##", "##   ##", "##   ##", "##   ##"),
    "E": ("###### ", "##     ", "##     ", "#####  ", "##     ", "##     ", "###### "),
    "O": (" ##### ", "##   ##", "##   ##", "##   ##", "##   ##", "##   ##", " ##### "),
    "'": ("##", "##", "# ", "  ", "  ", "  ", "  "),
    '"': ("## ##", "## ##", "#  # ", "     ", "     ", "     ", "     "),
}


def px(*values):
    return [round((v + (HEADROOM if i % 2 else 0)) * UNIT) for i, v in enumerate(values)]


def font(name, size):
    return ImageFont.truetype(name, round(size * UNIT))


def shade(color, amount):
    """amount > 0 towards white, < 0 towards black."""
    target = 255 if amount > 0 else 0
    return tuple(round(c + (target - c) * abs(amount)) for c in color)


def circle(draw, x, y, r, fill):
    draw.ellipse(px(x - r, y - r, x + r, y + r), fill=fill)


def capsule(draw, a, b, width, fill):
    draw.line(px(*a, *b), fill=fill, width=round(width * UNIT))
    for x, y in (a, b):
        circle(draw, x, y, width / 2, fill)


def bevel(image, box, color, curve):
    """Paint a round button. curve > 0 domes it, curve < 0 dishes it (light falls from the top left)."""
    x, y, r = box
    d = round(2 * r * UNIT)
    ramp = Image.linear_gradient("L").resize((d * 2, d * 2)).rotate(45).crop((d // 2, d // 2, d // 2 + d, d // 2 + d))
    top, bottom = shade(color, 0.3), shade(color, -0.3)
    if curve < 0:
        top, bottom = shade(color, -0.22), shade(color, 0.24)
    fill = Image.composite(Image.new("RGB", (d, d), bottom), Image.new("RGB", (d, d), top), ramp)
    mask = Image.new("L", (d, d), 0)
    inset = round(d * 0.1)
    ImageDraw.Draw(mask).ellipse((inset, inset, d - inset, d - inset), fill=255)
    # A rim lit the other way round the face, then the face, softened so it reads as a slope.
    rim = fill.rotate(180) if curve < 0 else fill
    face = fill if curve < 0 else Image.blend(fill, Image.new("RGB", (d, d), color), 0.55)
    whole = Image.composite(face, rim, mask.filter(ImageFilter.GaussianBlur(d * 0.035)))
    outline = Image.new("L", (d, d), 0)
    ImageDraw.Draw(outline).ellipse((0, 0, d - 1, d - 1), fill=255)
    image.paste(whole, tuple(px(x - r, y - r)), outline)


def text(image, at, words, typeface, color, angle=0):
    left, top, right, bottom = typeface.getbbox(words)
    stamp = Image.new("RGBA", (right - left + 8, bottom - top + 8), (0, 0, 0, 0))
    ImageDraw.Draw(stamp).text((4 - left, 4 - top), words, font=typeface, fill=color + (255,))
    stamp = stamp.rotate(angle, expand=True, resample=Image.BICUBIC)
    x, y = px(*at)
    image.alpha_composite(stamp, (x - stamp.width // 2, y - stamp.height // 2))


def shoulder(mirror):
    """Outline of the L bumper (R is its mirror image), as pixel points."""
    def curve(a, control, b, steps=24):
        return [tuple((1 - t) ** 2 * a[i] + 2 * (1 - t) * t * control[i] + t * t * b[i] for i in (0, 1))
                for t in (n / steps for n in range(steps + 1))]

    points = (curve((24, 58), (36, -8), (92, -9))          # outer slope
              + curve((118, -9), (130, -9), (130, 4))      # inner corner
              + [(130, 58)])
    if mirror:
        points = [(MIDDLE * 2 - x, y) for x, y in points]
    return [tuple(px(x, y)) for x, y in points]


def glyph(rows):
    """One character of the lap table: white over pale lavender, with a black outline."""
    w, h = len(rows[0]) + 2, len(rows) + 2
    ink = Image.new("L", (w, h), 0)
    for y, row in enumerate(rows):
        for x, c in enumerate(row):
            if c == "#":
                ink.putpixel((x + 1, y + 1), 255)
    fill = Image.new("RGBA", (w, h), (255, 255, 255, 255))
    ImageDraw.Draw(fill).rectangle((0, h // 2 + 1, w, h), fill=(190, 184, 236, 255))
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste((16, 16, 24, 255), (0, 0), ink.filter(ImageFilter.MaxFilter(3)))
    out.paste(fill, (0, 0), ink)
    return out.resize((w * GLYPH_PIXEL, h * GLYPH_PIXEL), Image.NEAREST)


def render(pressed, colors="us"):
    image = Image.new("RGBA", (round(SIZE[0] * UNIT), round(SIZE[1] * UNIT)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    paint = lambda name, off: LIT if name in pressed else off

    # Shoulders first, so the body covers their lower edge. The outer side follows the body in one long
    # slope; the inner corner is a plain rounded one.
    for name, mirror in (("L", False), ("R", True)):
        draw.polygon(shoulder(mirror), fill=paint(name, (138, 136, 142)))
        text(image, (MIDDLE * 2 - 96 if mirror else 96, -1), name, font("arialbd.ttf", 14), DARK)
    # Body: a soft dark edge below, two equal round ends and the middle between them.
    for dy, fill in ((3, (150, 148, 146)), (0, BODY)):
        circle(draw, 90, 92 + dy, 86, fill)
        circle(draw, 300, 92 + dy, 86, fill)
        draw.rectangle(px(90, 8 + dy, 300, 156 + dy), fill=fill)

    text(image, (180, 44), "LOREM IPSUM", font("arialbi.ttf", 14.5), INK)

    # D-pad on its dish, centred on the left round end.
    circle(draw, 90, 92, 58, (188, 186, 182))
    circle(draw, 90, 92, 54, (198, 196, 192))
    for box in ((76, 51, 104, 133), (49, 78, 131, 106)):
        draw.rounded_rectangle(px(*box), radius=round(4 * UNIT), fill=DARK)
    arms = {"Up": (79, 54, 101, 79), "Down": (79, 105, 101, 130), "Left": (52, 81, 77, 103), "Right": (103, 81, 128, 103)}
    for name, box in arms.items():
        if name in pressed:
            draw.rounded_rectangle(px(*box), radius=round(3 * UNIT), fill=LIT)
    circle(draw, 90, 92, 9, (48, 48, 56))

    for name, x in (("Select", 169), ("Start", 205)):
        capsule(draw, (x - 11, 107), (x + 11, 89), 17, (176, 174, 172))
        capsule(draw, (x - 11, 107), (x + 11, 89), 12, paint(name, DARK))
        text(image, (x + 3, 127), name.upper(), font("arialbd.ttf", 8.5), INK, angle=39)

    # Face buttons: a grey disc centred on the right round end, two slanted grooves (Y-X and B-A).
    circle(draw, 300, 92, 74, (158, 156, 166))
    for a, b in (("Y", "X"), ("B", "A")):
        capsule(draw, AT[a], AT[b], 44, (194, 192, 201))
    for name, (x, y) in AT.items():
        circle(draw, x, y, RADIUS + 2, (112, 108, 124))
        bevel(image, (x, y, RADIUS), paint(name, FACE[colors][name]), 1 if name in "AB" else -1)
    for name, at in LETTERS.items():
        text(image, at, name, font("arialbd.ttf", 14), (44, 40, 58))
    return image.resize((round(SIZE[0] * SCALE), round(SIZE[1] * SCALE)), Image.LANCZOS)


def write(folder, colors="us"):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    base = render(set(), colors)
    base.save(folder / "base.png")
    for char, rows in GLYPHS.items():
        glyph(rows).save(folder / f"g{ord(char)}.png")
    for name in BUTTONS:
        layer = render({name}, colors)
        changed = ImageChops.difference(layer, base).convert("RGB").convert("L").point(lambda v: 255 if v else 0)
        layer.putalpha(ImageChops.multiply(layer.getchannel("A"), changed))
        layer.save(folder / f"{name}.png")
    return folder
