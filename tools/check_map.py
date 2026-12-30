"""Does our copy of the rules drive a map exactly like the real game? (kartsearch/search/mapcheck.py)

    python tools/check_map.py gv1                           # one map, 12 drives
    python tools/check_map.py gv1 bc1 --driver toad --drives 30 --seed 2

It needs the setup (ROM and emulator) and the graphics card. The result lies in data/maps/<map>.json. It never opens a map by itself."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kartsearch.core import files, maps, store          # noqa: E402
from kartsearch.core.starts import Starts               # noqa: E402
from kartsearch.search import mapcheck                  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("maps", nargs="+", choices=list(maps.MAPS))
    p.add_argument("--driver", default="dkjr", choices=[d for d in maps.DRIVERS if d not in maps.KARTS])
    p.add_argument("--drives", type=int, default=12)
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()
    data, bad = store.folder(), 0
    emulator = files.emulator(data)
    starts = Starts(data / "starts", emulator)
    try:
        for m in a.maps:
            got = mapcheck.check(starts, files.rom(), m, a.driver, a.drives, a.seed, say=lambda text: print("  ", text, flush=True))
            said = {True: "equal in every frame", False: f"DIFFERENT, first in frame {got['first'] and got['first']['frame']}: {got['first'] and got['first']['value']}", None: f"not compared: {got.get('why')}"}[got["equal"]]
            print(f"{maps.MAPS[m].name}: {len(got['drives'])} drives, {got['frames']} frames, {said}. Ground that no drive touched: {', '.join(got['ground']['never_touched']) or 'none'}. {got['seconds']:.0f} s", flush=True)
            bad += got["equal"] is not True
    finally:
        emulator.stop()
    return int(bad > 0)


if __name__ == "__main__":
    sys.exit(main())
