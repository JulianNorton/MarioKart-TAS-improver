"""BizHawk whose race starts are checked before they are kept.

Once in a while (seen once in some 50 starts) BizHawk runs one frame before its script begins. Then everything after it is one frame late, and the countdown state is that of a race which
the same buttons from power-on do not lead to: the judge would answer 'trouble' to every run made with it, for ever, since a start is made once and kept.
This stands apart from emulator.py because that file belongs to the judge: a change there would make every verdict old."""
from __future__ import annotations

import shutil

from kartsearch.core import maps, runs
from kartsearch.platform.windows.emulator import Emulator, EmulatorError

TRIES = 4


class Checked(Emulator):
    def start(self, way) -> dict:
        """As Emulator.start, but only a state from which the race begins exactly as from power-on."""
        way, countdown = list(way), [maps.buttons(p) for p in runs.STANDARD]
        for _ in range(TRIES):
            got = super().start(way)
            try:
                begins = [self._go(countdown, len(countdown), (got["state"], got["map"], got["driver"])),
                          self._go(way + [0] * (got["frames"] - len(countdown)) + countdown, len(way) + got["frames"])]
            except BaseException:
                shutil.rmtree(got["folder"], ignore_errors=True)
                raise
            if begins[0] == begins[1]:
                return got
            shutil.rmtree(got["folder"], ignore_errors=True)
        raise EmulatorError(f"The start of the race came out differently each time ({TRIES} tries). Close other programs that keep the computer busy and try again")

    def _go(self, words, go: int, state=None) -> bytes:
        """The console's memory at GO."""
        got = self.play(words, go, state=state)
        shutil.rmtree(got["folder"], ignore_errors=True)
        return got["ram"]
