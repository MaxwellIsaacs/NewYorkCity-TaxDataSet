"""Custom loader for 311 housing service requests (Socrata erm2-nwe9).

Loads into ``public.raw_311_housing`` — the native, month-partitioned
(RANGE on ``created_date``) table owned by migration 3e01. The dataset is
ENORMOUS (~4M rows even filtered, all of it unfiltered), so this loader
ALWAYS applies the canonical housing complaint-type ``$where`` from
``datasets.yml`` (``socrata_where``) server-side and NEVER downloads the
unfiltered set. ``build_where()`` is the single source of that filter and a
guard test asserts it is always non-empty and sent on every request.

Partition routing: each page is bucketed by calendar month of
``created_date``; the loader calls ``app.ensure_311_month_partition(date)``
for each distinct month it encounters before COPYing, so new-month
partitions are auto-created on demand. Rows with a NULL/unparseable
``created_date`` land in the DEFAULT partition (3e01).

Module-name note: the dataset slug ``311_housing`` is not a legal Python
identifier, so this module is named ``r311_housing`` and is invoked directly
(``python -m ingest.r311_housing``) or imported by tests; it also exposes the
``load(settings, conn, entry, root_dir)`` contract for symmetry with the
custom-loader interface.

Disk note: ``--limit`` / ``--since`` bound the local verification pull; the
production path is slicing-free (filter is the only bound).
"""

from __future__ import annotations

import argparse
import datetime
import io
import logging
import sys
from typing import Any, Iterable

import requests
from psycopg import sql as pgsql

log = logging.getLogger(__name__)

SOCRATA_RESOURCE_URL = "https://data.cityofnewyork.us/resource/{id}.csv"
SOCRATA_PAGE_SIZE = 50_000
SOCRATA_TIMEOUT = 300

TABLE = "raw_311_housing"

# Columns written to raw_311_housing, matching 3e01's TEXT_COLUMNS plus the
# typed partition key created_date. Order here is the COPY column order.
PARTITION_KEY = "created_date"
TEXT_COLUMNS = [
    "unique_key",
    "closed_date",
    "agency",
    "agency_name",
    "complaint_type",
    "descriptor",
    "descriptor_2",
    "location_type",
    "incident_zip",
    "incident_address",
    "street_name",
    "address_type",
    "city",
    "status",
    "resolution_description",
    "resolution_action_updated_date",
    "community_board",
    "council_district",
    "police_precinct",
    "bbl",
    "borough",
    "x_coordinate_state_plane",
    "y_coordinate_state_plane",
    "open_data_channel_type",
    "park_facility_name",
    "park_borough",
    "latitude",
    "longitude",
]
# Socrata fields we $select (created_date first so we can route).
SELECT_FIELDS = [PARTITION_KEY] + TEXT_COLUMNS
COPY_COLUMNS = [PARTITION_KEY] + TEXT_COLUMNS


def build_where(entry: dict[str, Any], since: str | None = None) -> str:
    """Return the server-side ``$where`` — NEVER empty.

    The canonical housing complaint-type filter from datasets.yml
    (``socrata_where``) is mandatory; this function refuses to run without
    it (downloading the unfiltered dataset is forbidden). ``since`` adds an
    optional ``created_date >=`` bound for the local verification pull only.
    """
    base = (entry.get("socrata_where") or "").strip()
    if not base:
        raise ValueError(
            "311_housing has no socrata_where filter — refusing to ingest the "
            "unfiltered dataset (datasets.yml must carry the complaint-type "
            "filter)"
        )
    where = f"({base})"
    if since:
        where += f" AND created_date >= '{since}'"
    return where


