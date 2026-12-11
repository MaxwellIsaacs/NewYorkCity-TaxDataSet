"""Refresh the task-5.b materialized summary views (``just refresh-views``).

Entry point: ``python -m etl.refresh_views``.

Refreshes the four ``app.*_summary`` materialized views built by migration
``5b01``:

    app.bbl_summary, app.portfolio_summary, app.person_summary,
    app.entity_summary

Each is refreshed ``CONCURRENTLY`` (no read lock — the API keeps serving the
previous snapshot while the new one builds), which is why migration 5b01 gives
every view a UNIQUE index on its key. The views are refreshed in a fixed
dependency order and each view's wall-clock is logged; ``--view <name>``
refreshes just one.

Never-populated fallback: ``REFRESH MATERIALIZED VIEW CONCURRENTLY`` is illegal
on a matview that has never held data (one created ``WITH NO DATA`` and not yet
refreshed). On the first run we detect ``pg_class.relispopulated = false`` and
fall back to a plain (non-concurrent) ``REFRESH`` for that view, logging a
warning. Subsequent runs use the concurrent path.
"""

from __future__ import annotations

import argparse
import importlib.util
import logging
import time
from pathlib import Path

import psycopg

from common.settings import Settings

logger = logging.getLogger("etl.refresh_views")

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "db"
    / "migrations"
    / "5b01_summary_views.py"
)

# Refresh order. The summary views all read base/app tables (not each other),
# but a stable, documented order keeps logs/ops predictable and lets a future
# view that *does* depend on an earlier one slot in safely.
VIEW_ORDER: tuple[str, ...] = (
    "bbl_summary",
    "portfolio_summary",
    "person_summary",
    "entity_summary",
)


def _is_populated(cur: psycopg.Cursor, view: str) -> bool:
    """Return True if ``app.<view>`` currently holds data (relispopulated)."""
    cur.execute(
        """
        SELECT c.relispopulated
        FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'app' AND c.relname = %s AND c.relkind = 'm'
        """,
        (view,),
    )
    row = cur.fetchone()
    if row is None:
        raise RuntimeError(
            f"materialized view app.{view} does not exist "
            "(run `alembic upgrade heads` first)"
        )
    return bool(row[0])


def refresh_view(conn: psycopg.Connection, view: str) -> float:
    """Refresh one ``app.<view>``; return its wall-clock seconds.

    Uses ``CONCURRENTLY`` when the view is already populated, else falls back
    to a plain refresh (with a warning) to populate it the first time.
    """
    with conn.cursor() as cur:
        populated = _is_populated(cur, view)
        if populated:
            mode, sql = "concurrent", f"REFRESH MATERIALIZED VIEW CONCURRENTLY app.{view}"
        else:
            mode = "non-concurrent (first populate)"
            sql = f"REFRESH MATERIALIZED VIEW app.{view}"
            logger.warning(
                "app.%s has never been populated; falling back to a "
                "non-concurrent REFRESH (this run takes a read lock). "
                "Subsequent runs refresh CONCURRENTLY.",
                view,
            )
        start = time.monotonic()
        cur.execute(sql)
        elapsed = time.monotonic() - start
    logger.info("refreshed app.%s [%s] in %.2fs", view, mode, elapsed)
    return elapsed


def refresh_all(conn: psycopg.Connection, views: tuple[str, ...] = VIEW_ORDER) -> float:
    """Refresh ``views`` in order; return total wall-clock seconds."""
    total = 0.0
    for view in views:
        total += refresh_view(conn, view)
    logger.info("refreshed %d view(s) in %.2fs total", len(views), total)
    return total


