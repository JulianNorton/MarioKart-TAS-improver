"""What the tests with the graphics card share: the maps as they are at GO. They come from the user's ROM through BizHawk, into a folder of the tests, some ten seconds for each."""
from __future__ import annotations

from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / "kartsearch/engine"
RACES = {"mc1": next((HERE.parent / "samples").glob("mario-circuit-1-*.json")), "rr": HERE / "race-rr.json"}        # both were driven by the real game


@pytest.fixture(scope="session")
def tracks(files, tmp_path_factory):
    """tracks(map, countdown) gives a map with Donkey Kong Jr. at GO."""
    pytest.importorskip("cupy")
    import json
    import os

    from kartsearch.core import files as paths
    from kartsearch.core.starts import Starts
    from kartsearch.engine.track import Track
    data = tmp_path_factory.mktemp("card") / "data"
    data.mkdir()
    (data / "settings.json").write_text(json.dumps(files), encoding="utf-8")
    before = os.environ.get("KARTSEARCH_DATA")
    os.environ["KARTSEARCH_DATA"] = str(data)
    known, starts, emulator = {}, None, paths.emulator(data)
    starts = Starts(data / "starts", emulator)
    rom = paths.rom()
    if before is None:
        del os.environ["KARTSEARCH_DATA"]
    else:
        os.environ["KARTSEARCH_DATA"] = before

    def get(map_: str, countdown: bytes) -> Track:
        if (map_, countdown) not in known:
            known[map_, countdown] = Track(starts.memory(map_, "dkjr", countdown), rom)
        return known[map_, countdown]
    yield get
    emulator.stop()
