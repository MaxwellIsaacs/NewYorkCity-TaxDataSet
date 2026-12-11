#!/usr/bin/env python3
"""Write an owner-free copy of the parcel database.

Optional. `module3.sqlite` is published with the DOF `owner` column intact
(see docs/LEGAL_AND_PRIVACY.md, Rule 3). Downstream users who do not need
owner strings, or who redistribute the database, can produce a copy that
drops `properties.owner` and keeps only the integer flag
`is_corporate_owner`, computed with the same `is_corporate_entity` rule the
committed extracts use (etl/crossover/build_subsets.py).

    python3 etl/crossover/build_public_db.py --src module3.sqlite --out module3.public.sqlite

The source database is opened read-only and never modified.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_subsets import REPO_ROOT, is_corporate_entity  # noqa: E402


def build_public_db(src: Path, out: Path) -> int:
    """Copy src to out, replace properties.owner with is_corporate_owner, VACUUM.

    Returns the number of rows in the output properties table.
    """
    src = Path(src).resolve()
    out = Path(out).resolve()
    if src == out:
        raise ValueError("--out must differ from --src")
    if not src.exists() or src.stat().st_size < 1024:
        raise FileNotFoundError(f"{src} is missing or an unhydrated Git LFS pointer; run `git lfs pull`")
    if out.exists():
        out.unlink()

    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    dest = sqlite3.connect(out)
    try:
        source.backup(dest)
    finally:
        source.close()

    try:
        cols = [r[1] for r in dest.execute("PRAGMA table_info(properties)")]
        if "owner" not in cols:
            raise RuntimeError(f"{src}: properties table has no owner column")
        dest.create_function("is_corporate_entity", 1, is_corporate_entity, deterministic=True)
        if "is_corporate_owner" not in cols:
            dest.execute("ALTER TABLE properties ADD COLUMN is_corporate_owner INTEGER")
        dest.execute("UPDATE properties SET is_corporate_owner = is_corporate_entity(owner)")
        dest.execute("ALTER TABLE properties DROP COLUMN owner")
        dest.commit()
        # The source is in WAL mode; ship a single self-contained file instead.
        dest.execute("PRAGMA journal_mode=DELETE")
        dest.execute("VACUUM")
        n = dest.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
    finally:
        dest.close()
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", type=Path, default=REPO_ROOT / "module3.sqlite")
    ap.add_argument("--out", type=Path, default=REPO_ROOT / "module3.public.sqlite")
    args = ap.parse_args()
    n = build_public_db(args.src, args.out)
    print(f"wrote {args.out}: {n:,} parcels, owner column dropped, is_corporate_owner added")


if __name__ == "__main__":
    main()
