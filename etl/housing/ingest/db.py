"""Database helpers for the ingest pipeline.

Bootstrap DDL: task 2.b owns the authoritative alembic migration for all
``app.*`` objects, but ingest must be runnable before/without it, so we
create exactly the agreed contract tables here with IF NOT EXISTS. The DDL
below is byte-for-byte the contract 2.b migrates — do not drift it.
"""

from __future__ import annotations

import datetime

import psycopg

BOOTSTRAP_DDL = """\
CREATE SCHEMA IF NOT EXISTS app;
CREATE TABLE IF NOT EXISTS app.ingest_log (
  id bigserial PRIMARY KEY,
  dataset_slug text NOT NULL,
  started_at timestamptz NOT NULL,
  finished_at timestamptz,
  rows_before bigint,
  rows_after bigint,
  status text NOT NULL CHECK (status IN ('running','success','failure')),
  error text
);
CREATE TABLE IF NOT EXISTS app.dataset_freshness (
  dataset_slug text PRIMARY KEY,
  socrata_id text,
  rows_updated_at timestamptz,
  view_last_modified timestamptz,
  last_ingest_at timestamptz,
  checked_at timestamptz NOT NULL
);
"""


def connect(dsn: str) -> psycopg.Connection:
    return psycopg.connect(dsn)


def ensure_app_tables(conn: psycopg.Connection) -> None:
    """Idempotently create the app schema bootstrap tables."""
    conn.execute(BOOTSTRAP_DDL)
    conn.commit()


def table_rowcount(conn: psycopg.Connection, table: str | None) -> int | None:
    """Exact rowcount of ``table`` (unqualified -> public), None if absent."""
    if not table:
        return None
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (table,))
        if cur.fetchone()[0] is None:
            return None
        # Loader-owned raw tables never contain user input, but quote anyway.
        cur.execute(
            psycopg.sql.SQL("SELECT count(*) FROM {}").format(
                psycopg.sql.Identifier(*table.split("."))
            )
        )
        return cur.fetchone()[0]


def start_ingest_log(conn: psycopg.Connection, slug: str, rows_before: int | None) -> int:
    """Insert a status='running' row; returns its id."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app.ingest_log (dataset_slug, started_at, rows_before, status)
            VALUES (%s, now(), %s, 'running')
            RETURNING id
            """,
            (slug, rows_before),
        )
        log_id = cur.fetchone()[0]
    conn.commit()
    return log_id


def finish_ingest_log(
    conn: psycopg.Connection,
    log_id: int,
    *,
    status: str,
    rows_after: int | None = None,
    error: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE app.ingest_log
        SET finished_at = now(), rows_after = %s, status = %s, error = %s
        WHERE id = %s
        """,
        (rows_after, status, error, log_id),
    )
    conn.commit()


def upsert_freshness(
    conn: psycopg.Connection,
    slug: str,
    *,
    socrata_id: str | None,
    rows_updated_at: datetime.datetime | None,
    view_last_modified: datetime.datetime | None,
    last_ingest_at: datetime.datetime | None = None,
) -> None:
    """Upsert app.dataset_freshness by slug, always bumping checked_at.

    ``last_ingest_at`` is only overwritten when a non-null value is given.
    """
    conn.execute(
        """
        INSERT INTO app.dataset_freshness
          (dataset_slug, socrata_id, rows_updated_at, view_last_modified,
           last_ingest_at, checked_at)
        VALUES (%s, %s, %s, %s, %s, now())
        ON CONFLICT (dataset_slug) DO UPDATE SET
          socrata_id = EXCLUDED.socrata_id,
          rows_updated_at = COALESCE(EXCLUDED.rows_updated_at,
                                     app.dataset_freshness.rows_updated_at),
          view_last_modified = COALESCE(EXCLUDED.view_last_modified,
                                        app.dataset_freshness.view_last_modified),
          last_ingest_at = COALESCE(EXCLUDED.last_ingest_at,
                                    app.dataset_freshness.last_ingest_at),
          checked_at = now()
        """,
        (slug, socrata_id, rows_updated_at, view_last_modified, last_ingest_at),
    )
    conn.commit()
