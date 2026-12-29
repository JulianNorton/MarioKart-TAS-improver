"""Tests run without a card, an emulator or the game. `--card` and `--emulator` add the ones that need them; both read the paths of the ROM and BizHawk from the user's settings,
and nothing is ever written into the user's data: every test works in a folder of its own."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL))


def pytest_addoption(parser):
    parser.addoption("--card", action="store_true", help="also run the tests that need the graphics card and the ROM")
    parser.addoption("--emulator", action="store_true", help="also run the tests that need BizHawk and the ROM")


def pytest_configure(config):
    config.addinivalue_line("markers", "card: needs the graphics card and the ROM")
    config.addinivalue_line("markers", "emulator: needs BizHawk and the ROM")


def pytest_collection_modifyitems(config, items):
    for name in ("card", "emulator"):
        if not config.getoption(f"--{name}"):
            skip = pytest.mark.skip(reason=f"needs --{name}")
            for item in items:
                if name in item.keywords:
                    item.add_marker(skip)


@pytest.fixture
def data(tmp_path, monkeypatch) -> Path:
    """An empty data folder. KARTSEARCH_DATA leads there."""
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setenv("KARTSEARCH_DATA", str(folder))
    return folder


@pytest.fixture(scope="session")
def files() -> dict:
    """Where this computer has the ROM and BizHawk: tool/data/settings.json."""
    file = TOOL / "data" / "settings.json"
    if not file.is_file():
        pytest.skip("the setup of the tool is not done on this computer")
    return json.loads(file.read_text(encoding="utf-8"))


@pytest.fixture
def sample() -> Path:
    return next((TOOL / "samples").glob("*.json"))