def load(settings, conn, entry: dict[str, Any], root_dir, *, since: str | None = None,
         limit: int | None = None) -> int:
    """Load filtered 311 housing rows into the month-partitioned table.

    Returns the number of rows loaded. ``since``/``limit`` bound local
    verification pulls; production passes neither.
    """
    socrata_id = entry["socrata_id"]
    where = build_where(entry, since)

    session = requests.Session()
    if settings.socrata_app_token:
        session.headers["X-App-Token"] = settings.socrata_app_token

    ensured_months: set[str] = set()
    offset = 0
    total = 0
    columns: list[str] | None = None
    while True:
        page_size = SOCRATA_PAGE_SIZE
        if limit is not None:
            remaining = limit - total
            if remaining <= 0:
                break
            page_size = min(page_size, remaining)
        params = {
            "$select": ", ".join(SELECT_FIELDS),
            "$where": where,            # ALWAYS sent
            "$order": ":id",
            "$limit": str(page_size),
            "$offset": str(offset),
        }
        resp = session.get(
            SOCRATA_RESOURCE_URL.format(id=socrata_id),
            params=params,
            timeout=SOCRATA_TIMEOUT,
        )
        resp.raise_for_status()
        import csv

        reader = csv.reader(io.StringIO(resp.text))
        rows = list(reader)
        if not rows:
            break
        header, data = rows[0], rows[1:]
        if not data:
            break
        if columns is None:
            columns = header
        _ensure_partitions(conn, data, header, ensured_months)
        _copy_rows(conn, header, data)
        total += len(data)
        log.info("r311_housing: %d rows loaded so far", total)
        if len(data) < page_size:
            break
        offset += page_size

    conn.commit()
    log.info("r311_housing DONE: %d rows loaded (where=%s)", total, where)
    return total


def _month_of(created_raw: str | None) -> datetime.date | None:
    if not created_raw:
        return None
    try:
        # Socrata floating timestamp: 'YYYY-MM-DDTHH:MM:SS(.sss)'
        d = datetime.date.fromisoformat(created_raw[:10])
    except ValueError:
        return None
    return d.replace(day=1)


def _ensure_partitions(
    conn, data: Iterable[list[str]], header: list[str], ensured: set[str]
) -> None:
    """Create any month partition referenced by this page that is new."""
    idx = header.index(PARTITION_KEY)
    months: set[datetime.date] = set()
    for r in data:
        m = _month_of(r[idx])
        if m and m.isoformat() not in ensured:
            months.add(m)
    for m in sorted(months):
        conn.execute("SELECT app.ensure_311_month_partition(%s)", (m,))
        ensured.add(m.isoformat())
    if months:
        conn.commit()


def _copy_rows(conn, header: list[str], data: list[list[str]]) -> None:
    # Reorder/select source columns into COPY_COLUMNS order; missing source
    # columns become NULL.
    src_index = {name: i for i, name in enumerate(header)}
    stmt = pgsql.SQL("COPY {} ({}) FROM STDIN").format(
        pgsql.Identifier(TABLE),
        pgsql.SQL(", ").join(pgsql.Identifier(c) for c in COPY_COLUMNS),
    )
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for r in data:
            out = []
            for c in COPY_COLUMNS:
                i = src_index.get(c)
                v = r[i] if i is not None and i < len(r) else None
                out.append(v if v not in ("", None) else None)
            copy.write_row(out)


# --------------------------------------------------------------------------
# Standalone CLI (the frozen run.py dispatches 311_housing via socrata_direct;
# this partitioned path is invoked directly).


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="python -m ingest.r311_housing")
    parser.add_argument("--since", help="created_date >= bound (YYYY-MM-DD), local pulls only")
    parser.add_argument("--limit", type=int, help="cap total rows, local pulls only")
    args = parser.parse_args(argv)

    from common.settings import Settings
    from ingest import db
    from ingest.registry import REGISTRY_PATH, by_slug, load_registry

    settings = Settings()
    entry = by_slug(load_registry(REGISTRY_PATH))["311_housing"]
    with db.connect(settings.database_url) as conn:
        db.ensure_app_tables(conn)
        rows_before = db.table_rowcount(conn, "raw_311_housing")
        log_id = db.start_ingest_log(conn, "311_housing", rows_before)
        try:
            load(settings, conn, entry, None, since=args.since, limit=args.limit)
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            db.finish_ingest_log(conn, log_id, status="failure", error=f"{type(exc).__name__}: {exc}")
            raise
        rows_after = db.table_rowcount(conn, "raw_311_housing")
        db.finish_ingest_log(conn, log_id, status="success", rows_after=rows_after)
        # Run the fact projection (mirrors run.py's post-load hook).
        from pathlib import Path

        fact = Path(__file__).resolve().parents[1] / "db" / "facts" / "311_housing.sql"
        if fact.exists():
            conn.execute(fact.read_text(encoding="utf-8"))
            conn.commit()
    print(f"311_housing: success ({rows_after} rows in raw_311_housing)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
