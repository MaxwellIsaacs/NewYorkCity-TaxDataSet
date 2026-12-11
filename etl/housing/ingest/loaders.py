"""Dataset loaders: nycdb (vendored), generic Socrata CSV, custom modules.

nycdb importability (no flake.nix edits): the submodule's ``src`` directory
plus ``vendor/.pydeps`` (created by ``ingest/bootstrap.sh`` for the three
deps the dev shell lacks: tqdm/openpyxl/xlrd) are prepended to ``sys.path``
by :func:`ensure_vendor_path` before ``nycdb`` is imported.
"""

from __future__ import annotations

import argparse
import csv
import getpass
import importlib
import io
import logging
import sys
from pathlib import Path
from typing import Any

import psycopg
import requests
from psycopg import sql as pgsql

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
VENDOR_NYCDB_SRC = REPO_ROOT / "vendor" / "nycdb" / "src"
VENDOR_PYDEPS = REPO_ROOT / "vendor" / ".pydeps"

SOCRATA_RESOURCE_URL = "https://data.cityofnewyork.us/resource/{id}.csv"
SOCRATA_PAGE_SIZE = 50_000
SOCRATA_TIMEOUT = 300

# Bulk file downloads: connect timeout, per-socket-read timeout, attempts.
# nycdb's own download_file() has NO timeout and hangs forever when Socrata
# silently drops the connection mid-stream, so we download the files
# ourselves (nycdb skips any dest file that already exists and is non-empty).
DOWNLOAD_TIMEOUT = (30, 300)
DOWNLOAD_ATTEMPTS = 4
DOWNLOAD_CHUNK = 1 << 20  # 1 MiB


class LoaderUnavailable(RuntimeError):
    """The loader for this dataset cannot run yet (e.g. phase-3 module)."""


def ensure_vendor_path() -> None:
    """Make the vendored nycdb (and its pip-installed deps) importable."""
    if not (VENDOR_NYCDB_SRC / "nycdb").is_dir():
        raise LoaderUnavailable(
            "vendor/nycdb submodule is not checked out — run: git submodule update --init"
        )
    for p in (VENDOR_PYDEPS, VENDOR_NYCDB_SRC):
        s = str(p)
        if s not in sys.path:
            sys.path.insert(0, s)
    try:
        import nycdb  # noqa: F401
    except ImportError as exc:
        raise LoaderUnavailable(
            f"vendored nycdb failed to import ({exc}) — run: bash ingest/bootstrap.sh"
        ) from exc


def nycdb_args(database_url: str, root_dir: Path) -> argparse.Namespace:
    """Translate our DSN into the Namespace nycdb's Dataset/Database expect."""
    params = psycopg.conninfo.conninfo_to_dict(database_url)
    return argparse.Namespace(
        user=params.get("user") or getpass.getuser(),
        # nycdb interpolates this into a libpq keyword string; quoted empty
        # keeps "password=''" valid when the DSN carries no password.
        password=params.get("password") or "''",
        host=params.get("host") or "localhost",
        database=params.get("dbname") or params.get("database"),
        port=str(params.get("port") or 5432),
        root_dir=str(root_dir),
        hide_progress=True,
    )


def load_nycdb(entry: dict[str, Any], database_url: str, root_dir: Path) -> None:
    """Download + (re)import one nycdb dataset (drops its tables first)."""
    ensure_vendor_path()
    from nycdb.dataset import Dataset

    name = entry.get("nycdb_dataset") or entry["slug"]
    args = nycdb_args(database_url, root_dir)
    ds = Dataset(name, args=args)
    log.info("nycdb: downloading files for dataset %r", name)
    for f in ds.files:
        download_file(f.url, f.dest)
    log.info("nycdb: importing dataset %r", name)
    ds.setup_db()
    ds.drop()  # nycdb's CREATE TABLE is not idempotent; reload replaces.
    ds.db_import()


