"""Custom ingest: NYC CFB "Follow the Money" bulk contribution CSVs.

Contract (see ingest/loaders.py:load_custom): this module exposes
``load(settings, conn, entry, root_dir)`` and owns its destination table
``public.cfb_contributions`` end to end (DDL in db/migrations/3f01).

What it does
------------
1. Discovers the election cycles published on the CFB bulk-data page
   (``DATA_LIBRARY_URL``) by scraping the per-cycle ``*_contribution(s).csv``
   links, logs the full list, and selects the most recent ``N_CYCLES`` (4).
2. For each selected cycle: downloads that cycle's contribution CSV, then
   TRUNCATE-and-reloads that cycle's rows into ``public.cfb_contributions``
   (delete-by-cycle then COPY). This makes re-runs idempotent per cycle.
3. Projects distinct normalized donor names into ``app.person`` as
   *candidates* (source_dataset='cfb_donations').

LEGAL POSTURE (enforced here and tested in tests/cfb/): the CSV discloses
donor and intermediary ADDRESS fields (STRNO, STRNAME, APARTMENT,
BOROUGHCD, CITY, STATE, ZIP, employer/intermediary street/city/state/zip).
None of those are stored: only the columns in ``KEEP_COLUMNS`` below are
copied, and ``cfb_contributions`` has no address column. Addresses are never
derived, inferred, geocoded or joined from any other source.

source_pk scheme
----------------
``contribution_pk`` = ``"<cycle>:<ordinal>"`` where ordinal is the 1-based
position of the data row within that cycle's CSV. Stable across reloads
because each cycle is fully replaced and rows are loaded in file order. The
CSV carries REFNO (transaction ref) but it is not unique per row (refunds /
adjustments reuse it), so the ordinal is used for uniqueness and REFNO is
retained as a payload field.

Disk: the production path streams the whole file. For bounded local
verification set the env var ``CFB_MAX_ROWS_PER_CYCLE`` (e.g. 5000) to cap
rows copied per cycle; the production loader leaves it unset.
"""

from __future__ import annotations

import csv
import logging
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Iterable

import requests
from psycopg import sql as pgsql

from ingest.loaders import download_file

log = logging.getLogger(__name__)

CFB_BASE = "https://www.nyccfb.info"
DATA_LIBRARY_URL = f"{CFB_BASE}/follow-the-money/data-library/"

#: How many of the most recent cycles to ingest.
N_CYCLES = 4

#: Raw destination table (loader-owned; DDL in db/migrations/3f01).
RAW_TABLE = "cfb_contributions"

#: Env var capping rows per cycle for bounded local verification. Unset on
#: the production path.
MAX_ROWS_ENV = "CFB_MAX_ROWS_PER_CYCLE"

# CSV-header -> cfb_contributions column. ONLY non-address columns. Address
# columns deliberately omitted (legal posture): STRNO, STRNAME, APARTMENT,
# BOROUGHCD, CITY, STATE, ZIP, EMPSTRNO, EMPSTRNAME, EMPCITY, EMPSTATE, and
# every INT* address field. EMPNAME (employer name) and OCCUPATION are not
# addresses and are retained.
COLUMN_MAP: dict[str, str] = {
    "ELECTION": "cycle",
    "OFFICECD": "officecd",
    "RECIPID": "recipid",
    "CANCLASS": "canclass",
    "RECIPNAME": "recipname",
    "COMMITTEE": "committee",
    "FILING": "filing",
    "SCHEDULE": "schedule",
    "PAGENO": "pageno",
    "SEQUENCENO": "sequenceno",
    "REFNO": "refno",
    "DATE": "contrib_date",
    "REFUNDDATE": "refunddate",
    "NAME": "donor_name",
    "C_CODE": "c_code",
    "OCCUPATION": "occupation",
    "EMPNAME": "empname",
    "AMNT": "amnt",
    "MATCHAMNT": "matchamnt",
    "PREVAMNT": "prevamnt",
    "PAY_METHOD": "pay_method",
    "INTERMNO": "intermno",
    "INTERMNAME": "intermname",
    "INTOCCUPA": "intoccupa",
    "PURPOSECD": "purposecd",
    "EXEMPTCD": "exemptcd",
    "ADJTYPECD": "adjtypecd",
    "RR_IND": "rr_ind",
    "SEG_IND": "seg_ind",
    "INT_C_CODE": "int_c_code",
}

