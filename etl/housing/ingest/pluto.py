"""PLUTO custom loader (registry slug ``pluto``, ``loader: custom``).

PLUTO (Primary Land Use Tax Lot Output) is a *quarterly, versioned* DCP
release rather than a live Socrata feed, so it is loaded by this module
(``ingest/run.py`` delegates ``loader: custom`` slugs to
``ingest/<slug>.load(settings, conn, entry, root_dir)``).

What it does
------------
1. **Discovers** the latest release from DCP's "BYTES of the Big Apple"
   PLUTO archive by probing the published CSV-zip URL pattern
   (``…/bytes/pluto/nyc_pluto_<rel>_csv.zip``) from the newest plausible
   ``<YY>v<Q>`` release downward and taking the first that resolves. No HTML
   scraping — the archive's per-release zip naming is stable and the probe
   degrades to the newest hit.
2. **Downloads** that release's CSV zip (reusing an already-present file,
   same contract as ``ingest.loaders.download_file``) and extracts the inner
   ``pluto_<rel>.csv``.
3. **Loads** the slim column set the downstream tax layer needs into a typed
   ``public.pluto`` table (recreated each run), keyed per BBL.
4. **Records the loaded release version** in ``app.dataset_freshness`` for
   the ``pluto`` slug: ``socrata_id`` carries the release string (e.g.
   ``26v1``) and ``rows_updated_at`` its derived release date, so the version
   actually loaded is queryable. The ``db/facts/pluto.sql`` projection puts
   the same version into each fact's ``source_pk`` and ``source_row_url``.

The full column richness of PLUTO is intentionally not mirrored: ``app``
only consumes ``bbl, unitsres, yearbuilt, bldgclass, lotarea`` (+ the
assessed/exempt totals kept for cross-checking RPAD). ``app.bbl_tax`` joins
``public.pluto`` per BBL for those four fields.
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import sys
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

import requests
from psycopg import sql as pgsql

from common.settings import Settings
from ingest import db, socrata_meta
from ingest.loaders import download_file

log = logging.getLogger("ingest.pluto")

# DCP BYTES of the Big Apple — PLUTO CSV-zip archive URL pattern. <rel> is a
# release token like '26v1' (year 2026, version 1). Verified live 2026-06.
ARCHIVE_URL = (
    "https://s-media.nyc.gov/agencies/dcp/assets/files/zip/data-tools/bytes/"
    "pluto/nyc_pluto_{rel}_csv.zip"
)
# DCP publishes up to four versioned releases a year (v1..v4).
RELEASES_PER_YEAR = 4
USER_AGENT = "ratemylandlord-data/1.0 (+pluto ingest)"

# The slim, typed projection of PLUTO that the app consumes. Names match the
# PLUTO CSV header (lowercased); types mirror nycdb's pluto schema. Order is
# the COPY column order.
PLUTO_COLUMNS: dict[str, str] = {
    "bbl": "char(10)",
    "borough": "text",
    "block": "integer",
    "lot": "integer",
    "bldgclass": "text",
    "landuse": "smallint",
    "ownername": "text",
    "lotarea": "bigint",
    "bldgarea": "bigint",
    "numbldgs": "integer",
    "numfloors": "numeric",
    "unitsres": "integer",
    "unitstotal": "integer",
    "yearbuilt": "smallint",
    "assessland": "bigint",
    "assesstot": "bigint",
    "exempttot": "bigint",
    "version": "text",
}
_INT_COLS = {
    "block", "landuse", "lotarea", "bldgarea", "numbldgs", "unitsres",
    "unitstotal", "yearbuilt", "assessland", "assesstot", "exempttot", "lot",
}
_NUM_COLS = {"numfloors"}

COPY_BATCH = 25_000


# --------------------------------------------------------------------------
# Release discovery


def _release_exists(rel: str, session: requests.Session) -> bool:
    """True if the CSV zip for release ``rel`` resolves (ranged GET probe)."""
    try:
        resp = session.get(
            ARCHIVE_URL.format(rel=rel),
            headers={"Range": "bytes=0-1"},
            timeout=40,
            stream=True,
            allow_redirects=True,
        )
        ok = resp.status_code in (200, 206) and "zip" in (
            resp.headers.get("content-type", "")
        )
        resp.close()
        return ok
    except requests.RequestException:
        return False


def discover_latest_release(today: date | None = None) -> str:
    """Return the newest available PLUTO release token, e.g. ``'26v1'``.

    Probes ``<yy>v<q>`` from the current year + 1 (a release can lead the
    calendar) down to a floor a few years back, newest-first, taking the
    first URL that resolves. Raises if nothing is found (network down or the
    archive moved — surfaced loudly rather than silently loading stale data).
    """
    today = today or date.today()
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    start_year = today.year + 1  # releases can be stamped ahead of the month
    floor_year = today.year - 3
    for year in range(start_year, floor_year - 1, -1):
        yy = f"{year % 100:02d}"
        for q in range(RELEASES_PER_YEAR, 0, -1):
            rel = f"{yy}v{q}"
            if _release_exists(rel, session):
                log.info("pluto: discovered latest release %s", rel)
                return rel
    raise RuntimeError(
        "pluto: no release resolved under " + ARCHIVE_URL.format(rel="<yyvN>")
        + " — DCP archive may have moved"
    )


def release_date(rel: str) -> date:
    """Approximate publication date of a ``<yy>v<q>`` release.

    DCP issues v1..v4 roughly each quarter; we map them to a representative
    month so ``rows_updated_at`` orders correctly. This is provenance, not a
    contractual date (PLUTO is quarterly and lags — see caveats).
    """
    yy, _, q = rel.partition("v")
    year = 2000 + int(yy)
    month = {"1": 1, "2": 4, "3": 7, "4": 10}.get(q, 1)
    return date(year, month, 1)


# --------------------------------------------------------------------------
# Load


def load(settings: Settings, conn, entry: dict, root_dir: Path) -> None:
    """``ingest.run`` custom-loader entrypoint. Discovers + loads PLUTO."""
    rel = discover_latest_release()
    total = load_release(conn, rel, Path(root_dir))
    _record_version(conn, rel, total)
    log.info("pluto: loaded release %s (%d rows)", rel, total)


def load_release(conn, rel: str, root_dir: Path) -> int:
    """Download + load PLUTO release ``rel`` into ``public.pluto``. Returns rows."""
    url = ARCHIVE_URL.format(rel=rel)
    dest = Path(root_dir) / "pluto" / f"nyc_pluto_{rel}_csv.zip"
    download_file(url, str(dest))
    inner = f"pluto_{rel}.csv"

    _recreate_table(conn)
    cols = list(PLUTO_COLUMNS)
    total = 0
    with zipfile.ZipFile(dest) as zf, zf.open(inner) as raw:
        reader = csv.DictReader(io.TextIOWrapper(raw, encoding="latin1", newline=""))
        # Normalize header to lowercase for robust mapping across releases.
        reader.fieldnames = [(f or "").strip().lower() for f in reader.fieldnames]
        batch: list[list] = []
        for row in reader:
            batch.append(_project_row(row))
            if len(batch) >= COPY_BATCH:
                _copy(conn, cols, batch)
                total += len(batch)
                batch = []
                log.info("pluto: %d rows so far", total)
        if batch:
            _copy(conn, cols, batch)
            total += len(batch)
    conn.commit()
    return total


def _project_row(row: dict) -> list:
    out = []
    for col in PLUTO_COLUMNS:
        v = (row.get(col) or "").strip()
        if col == "bbl":
            # PLUTO emits bbl as a float string ('2054800111.00000000').
            try:
                out.append(f"{int(float(v)):010d}" if v else None)
            except ValueError:
                out.append(None)
            continue
        if v == "":
            out.append(None)
        elif col in _INT_COLS:
            try:
                out.append(int(float(v)))
            except ValueError:
                out.append(None)
        elif col in _NUM_COLS:
            try:
                out.append(float(v))
            except ValueError:
                out.append(None)
        else:
            out.append(v)
    return out


def _recreate_table(conn) -> None:
    ident = pgsql.Identifier("pluto")
    coldefs = pgsql.SQL(", ").join(
        pgsql.SQL("{} " + t).format(pgsql.Identifier(c))
        for c, t in PLUTO_COLUMNS.items()
    )
    conn.execute(pgsql.SQL("DROP TABLE IF EXISTS {}").format(ident))
    conn.execute(pgsql.SQL("CREATE TABLE {} ({})").format(ident, coldefs))
    conn.execute(
        pgsql.SQL("CREATE INDEX {} ON {} (bbl)").format(
            pgsql.Identifier("pluto_bbl_idx"), ident
        )
    )
    conn.commit()


def _copy(conn, cols: list[str], rows: list[list]) -> None:
    stmt = pgsql.SQL("COPY {} ({}) FROM STDIN").format(
        pgsql.Identifier("pluto"),
        pgsql.SQL(", ").join(pgsql.Identifier(c) for c in cols),
    )
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row(row)


def _record_version(conn, rel: str, total: int) -> None:
    """Persist the loaded release into app.dataset_freshness for the slug."""
    fresh = socrata_meta.Freshness(
        socrata_id=rel,  # release token doubles as the source identifier
        rows_updated_at=datetime.combine(
            release_date(rel), datetime.min.time(), tzinfo=timezone.utc
        ),
    )
    socrata_meta.record_freshness(
        conn, "pluto", fresh, last_ingest_at=datetime.now(timezone.utc)
    )


# --------------------------------------------------------------------------
# Standalone entrypoint (mostly for verification; run.py uses load()).


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(
        prog="python -m ingest.pluto", description=__doc__.split("\n")[0]
    )
    parser.add_argument("--release", default=None, help="force a release token, e.g. 26v1")
    parser.add_argument(
        "--root-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "data",
        help="download directory",
    )
    args = parser.parse_args(argv)
    settings = Settings()
    rel = args.release or discover_latest_release()
    with db.connect(settings.database_url) as conn:
        db.ensure_app_tables(conn)
        log_id = db.start_ingest_log(conn, "pluto", db.table_rowcount(conn, "pluto"))
        try:
            total = load_release(conn, rel, args.root_dir)
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            db.finish_ingest_log(
                conn, log_id, status="failure", error=f"{type(exc).__name__}: {exc}"
            )
            raise
        db.finish_ingest_log(
            conn, log_id, status="success", rows_after=db.table_rowcount(conn, "pluto")
        )
        _record_version(conn, rel, total)
        sql_path = Path(__file__).resolve().parents[1] / "db" / "facts" / "pluto.sql"
        if sql_path.exists():
            conn.execute(sql_path.read_text(encoding="utf-8"))
            conn.commit()
        print(f"pluto: loaded release {rel} ({total} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
