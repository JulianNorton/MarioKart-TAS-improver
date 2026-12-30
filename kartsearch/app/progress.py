"""The last half hour of best times, for the sparkline on the Improve page."""
from __future__ import annotations

import html
from math import ceil

from kartsearch.core import times

WINDOW = 30 * 60


def last_half_hour(events, now: float, current=None, seconds: float = WINDOW) -> list[tuple[float, float]]:
    """Best finishes in the last `seconds`, oldest first, as (time, frames).

    Finishes older than the window are dropped. The best of those is kept at the left edge, so a flat line means nothing faster since. The line runs up to `now`.
    """
    cutoff = now - seconds
    parsed = []
    for t, exact in events:
        try:
            parsed.append((float(t), float(exact)))
        except (TypeError, ValueError):
            continue
    parsed = [(t, exact) for t, exact in parsed if exact < 1e8]
    parsed.sort()
    held = None
    inside = []
    for t, exact in parsed:
        if t < cutoff:
            held = exact if held is None or exact < held else held
        elif t <= now + 2:
            inside.append((t, exact))
    try:
        current = None if current is None else float(current)
    except (TypeError, ValueError):
        current = None
    if current is not None and current < 1e8:
        inside.append((now, current))
    points = []
    best = held
    if best is not None:
        points.append((cutoff, best))
    for t, exact in inside:
        if best is None or exact < best - 1e-6:
            best = exact
            points.append((t, best))
    if best is not None and (not points or points[-1][0] < now - 0.5):
        points.append((now, best))
    return points


def sparkline(points: list[tuple[float, float]], *, now: float | None = None, seconds: float = WINDOW) -> str:
    """A line of best time. Lower on the chart is a faster finish."""
    if now is None:
        now = points[-1][0] if points else 0
    if not points:
        return '<figure class="progress-spark"><figcaption>Last 30 minutes · no best time yet</figcaption></figure>'
    cutoff = now - seconds
    lo, hi = min(exact for _, exact in points), max(exact for _, exact in points)
    if hi - lo < 0.05:
        lo, hi = lo - 1, hi + 1
    span = hi - lo
    width, height, pad_x, pad_y = 600, 88, 8, 12

    def place(t, exact):
        x = pad_x + (width - 2 * pad_x) * min(max((t - cutoff) / seconds, 0), 1)
        y = pad_y + (height - 2 * pad_y) * (hi - exact) / span
        return x, y

    coords = [place(t, exact) for t, exact in points]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    base = height - pad_y
    area = f"{coords[0][0]:.1f},{base:.1f} " + poly + f" {coords[-1][0]:.1f},{base:.1f}"
    start, end = points[0][1], points[-1][1]
    gained = start - end
    start_clock, end_clock = times.total(ceil(start)), times.total(ceil(end))
    if gained > 0.05:
        note = f"{start_clock} to {end_clock}, {gained * times.SECONDS:.2f} s faster"
        tip = f"{gained * times.SECONDS:.2f} s faster"
        tone = " good"
    else:
        note = f"{end_clock}, no faster time in the last 30 minutes"
        tip = "No faster time"
        tone = ""
    label = html.escape(f"Best time over the last 30 minutes: {note}")
    end_x, end_y = coords[-1]
    return (
        f'<figure class="progress-spark{tone}"><div class="spark"><svg viewBox="0 0 {width} {height}" preserveAspectRatio="none" role="img" aria-label="{label}">'
        f'<polygon points="{area}" fill="currentColor" fill-opacity="0.16"/>'
        f'<polyline points="{poly}" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>'
        f'</svg><span class="spark-dot" style="left:{end_x / width * 100:.2f}%;top:{end_y / height * 100:.2f}%" tabindex="0">'
        f'<span class="spark-tip" role="tooltip">{html.escape(tip)}</span></span></div>'
        f"<figcaption>Last 30 minutes · {html.escape(note)}</figcaption></figure>"
    )
