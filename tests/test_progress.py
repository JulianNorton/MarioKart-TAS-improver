"""The Improve page graph keeps the last 30 minutes and shows whether the best time got faster."""
from kartsearch.app.progress import WINDOW, last_half_hour, sparkline


def test_the_progress_graph_keeps_the_last_half_hour():
    now = 10_000_000.0
    points = last_half_hour([
        (now - 7200, 3200),
        (now - 40 * 60, 3080),
        (now - 20 * 60, 3050),
        (now - 5 * 60, 3000),
    ], now)
    assert points[0] == (now - WINDOW, 3080)
    assert (now - 20 * 60, 3050) in points
    assert (now - 5 * 60, 3000) in points
    assert points[-1] == (now, 3000)
    assert all(t >= now - WINDOW for t, _ in points)
    drawn = sparkline(points, now=now)
    assert drawn.startswith('<figure class="progress-spark good">')
    assert 'points="8.0,' in drawn
    heights = [float(pair.split(",")[1]) for pair in drawn.split('points="', 2)[2].split('"', 1)[0].split()]
    assert heights[-1] > heights[0]
    assert 'role="tooltip">1.33 s faster' in drawn


def test_a_half_hour_without_a_faster_time_is_flat():
    now = 10_000_000.0
    points = last_half_hour([(now - 7200, 2994)], now)
    assert points == [(now - WINDOW, 2994), (now, 2994)]
    drawn = sparkline(points, now=now)
    assert "no faster time" in drawn
    assert 'role="tooltip">No faster time' in drawn
