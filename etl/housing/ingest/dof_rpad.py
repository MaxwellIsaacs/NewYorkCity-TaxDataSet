"""DOF exemption-detail companion loader for the ``dof_rpad`` slug.

Background
----------
The registered ``dof_rpad`` dataset is DOF RPAD **Property Valuation and
Assessment Data** (Socrata ``8y4t-faws``), loaded by nycdb into
``public.dof_property_valuation_and_assessments``. That table carries, per
BBL, the tax class, the assessed / market values and the *total* exempt
value (``curactextot``) — but it does **not** carry the exemption *codes*
that identify which program (J-51 / 421-a / 421-g / ICAP) granted the
exemption. Those codes live in a separate DOF release, the **Property
Exemption Detail** dataset (Socrata ``muvi-b6kx``), one row per
(BBL, exemption-line).

``ingest/run.py`` drives the ``dof_rpad`` slug through nycdb (registry
``loader: nycdb``), so it never calls this module. This module is therefore
an explicit, documented **companion step** that downloads the Property
Exemption Detail into ``public.dof_exemptions`` so that the migration-owned
``app.bbl_tax`` can attach per-program exemption flags + derived $/yr.

Run it after ``just ingest --dataset dof_rpad``::

    python -m ingest.dof_rpad                 # full load
    python -m ingest.dof_rpad --where "boro='1'"   # bounded slice

``app.bbl_tax`` degrades gracefully when ``public.dof_exemptions`` is absent
(program flags read FALSE / $/yr NULL), so this step is optional but the
program flags are empty without it.

The codes that map to each program come from the authoritative DOF
**Exemption Classification Codes** lookup (Socrata ``myn9-hwsy``); the
mapping itself is encoded in the ``app.bbl_tax`` migration (``3d01``), not
here — this module only lands the raw rows.
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import sys

import requests
from psycopg import sql as pgsql

from common.settings import Settings
from ingest import db, socrata_meta

log = logging.getLogger("ingest.dof_rpad")

# Property Exemption Detail (DOF) — one row per (BBL, exemption line).
EXEMPTIONS_SOCRATA_ID = "muvi-b6kx"
EXEMPTIONS_TABLE = "dof_exemptions"
RESOURCE_URL = "https://data.cityofnewyork.us/resource/{id}.csv"
PAGE_SIZE = 50_000
TIMEOUT = 300

# The slim set of columns app.bbl_tax / db/facts read. We keep the load
# narrow on purpose (the upstream row is 70 columns) so the raw table stays
# small. parid is the 10-char BBL; exmp_code is the program code; curexmptot
# is the current exempt total for this exemption line; fintaxclass is the
# final tax class (may carry a subclass letter, e.g. '2C').
COLUMNS = ("parid", "boro", "block", "lot", "exmp_code", "curexmptot",
           "finexmptot", "fintaxclass", "year")


def load_exemptions(settings: Settings, conn, where: str | None = None) -> int:
    """Stream Property Exemption Detail into ``public.dof_exemptions``.

    Recreates the (all-text) raw table and COPYs the slim ``COLUMNS`` set in
    pages from the Socrata resource API. Returns the number of rows loaded.
    Honors an optional Socrata ``$where`` for bounded local verification.
    """
    headers = {}
    if settings.socrata_app_token:
        headers["X-App-Token"] = settings.socrata_app_token
    session = requests.Session()
    session.headers.update(headers)

    _recreate_table(conn)

    select = ",".join(COLUMNS)
    offset = 0
    total = 0
    while True:
        params = {
            "$select": select,
            "$order": "parid,exmp_code,exmp_seq",
            "$limit": str(PAGE_SIZE),
            "$offset": str(offset),
        }
        if where:
            params["$where"] = where
        resp = session.get(
            RESOURCE_URL.format(id=EXEMPTIONS_SOCRATA_ID), params=params, timeout=TIMEOUT
        )
        resp.raise_for_status()
        rows = list(csv.reader(io.StringIO(resp.text)))
        if not rows:
            break
        data = rows[1:]  # drop the per-page header
        if data:
            _copy_rows(conn, data)
            total += len(data)
            log.info("dof_exemptions: %d rows so far", total)
        if len(data) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    conn.commit()
    log.info("dof_exemptions: loaded %d rows", total)
    return total


def _recreate_table(conn) -> None:
    ident = pgsql.Identifier(EXEMPTIONS_TABLE)
    cols = pgsql.SQL(", ").join(
        pgsql.SQL("{} text").format(pgsql.Identifier(c)) for c in COLUMNS
    )
    conn.execute(pgsql.SQL("DROP TABLE IF EXISTS {}").format(ident))
    conn.execute(pgsql.SQL("CREATE TABLE {} ({})").format(ident, cols))
    # Additive index for the per-BBL join app.bbl_tax performs.
    conn.execute(
        pgsql.SQL("CREATE INDEX {} ON {} (parid)").format(
            pgsql.Identifier(f"{EXEMPTIONS_TABLE}_parid_idx"), ident
        )
    )
    conn.commit()


def _copy_rows(conn, rows: list[list[str]]) -> None:
    stmt = pgsql.SQL("COPY {} ({}) FROM STDIN").format(
        pgsql.Identifier(EXEMPTIONS_TABLE),
        pgsql.SQL(", ").join(pgsql.Identifier(c) for c in COLUMNS),
    )
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row([v if v != "" else None for v in row])
    conn.commit()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(
        prog="python -m ingest.dof_rpad", description=__doc__.split("\n")[0]
    )
    parser.add_argument(
        "--where", default=None, help="optional Socrata $where for a bounded slice"
    )
    args = parser.parse_args(argv)

    settings = Settings()
    with db.connect(settings.database_url) as conn:
        db.ensure_app_tables(conn)
        rows_before = db.table_rowcount(conn, EXEMPTIONS_TABLE)
        log_id = db.start_ingest_log(conn, "dof_exemptions", rows_before)
        try:
            total = load_exemptions(settings, conn, where=args.where)
        except Exception as exc:  # noqa: BLE001 - record then re-raise
            conn.rollback()
            db.finish_ingest_log(
                conn, log_id, status="failure", error=f"{type(exc).__name__}: {exc}"
            )
            raise
        rows_after = db.table_rowcount(conn, EXEMPTIONS_TABLE)
        db.finish_ingest_log(conn, log_id, status="success", rows_after=rows_after)
        fresh = socrata_meta.fetch_view_metadata(
            EXEMPTIONS_SOCRATA_ID, settings.socrata_app_token
        )
        socrata_meta.record_freshness(
            conn,
            "dof_exemptions",
            fresh,
            last_ingest_at=__import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            ),
        )
        print(f"dof_exemptions: loaded {total} rows (rows_after={rows_after})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
