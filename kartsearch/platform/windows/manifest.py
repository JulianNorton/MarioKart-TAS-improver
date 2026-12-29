"""Makes bizhawk.json, the list of BizHawk's program files with their hashes, from the archive of a release:

    python -m kartsearch.platform.windows.manifest BizHawk-2.11.1-win-x64.zip "where the archive comes from"

The judge drives runs only with exactly these files, so take the archive from the makers' own page. If a hash changes, all verdicts are void."""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

FILE = Path(__file__).resolve().parent / "bizhawk.json"


def make(archive: Path, source: str) -> dict:
    old = json.loads(FILE.read_text(encoding="utf-8"))
    with zipfile.ZipFile(archive) as z:
        names = [n for n in z.namelist() if not n.endswith("/") and n.startswith(("dll/", "EmuHawk.exe"))]
        files = {n: hashlib.sha256(z.read(n)).hexdigest() for n in sorted(names)}
    return old | dict(archive=dict(name=Path(archive).name, sha256=hashlib.sha256(Path(archive).read_bytes()).hexdigest(), source=source), files=files)


def text(d: dict) -> str:
    rest = json.dumps({k: v for k, v in d.items() if k != "files"}, indent=1)[:-2]
    return rest + ',\n "files": {\n' + ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in d["files"].items()) + "\n }\n}\n"


if __name__ == "__main__":
    FILE.write_text(text(make(Path(sys.argv[1]), sys.argv[2])), encoding="utf-8", newline="\n")