# Address-bearing CSV headers that must NEVER be stored (asserted in tests).
FORBIDDEN_ADDRESS_HEADERS = frozenset({
    "STRNO", "STRNAME", "APARTMENT", "BOROUGHCD", "CITY", "STATE", "ZIP",
    "EMPSTRNO", "EMPSTRNAME", "EMPCITY", "EMPSTATE",
    "INTSTRNO", "INTSTRNM", "INTAPTNO", "INTCITY", "INTST", "INTZIP",
    "INTEMPSTNO", "INTEMPSTNM", "INTEMPCITY", "INTEMPST",
})

# Destination columns written via COPY, in a fixed order. (cycle is taken
# from the discovered cycle, not the CSV's ELECTION column, so the row is
# attributed to the file we pulled it from.)
DEST_COLUMNS: list[str] = [
    "contribution_pk", "cycle", "officecd", "recipid", "canclass",
    "recipname", "committee", "filing", "schedule", "pageno", "sequenceno",
    "refno", "contrib_date", "refunddate", "donor_name", "c_code",
    "occupation", "empname", "amnt", "matchamnt", "prevamnt", "pay_method",
    "intermno", "intermname", "intoccupa", "purposecd", "exemptcd",
    "adjtypecd", "rr_ind", "seg_ind", "int_c_code", "source_row_url",
]

DATE_COLUMNS = frozenset({"contrib_date", "refunddate"})
NUMERIC_COLUMNS = frozenset({"amnt", "matchamnt", "prevamnt"})

# Matches per-cycle contribution links like /DataLibrary/2021_Contributions.csv
# or the older /DataLibrary/2009_contribution.csv (case-insensitive path,
# 4-digit year, singular or plural).
_CYCLE_LINK_RE = re.compile(
    r'href="(?P<path>/datalibrary/(?P<year>\d{4})_contributions?\.csv)"',
    re.IGNORECASE,
)


# --------------------------------------------------------------------------
# Cycle discovery


def discover_cycles(session: requests.Session | None = None) -> list[tuple[str, str]]:
    """Scrape the CFB data-library page for per-cycle contribution files.

    Returns ``[(year, absolute_csv_url), ...]`` sorted newest year first.
    Logs the full discovered list. Network.
    """
    sess = session or requests.Session()
    resp = sess.get(DATA_LIBRARY_URL, timeout=120)
    resp.raise_for_status()
    found: dict[str, str] = {}
    for m in _CYCLE_LINK_RE.finditer(resp.text):
        year = m.group("year")
        # Keep the first link seen for a year (page lists each once).
        found.setdefault(year, CFB_BASE + m.group("path"))
    if not found:
        raise RuntimeError(
            f"no per-cycle contribution CSV links found at {DATA_LIBRARY_URL}"
        )
    cycles = sorted(found.items(), key=lambda kv: kv[0], reverse=True)
    log.info(
        "CFB: discovered %d contribution cycles: %s",
        len(cycles),
        ", ".join(y for y, _ in cycles),
    )
    return cycles


# --------------------------------------------------------------------------
# Parsing / loading


def _parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    # CFB dates are m/d/Y (e.g. 1/3/2025); be lenient.
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _parse_numeric(raw: str | None) -> str | None:
    if raw is None:
        return None
    raw = raw.strip().replace(",", "").replace("$", "")
    if raw == "":
        return None
    try:
        float(raw)
    except ValueError:
        return None
    return raw


