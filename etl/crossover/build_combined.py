#!/usr/bin/env python3
"""Build the combined tax + housing SQLite database used by build_subsets.py.

Inputs (both opened read-only):
  --tax-db      the parcel database (module3.sqlite or module3.fy2026.sqlite):
                `properties`, `census_tracts`, `reference_rates` are copied verbatim.
  --housing-db  a database with a `wml` table of housing-enforcement counts per BBL
                (the wpt-wml-maps join, snapshot Aug 2026).

Output (--out): a new SQLite file with
  properties, census_tracts, reference_rates   copied from --tax-db
  wml                                          housing facts only, keyed by BBL, restricted
                                               to BBLs present in `properties`
  combined_provenance                          key/value build record (hashes, counts, dates)

Every tax figure downstream (net tax, market value, effective rate, units,
abatements) therefore comes from the new `properties` table. The housing
table contributes only counts of violations, litigations and harassment
findings, plus ACRIS mortgage facts. Columns the source `wml` carries that are
NOT housing facts or are known-broken are dropped:
  heat_complaints, complaints_311   zero on every row (the 311 join matched nothing)
Rows whose BBL is not a 10-digit borough-block-lot (the source has 2 blank-padded
keys) cannot be joined and are counted as unmatched.

Harassment correction: the source `wml.harassment_findings` counts every HPD litigation
with a non-empty `findingofharassment`, including "No Harassment" outcomes (7,620 counted
in the matched table, against 330 real findings on 320 BBLs). When
etl/crossover/harassment_findings.csv exists (exported from the rml Postgres by
export_rml.py, After Inquest / After Trial only) the column is replaced from it: the
CSV count where present, otherwise 0. Pass --no-harassment-fix to keep the raw source column.

Housing snapshot date: Aug 2026 (file mtime of the source combined.sqlite;
override with --housing-date).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import re
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BBL_RE = re.compile(r"^[1-5][0-9]{9}$")
WML_COLUMNS = [
    ("bbl", "TEXT PRIMARY KEY"),
    ("open_bc", "INTEGER"),
    ("open_c", "INTEGER"),
    ("all_viol", "INTEGER"),
    ("litigations", "INTEGER"),
    ("harassment_findings", "INTEGER"),
    ("max_mortgage", "REAL"),
    ("last_mortgage_date", "TEXT"),
]
COPY_TABLES = ("properties", "census_tracts", "reference_rates")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ro(path: Path) -> str:
    return f"file:{path.resolve()}?mode=ro&immutable=1"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tax-db", type=Path, default=REPO_ROOT / "module3.sqlite")
    ap.add_argument("--housing-db", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--harassment-csv", type=Path, default=REPO_ROOT / "etl" / "crossover" / "harassment_findings.csv")
    ap.add_argument("--no-harassment-fix", action="store_true")
    ap.add_argument("--housing-date", default=None, help="Snapshot label, default: YYYY-MM of the housing file mtime")
    args = ap.parse_args()

    for p in (args.tax_db, args.housing_db):
        if not p.exists() or p.stat().st_size < 1024:
            sys.exit(f"missing or LFS pointer: {p}")
    if args.out.exists():
        args.out.unlink()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    housing_date = args.housing_date or dt.datetime.fromtimestamp(args.housing_db.stat().st_mtime).strftime("%Y-%m")

    out = sqlite3.connect(f"file:{args.out.resolve()}", uri=True)
    out.execute("PRAGMA journal_mode=DELETE")
    out.execute(f"ATTACH DATABASE '{ro(args.tax_db)}' AS tax")
    out.execute(f"ATTACH DATABASE '{ro(args.housing_db)}' AS hs")

    # Copy the tax tables with their original DDL and indexes.
    for name in COPY_TABLES:
        ddl = out.execute("SELECT sql FROM tax.sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        if not ddl:
            sys.exit(f"{args.tax_db} has no table {name}")
        out.execute(ddl[0])
        out.execute(f"INSERT INTO main.{name} SELECT * FROM tax.{name}")
    for (ddl,) in out.execute("SELECT sql FROM tax.sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchall():
        out.execute(ddl)

    # Housing facts only, re-keyed to the new properties by bbl.
    out.execute("CREATE TABLE wml (%s)" % ", ".join(f"{c} {t}" for c, t in WML_COLUMNS))
    cols = ", ".join(c for c, _ in WML_COLUMNS)
    out.execute(
        f"INSERT INTO main.wml ({cols}) SELECT {', '.join('h.' + c for c, _ in WML_COLUMNS)} "
        f"FROM hs.wml h JOIN main.properties p ON p.bbl = h.bbl"
    )

    raw_harass = out.execute("SELECT COALESCE(SUM(harassment_findings),0) FROM main.wml").fetchone()[0]
    harass_fix = "none (raw source column kept)"
    if not args.no_harassment_fix and args.harassment_csv.exists():
        with args.harassment_csv.open(newline="") as f:
            fixes = [(int(r["harassment_findings"]), r["bbl"]) for r in csv.DictReader(f)]
        out.execute("UPDATE main.wml SET harassment_findings = 0")
        out.executemany("UPDATE main.wml SET harassment_findings = ? WHERE bbl = ?", fixes)
        harass_fix = f"{args.harassment_csv.name} ({len(fixes)} BBLs, sha256 {sha256(args.harassment_csv)[:16]})"
    new_harass = out.execute("SELECT COALESCE(SUM(harassment_findings),0) FROM main.wml").fetchone()[0]

    n_props = out.execute("SELECT COUNT(*) FROM main.properties").fetchone()[0]
    n_wml_src = out.execute("SELECT COUNT(*) FROM hs.wml").fetchone()[0]
    n_wml = out.execute("SELECT COUNT(*) FROM main.wml").fetchone()[0]
    bad_keys = sum(1 for (b,) in out.execute("SELECT bbl FROM hs.wml") if not BBL_RE.match(b or ""))
    wml_unmatched = n_wml_src - n_wml
    props_no_wml = n_props - n_wml
    src_cols = [r[1] for r in out.execute("PRAGMA hs.table_info(wml)")]
    dropped = [c for c in src_cols if c not in dict(WML_COLUMNS)]

    prov = {
        "tax_db": args.tax_db.name,
        "tax_db_sha256": sha256(args.tax_db),
        "housing_db": args.housing_db.name,
        "housing_snapshot": housing_date,
        "properties_rows": n_props,
        "wml_source_rows": n_wml_src,
        "wml_rows_matched": n_wml,
        "wml_rows_unmatched": wml_unmatched,
        "wml_rows_malformed_bbl": bad_keys,
        "properties_without_wml": props_no_wml,
        "wml_columns_dropped": ",".join(dropped),
        "harassment_correction": harass_fix,
        "harassment_findings_raw_sum": raw_harass,
        "harassment_findings_final_sum": new_harass,
    }
    out.execute("CREATE TABLE combined_provenance (key TEXT PRIMARY KEY, value TEXT)")
    out.executemany("INSERT INTO combined_provenance VALUES (?, ?)", [(k, str(v)) for k, v in prov.items()])
    out.commit()
    out.execute("DETACH DATABASE tax")
    out.execute("DETACH DATABASE hs")
    out.close()

    for k, v in prov.items():
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
