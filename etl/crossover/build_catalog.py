#!/usr/bin/env python3
"""Build site/catalog.json: a machine-readable manifest of every committed dataset.

Walks datasets/, records path, format, bytes, sha256, row count and columns for
CSV files, top-level keys for JSON files. Deterministic output, no network.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "datasets"
OUT = ROOT / "site" / "catalog.json"
LICENSE = "CC0-1.0"
SKIP_SUFFIX = {".jpg", ".png", ".md"}
SKIP_NAMES = {".gitkeep", ".gitignore"}
# Free-text caveats attached to catalog entries, keyed by repo-relative path.
NOTES = {
    "datasets/tax_prep_and_aid/vita_sites.csv": "Historical: NYC Open Data 5kqf-fg3n, rows last updated 2019-07-24 (2019 filing season). Confirm hours and status with providers.",
    "datasets/tax_prep_and_aid/vita_sites.json": "Historical: NYC Open Data 5kqf-fg3n, rows last updated 2019-07-24 (2019 filing season). Confirm hours and status with providers.",
}


def entry(p: Path) -> dict:
    raw = p.read_bytes()
    e = {
        "path": p.relative_to(ROOT).as_posix(),
        "domain": p.relative_to(DATA).parts[0],
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "license": LICENSE,
    }
    note = NOTES.get(e["path"])
    if note:
        e["note"] = note
    if p.suffix == ".csv":
        with open(p, newline="") as f:
            r = csv.reader(f)
            e["columns"] = next(r)
            e["rows"] = sum(1 for _ in r)
    elif p.suffix == ".json":
        j = json.loads(raw)
        e["top_level"] = sorted(j) if isinstance(j, dict) else f"array[{len(j)}]"
    return e


def main() -> None:
    files = sorted(q for q in DATA.rglob("*") if q.is_file() and q.suffix not in SKIP_SUFFIX and q.name not in SKIP_NAMES)
    cat = {
        "name": "nyc-civic-data",
        "license": LICENSE,
        "lfs": {"module3.sqlite": "Git LFS, 1,085,019 FY2026 parcels, run `git lfs pull`"},
        "datasets": [entry(p) for p in files],
    }
    OUT.write_text(json.dumps(cat, indent=2) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(files)} datasets")


if __name__ == "__main__":
    main()
