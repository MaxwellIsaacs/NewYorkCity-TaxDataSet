"""Shared helpers for migrations and DB-facing code.

The key convention: migrations that touch **raw nycdb-loaded tables**
(adding indexes, the ``portfolio_id`` column, ...) must guard with
:func:`table_exists` and log-and-skip when the raw table has not been
ingested yet, because raw tables are loader-owned and may not exist on a
fresh database. See ``db/README.md``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("alembic.runtime.migration")

_TABLE_EXISTS_SQL = """
SELECT EXISTS (
  SELECT 1
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = %s
    AND c.relname = %s
    AND c.relkind IN ('r', 'p')  -- ordinary or partitioned table
)
"""


def table_exists(conn_or_op, schema: str, table: str) -> bool:
    """Return True if an ordinary/partitioned table ``schema.table`` exists.

    Accepts any of:
    - the alembic ``op`` object (``alembic.op`` inside a migration),
    - a SQLAlchemy ``Connection``,
    - a DB-API connection (e.g. psycopg).
    """
    if hasattr(conn_or_op, "get_bind"):  # alembic Operations proxy
        conn_or_op = conn_or_op.get_bind()
    if hasattr(conn_or_op, "exec_driver_sql"):  # SQLAlchemy Connection
        return bool(
            conn_or_op.exec_driver_sql(_TABLE_EXISTS_SQL, (schema, table)).scalar()
        )
    # DB-API connection (psycopg): connection.execute returns a cursor.
    cur = conn_or_op.cursor()
    try:
        cur.execute(_TABLE_EXISTS_SQL, (schema, table))
        row = cur.fetchone()
        return bool(row and row[0])
    finally:
        cur.close()


def skip_unless_table(conn_or_op, schema: str, table: str) -> bool:
    """Guard for migrations over raw nycdb tables.

    Returns True when ``schema.table`` exists; otherwise logs the skip and
    returns False. Typical use inside a migration::

        from db.util import skip_unless_table

        def upgrade():
            if not skip_unless_table(op, "public", "hpd_contacts"):
                return
            op.execute("CREATE INDEX ...")
    """
    if table_exists(conn_or_op, schema, table):
        return True
    logger.info(
        "raw table %s.%s not ingested yet; skipping its DDL "
        "(see db/README.md 'Raw-table guard' for how to apply it later)",
        schema,
        table,
    )
    return False
