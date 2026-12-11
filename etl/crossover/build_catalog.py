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
HOUSING_NOTE = (
    "Tax columns come from the FY2026 parcel database (module3.sqlite). Housing counts (violations, "
    "litigations, harassment findings) are a one-time Aug 2026 snapshot joined by BBL "
    "(etl/crossover/build_combined.py). Harassment counts are actual findings only (corrected). Class 2 abatement counts omit SCRIE/DRIE. See README caveats."
)
NOTES = {
    **{
        f"datasets/{p}": HOUSING_NOTE
        for p in (
            "housing/borough_housing_summary.csv",
            "crossover/abated_high_violation_buildings.csv",
            "crossover/harassment_abated_buildings.csv",
            "crossover/nta_housing_and_tax.csv",
            "crossover/violation_load_vs_tax_rate.csv",
        )
    },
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


MODULE3 = ROOT / "module3.sqlite"
# Row count of module3.sqlite `properties`. Every parcel-level rollup in
# datasets/tax_and_budget/ must sum to this (tests/test_catalog_and_subsets.py).
MODULE3_PARCELS = 1_145_314


def module3_entry() -> dict:
    """Describe the LFS parcel database from its pointer (or the hydrated file)."""
    raw = MODULE3.read_bytes()[:1024] if MODULE3.exists() else b""
    if raw.startswith(b"version https://git-lfs"):
        fields = dict(line.split(" ", 1) for line in raw.decode().splitlines() if " " in line)
        sha, size = fields["oid"].removeprefix("sha256:"), int(fields["size"])
    else:
        h = hashlib.sha256()
        with open(MODULE3, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        sha, size = h.hexdigest(), MODULE3.stat().st_size
    return {
        "parcels": MODULE3_PARCELS,
        "bytes": size,
        "sha256": sha,
        "note": "Git LFS, run `git lfs pull`. FY2026 final assessment roll (8y4t-faws year 2026, "
        "period 3) taxed at FY2026 class rates net of exemptions and abatements; billable AV equals "
        "DOF's FY2026 Table 4 by class. Contains DOF's public owner column; `make public-db` writes "
        "an owner-free copy.",
    }


def main() -> None:
    files = sorted(q for q in DATA.rglob("*") if q.is_file() and q.suffix not in SKIP_SUFFIX and q.name not in SKIP_NAMES)
    cat = {
        "name": "nyc-civic-data",
        "license": LICENSE,
        "lfs": {"module3.sqlite": module3_entry()},
        "datasets": [entry(p) for p in files],
    }
    OUT.write_text(json.dumps(cat, indent=2) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(files)} datasets")


if __name__ == "__main__":
    main()
