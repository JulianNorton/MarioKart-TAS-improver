APP_NAME = "MarioKart TAS Improver"

# Said here and not in engine/known.py: a change in that folder would make the user's map checks old
from kartsearch.core import maps as _maps  # noqa: E402
from kartsearch.engine import known as _known  # noqa: E402

_known.DRIVERS |= dict.fromkeys(_maps.KARTS, "this driver comes from a glitch, and the fastest way with it is not a drive around the track, which is all that the search knows")