def _load_view_ddl_module():
    """Import the 5b01 migration module (numeric filename -> manual import)."""
    spec = importlib.util.spec_from_file_location(
        "rml_5b01_summary_views", _MIGRATION_PATH
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_SHADOW_SUFFIX = "_new"


def rebuild_definitions(conn: psycopg.Connection) -> None:
    """Re-create the four view DEFINITIONS against currently-present objects.

    The 5b01 migration applies BEFORE its upstream dependencies (alembic
    sibling-branch ordering), so on a fresh DB the views are created as empty
    stubs. After the 3.*/4.a objects + ingested data are present, this re-runs
    the migration's idempotent builders so the views gain their real bodies.

    LIVE-SAFE SWAP (2026-08-17): the old flow dropped the views and re-created
    them in place, which made the following refresh a NON-concurrent first
    populate — an AccessExclusive lock held for the whole (long) populate,
    during which every live SSR page querying app.bbl_summary hung. Now the
    new definitions are built as shadow ``app.<view>_new`` matviews, populated
    off to the side (nobody reads the shadows, so the plain REFRESH locks
    nothing anyone uses), and then swapped in with near-instant DROP + RENAME.
    Readers block only for the rename instant, never for the populate. The
    swapped-in views are populated, so the subsequent refresh_all() runs
    CONCURRENTLY as usual.
    """
    from db.util import table_exists

    mod = _load_view_ddl_module()

    def tbl(schema: str, table: str) -> bool:
        return table_exists(conn, schema, table)

    def fn(qualified: str) -> bool:
        with conn.cursor() as cur:
            cur.execute(f"SELECT to_regproc('{qualified}') IS NOT NULL")
            return bool(cur.fetchone()[0])

    def col(schema: str, table: str, column: str) -> bool:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema=%s AND table_name=%s AND column_name=%s)",
                (schema, table, column),
            )
            return bool(cur.fetchone()[0])

    def execute_shadow(stmt: str) -> None:
        # Rewrite every reference to a summary view (and its derived index
        # names) to the shadow name, so the builders create app.<view>_new
        # without touching the live views.
        for view in VIEW_ORDER:
            stmt = stmt.replace(view, view + _SHADOW_SUFFIX)
        with conn.cursor() as cur:
            cur.execute(stmt)

    def execute(stmt: str) -> None:
        with conn.cursor() as cur:
            cur.execute(stmt)

    logger.info("rebuilding view definitions against current object presence")
    # 0. clear any shadow leftovers from an aborted previous run
    for view in VIEW_ORDER:
        execute(
            f"DROP MATERIALIZED VIEW IF EXISTS app.{view}{_SHADOW_SUFFIX} CASCADE"
        )
    # 1. create the new definitions as shadows (drop_all rewritten too: it
    #    only ever names the summary views, so it drops the just-cleared
    #    shadows — a no-op — and leaves the live views serving)
    mod.drop_all(execute_shadow)
    mod.create_all(execute_shadow, tbl, fn, col)
    # 2. populate the shadows; plain REFRESH is fine, nothing reads them
    for view in VIEW_ORDER:
        start = time.monotonic()
        execute(f"REFRESH MATERIALIZED VIEW app.{view}{_SHADOW_SUFFIX}")
        logger.info(
            "populated shadow app.%s%s in %.2fs",
            view,
            _SHADOW_SUFFIX,
            time.monotonic() - start,
        )
    # 3. near-instant swap, one transaction per view
    for view in VIEW_ORDER:
        with conn.transaction():
            execute(f"DROP MATERIALIZED VIEW IF EXISTS app.{view} CASCADE")
            execute(
                f"ALTER MATERIALIZED VIEW app.{view}{_SHADOW_SUFFIX} "
                f"RENAME TO {view}"
            )
        # restore canonical index names (dropped with the old view above), so
        # a future rebuild's shadow index names cannot collide
        with conn.cursor() as cur:
            cur.execute(
                "SELECT indexname FROM pg_indexes "
                "WHERE schemaname = 'app' AND tablename = %s "
                "AND indexname LIKE %s",
                (view, "%" + _SHADOW_SUFFIX + "%"),
            )
            for (ixname,) in cur.fetchall():
                execute(
                    f"ALTER INDEX app.{ixname} RENAME TO "
                    f"{ixname.replace(_SHADOW_SUFFIX, '')}"
                )
        logger.info("swapped app.%s%s -> app.%s", view, _SHADOW_SUFFIX, view)


def main() -> None:
    parser = argparse.ArgumentParser(description="Refresh the 5.b summary matviews.")
    parser.add_argument(
        "--view",
        choices=VIEW_ORDER,
        help="Refresh only this view (default: all four, in dependency order).",
    )
    parser.add_argument(
        "--dsn",
        help="Postgres DSN (default: settings.database_url / DATABASE_URL).",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help=(
            "Re-create the view DEFINITIONS against currently-present upstream "
            "objects before refreshing (run once after a full ingest; the "
            "following refresh is a non-concurrent first populate)."
        ),
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )

    dsn = args.dsn or Settings().database_url
    views = (args.view,) if args.view else VIEW_ORDER

    # autocommit: REFRESH MATERIALIZED VIEW CONCURRENTLY must run outside an
    # explicit transaction block.
    with psycopg.connect(dsn, autocommit=True) as conn:
        if args.rebuild:
            if args.view:
                parser.error("--rebuild rebuilds all four views; omit --view")
            rebuild_definitions(conn)
        refresh_all(conn, views)


if __name__ == "__main__":
    main()