def iter_rows(
    csv_path: Path, cycle: str, source_row_url: str, max_rows: int | None
) -> Iterable[list]:
    """Yield COPY-ready rows (in DEST_COLUMNS order) from one cycle CSV.

    Only ``COLUMN_MAP`` columns are read; address headers are ignored.
    """
    with open(csv_path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header is None:
            return
        index = {name.strip().upper(): i for i, name in enumerate(header)}
        ordinal = 0
        for raw in reader:
            ordinal += 1
            if max_rows is not None and ordinal > max_rows:
                break
            rec: dict[str, object] = {c: None for c in DEST_COLUMNS}
            for csv_name, col in COLUMN_MAP.items():
                i = index.get(csv_name)
                val = raw[i].strip() if i is not None and i < len(raw) else ""
                rec[col] = val or None
            rec["cycle"] = cycle
            rec["contribution_pk"] = f"{cycle}:{ordinal}"
            rec["source_row_url"] = source_row_url
            for col in DATE_COLUMNS:
                rec[col] = _parse_date(rec[col])  # type: ignore[arg-type]
            for col in NUMERIC_COLUMNS:
                rec[col] = _parse_numeric(rec[col])  # type: ignore[arg-type]
            yield [rec[c] for c in DEST_COLUMNS]


def _reload_cycle(conn, cycle: str, rows: Iterable[list]) -> int:
    """TRUNCATE-and-reload one cycle's rows (delete-by-cycle then COPY)."""
    conn.execute(
        pgsql.SQL("DELETE FROM public.{} WHERE cycle = %s").format(
            pgsql.Identifier(RAW_TABLE)
        ),
        (cycle,),
    )
    copy_stmt = pgsql.SQL("COPY public.{} ({}) FROM STDIN").format(
        pgsql.Identifier(RAW_TABLE),
        pgsql.SQL(", ").join(pgsql.Identifier(c) for c in DEST_COLUMNS),
    )
    count = 0
    with conn.cursor() as cur, cur.copy(copy_stmt) as copy:
        for row in rows:
            copy.write_row(row)
            count += 1
    conn.commit()
    return count


def _project_person_candidates(conn) -> int:
    """Insert distinct normalized donor names as app.person candidates.

    source_pk = the normalized donor name (stable donor reference derived
    from the file). One candidate row per distinct normalized name across
    all loaded cycles. Idempotent via the UNIQUE constraint.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app.person
                (normalized_name, display_name, source_dataset, source_pk)
            SELECT DISTINCT ON (c.normalized_donor_name)
                   c.normalized_donor_name,
                   c.donor_name,
                   'cfb_donations',
                   c.normalized_donor_name
            FROM public.cfb_contributions AS c
            WHERE c.normalized_donor_name IS NOT NULL
            ORDER BY c.normalized_donor_name, c.donor_name
            ON CONFLICT (normalized_name, source_dataset, source_pk)
                DO NOTHING
            """
        )
        inserted = cur.rowcount
    conn.commit()
    return inserted


# --------------------------------------------------------------------------
# Entry point (load_custom contract)


def load(settings, conn, entry: dict, root_dir: Path) -> None:
    """Discover cycles, download + reload the most recent N, project people."""
    session = requests.Session()
    cycles = discover_cycles(session)
    selected = cycles[:N_CYCLES]
    log.info(
        "CFB: loading most recent %d cycles: %s",
        len(selected),
        ", ".join(y for y, _ in selected),
    )

    max_rows_raw = os.environ.get(MAX_ROWS_ENV)
    max_rows = int(max_rows_raw) if max_rows_raw else None
    if max_rows is not None:
        log.warning(
            "CFB: %s=%d set — bounded ingest, NOT a full production load",
            MAX_ROWS_ENV,
            max_rows,
        )

    download_dir = Path(root_dir) / "cfb"
    download_dir.mkdir(parents=True, exist_ok=True)

    total = 0
    for cycle, url in selected:
        dest = download_dir / f"{cycle}_contributions.csv"
        log.info("CFB %s: downloading %s", cycle, url)
        download_file(url, str(dest))
        rows = iter_rows(dest, cycle, DATA_LIBRARY_URL, max_rows)
        n = _reload_cycle(conn, cycle, rows)
        total += n
        log.info("CFB %s: loaded %d contribution rows", cycle, n)
        # Free disk: bounded local runs keep the temp CSV out of the way.
        if max_rows is not None:
            dest.unlink(missing_ok=True)

    candidates = _project_person_candidates(conn)
    log.info(
        "CFB: %d total contribution rows across %d cycles; %d new person "
        "candidates projected",
        total,
        len(selected),
        candidates,
    )
