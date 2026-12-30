"""What our copy of the game's rules cannot do yet. The engine refuses it, and the pages ask here before they offer it. Needs neither numpy nor a card."""
from __future__ import annotations

from kartsearch.core import maps

# {driver: why}: drivers whose races our copy drives differently from the real game. None at the moment: all eight were compared in whole races on Mario Circuit 1 and Rainbow Road
DRIVERS: dict[str, str] = {}
# {map: why}: maps on which our copy finds no way round
MAPS: dict[str, str] = {"mc2": "the road goes over a jump ramp, and our copy of the rules does not know ramps yet"}


def search_refusal(driver: str, map_: str | None = None) -> str | None:
    """Why no search is possible with this driver (on this map), as a sentence for people. None: it is possible."""
    if driver in maps.KARTS:
        return "No search with this glitch driver yet: the simulator does not model corrupted kart statistics or the instant-finish switch"
    if driver in DRIVERS:
        return f"No search with {maps.DRIVERS[driver].name} yet: {DRIVERS[driver]}"
    if map_ in MAPS:
        return f"No search on {maps.MAPS[map_].name} yet: {MAPS[map_]}"
    return None


def refusal(number: int) -> str | None:
    """The same for a driver's number in the console's memory."""
    return next((search_refusal(name) for name, d in maps.DRIVERS.items() if d.number == number), None)