def download_file(url: str, dest: str) -> None:
    """Download ``url`` to ``dest`` with timeouts, retries and atomic rename.

    Skips the download when ``dest`` already exists and is non-empty (same
    contract as nycdb's downloader, so pre-placed files are honored — useful
    for bounded test ingests).
    """
    dest_path = Path(dest)
    if dest_path.exists() and dest_path.stat().st_size > 0:
        log.info("download: %s already present, skipping", dest_path)
        return
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part = dest_path.with_name(dest_path.name + ".part")

    last_exc: Exception | None = None
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            with requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT) as resp:
                resp.raise_for_status()
                written = 0
                next_mark = 256 * DOWNLOAD_CHUNK
                with open(part, "wb") as fh:
                    for chunk in resp.iter_content(DOWNLOAD_CHUNK):
                        fh.write(chunk)
                        written += len(chunk)
                        if written >= next_mark:
                            log.info(
                                "download: %s — %d MiB", dest_path.name, written >> 20
                            )
                            next_mark += 256 * DOWNLOAD_CHUNK
            part.rename(dest_path)
            log.info("download: %s complete (%d MiB)", dest_path.name, written >> 20)
            return
        except requests.RequestException as exc:
            last_exc = exc
            part.unlink(missing_ok=True)
            log.warning(
                "download attempt %d/%d for %s failed: %s",
                attempt,
                DOWNLOAD_ATTEMPTS,
                url,
                exc,
            )
    raise RuntimeError(
        f"download failed after {DOWNLOAD_ATTEMPTS} attempts: {url}"
    ) from last_exc


def load_socrata_direct(
    conn: psycopg.Connection,
    entry: dict[str, Any],
    app_token: str | None = None,
) -> int:
    """Generic Socrata CSV export load, honoring ``socrata_where``.

    Streams the resource-API CSV export in pages into a freshly recreated
    all-text table named ``entry['nycdb_table']``. Returns rows loaded.
    Typing/indexing of these raw tables is downstream (phase 3) work.
    """
    socrata_id = entry["socrata_id"]
    table = entry["nycdb_table"]
    where = entry.get("socrata_where")

    headers = {}
    if app_token:
        headers["X-App-Token"] = app_token

    session = requests.Session()
    session.headers.update(headers)

    offset = 0
    total = 0
    columns: list[str] | None = None
    while True:
        params: dict[str, str] = {
            "$order": ":id",
            "$limit": str(SOCRATA_PAGE_SIZE),
            "$offset": str(offset),
        }
        if where:
            params["$where"] = where
        resp = session.get(
            SOCRATA_RESOURCE_URL.format(id=socrata_id),
            params=params,
            timeout=SOCRATA_TIMEOUT,
        )
        resp.raise_for_status()
        reader = csv.reader(io.StringIO(resp.text))
        rows = list(reader)
        if not rows:
            break
        header, data = rows[0], rows[1:]
        if columns is None:
            columns = [_sanitize_column(c) for c in header]
            _recreate_text_table(conn, table, columns)
        if data:
            _copy_rows(conn, table, columns, data)
            total += len(data)
            log.info("socrata_direct %s: %d rows so far", entry["slug"], total)
        if len(data) < SOCRATA_PAGE_SIZE:
            break
        offset += SOCRATA_PAGE_SIZE
    conn.commit()
    return total


def load_custom(settings, conn, entry: dict[str, Any], root_dir: Path) -> None:
    """Delegate to ``ingest/<slug>.py`` if it exists (phase-3 modules).

    Contract: the module exposes ``load(settings, conn, entry, root_dir)``
    and owns its destination tables end to end.
    """
    slug = entry["slug"]
    module_name = f"ingest.{slug}"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name == module_name:
            raise LoaderUnavailable(
                f"custom loader ingest/{slug}.py is not implemented yet "
                "(phase-3 work); skipping is expected for now"
            ) from None
        raise
    module.load(settings, conn, entry, root_dir)


def _sanitize_column(name: str) -> str:
    cleaned = "".join(c if c.isalnum() else "_" for c in name.strip().lower())
    cleaned = cleaned.strip("_") or "col"
    if cleaned[0].isdigit():
        cleaned = "_" + cleaned
    return cleaned


def _recreate_text_table(conn, table: str, columns: list[str]) -> None:
    ident = pgsql.Identifier(table)
    cols = pgsql.SQL(", ").join(
        pgsql.SQL("{} text").format(pgsql.Identifier(c)) for c in columns
    )
    conn.execute(pgsql.SQL("DROP TABLE IF EXISTS {}").format(ident))
    conn.execute(pgsql.SQL("CREATE TABLE {} ({})").format(ident, cols))
    conn.commit()


def _copy_rows(conn, table: str, columns: list[str], rows: list[list[str]]) -> None:
    stmt = pgsql.SQL("COPY {} ({}) FROM STDIN").format(
        pgsql.Identifier(table),
        pgsql.SQL(", ").join(pgsql.Identifier(c) for c in columns),
    )
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row([v if v != "" else None for v in row])
    conn.commit()
