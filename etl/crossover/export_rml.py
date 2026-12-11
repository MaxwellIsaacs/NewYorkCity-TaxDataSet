#!/usr/bin/env python3
"""Read-only export of housing facts from the rml Postgres through the `bx` CLI.

`bx db "<sql>"` runs a SELECT against the rml database on the homelab thinkpad
(100.104.96.109, user max). Every statement here is a single SELECT; nothing is
written to the remote host. Output is parsed from psql's aligned table format.

Exports:
  harassment   one row per BBL: HPD harassment findings ("After Inquest" or
               "After Trial") from public.hpd_litigations. Cheap (one filtered
               scan). Written to etl/crossover/harassment_findings.csv, which
               build_combined.py uses to correct the legacy wml column.
  violations   OPTIONAL and heavy (aggregates all of public.hpd_violations and
               public.hpd_litigations, minutes on an 87 GB database). Produces
               a wml-shaped CSV (bbl, open_bc, open_c, all_viol, litigations,
               harassment_findings) for BBLs with at least one violation or
               litigation. This is not the same BBL universe as the Aug 2026
               wml snapshot, which also holds zero-count rows, so
               `matched_buildings` in housing outputs is not comparable.
               ACRIS mortgage columns are not exported (no output uses them).

Why the harassment correction exists: in the Aug 2026 wml table,
`harassment_findings` counted every litigation with a non-empty
`findingofharassment`, including "No Harassment" outcomes. Of 8,250 such rows
only 330 (320 BBLs) are findings of harassment. Verified against the live
database on 2026-12-11.

Usage:
  python3 -I etl/crossover/export_rml.py harassment [--out PATH]
  python3 -I etl/crossover/export_rml.py violations --out work/wml_export.csv
  python3 -I etl/crossover/export_rml.py ... --local   # run on the thinkpad itself
"""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_HOST = "max@100.104.96.109"
BX = "~/.local/bin/bx"

SQL = {
    "harassment": (
        "SELECT bbl, count(*) AS n FROM hpd_litigations "
        "WHERE findingofharassment IN ('After Inquest','After Trial') AND bbl IS NOT NULL "
        "GROUP BY bbl ORDER BY bbl"
    ),
    "violations": (
        "SELECT coalesce(v.bbl, l.bbl) AS bbl, coalesce(v.open_bc,0) AS open_bc, coalesce(v.open_c,0) AS open_c, "
        "coalesce(v.all_viol,0) AS all_viol, coalesce(l.litigations,0) AS litigations, "
        "coalesce(l.harassment_findings,0) AS harassment_findings FROM "
        "(SELECT bbl, count(*) FILTER (WHERE violationstatus='Open' AND class IN ('B','C')) AS open_bc, "
        "count(*) FILTER (WHERE violationstatus='Open' AND class='C') AS open_c, count(*) AS all_viol "
        "FROM hpd_violations WHERE bbl IS NOT NULL GROUP BY bbl) v "
        "FULL JOIN (SELECT bbl, count(*) AS litigations, "
        "count(*) FILTER (WHERE findingofharassment IN ('After Inquest','After Trial')) AS harassment_findings "
        "FROM hpd_litigations WHERE bbl IS NOT NULL GROUP BY bbl) l ON l.bbl = v.bbl ORDER BY 1"
    ),
}
HEADERS = {
    "harassment": ["bbl", "harassment_findings"],
    "violations": ["bbl", "open_bc", "open_c", "all_viol", "litigations", "harassment_findings"],
}


def run_bx(sql: str, host: str, local: bool, timeout: int) -> str:
    if "'" in sql and local is False:
        quoted = sql.replace("'", "'\\''")  # shell-quote for the remote side
    else:
        quoted = sql
    remote = f"{BX} db '{quoted}'"
    cmd = ["bash", "-c", remote] if local else ["ssh", "-o", "BatchMode=yes", host, remote]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        sys.exit(f"bx failed ({r.returncode}): {r.stderr.strip()[:500]}")
    return r.stdout


def parse_psql(text: str, ncols: int) -> list[list[str]]:
    rows = []
    for line in text.splitlines():
        if "|" not in line and ncols > 1:
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != ncols or set(line.strip()) <= set("-+ "):
            continue
        rows.append(parts)
    return rows[1:]  # drop the header row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=sorted(SQL))
    ap.add_argument("--out", type=Path)
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--local", action="store_true", help="run bx on this machine (when running on the thinkpad)")
    ap.add_argument("--timeout", type=int, default=3600)
    args = ap.parse_args()
    out = args.out or (HERE / "harassment_findings.csv" if args.what == "harassment" else None)
    if out is None:
        sys.exit("--out is required for the violations export")
    rows = parse_psql(run_bx(SQL[args.what], args.host, args.local, args.timeout), len(HEADERS[args.what]))
    if not rows:
        sys.exit("no rows parsed; refusing to write an empty export")
    for r in rows:
        if not (len(r[0]) == 10 and r[0].isdigit()):
            sys.exit(f"unexpected bbl in export: {r[0]!r}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(HEADERS[args.what])
        w.writerows(rows)
    print(f"wrote {out}: {len(rows)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
