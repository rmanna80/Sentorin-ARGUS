"""Shared paths for the recorded-data validation scripts.

Run every script with `python -I` (isolated mode): the recordings are third-party files and the scripts must not
import anything from the folders that hold them. Because -I ignores PYTHONPATH, the service package is put on the
path here.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("ARGUS_VALIDATION_DATA", ROOT / "validation" / "data"))
WORK = Path(os.environ.get("ARGUS_VALIDATION_WORK", ROOT / "validation" / "work"))        # derived files, not committed
RESULTS = ROOT / "validation" / "results"                                                   # small JSON + charts, committed
for p in (WORK, RESULTS):
    p.mkdir(parents=True, exist_ok=True)
if str(ROOT / "service") not in sys.path:
    sys.path.insert(0, str(ROOT / "service"))


def save(name: str, obj) -> Path:
    path = RESULTS / name
    path.write_text(json.dumps(obj, indent=1, default=float) + "\n", encoding="utf-8")
    return path


def need(*parts) -> Path:
    path = DATA.joinpath(*parts)
    if not path.exists():
        raise SystemExit(f"missing {path}: run validation/fetch_data.py first (see validation/README.md)")
    return path
