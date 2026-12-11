"""OATH table indexes: respondent name + BBL, where the columns exist.

Revision ID: 3b01
Revises: 0001
Create Date: 2026-06-09

Spec 2.b asks for indexes on ``respondent_first_name``,
``respondent_last_name`` and ``violation_location_bbl`` on the OATH tables
"where present". The two OATH raw tables name (and have) those columns
differently, so each index is guarded on actual column existence:

- ``public.oath_hearings`` (nycdb, jz4z-kudi): physical columns are the
  nycdb 0.4.1 names ``respondentfirstname`` / ``respondentlastname``; the
  spec's ``violation_location_bbl`` exists as the nycdb-derived ``bbl``
  column, which nycdb itself already indexes (``oath_hearings_bbl_idx`` in
  its post-load SQL) — we create it IF NOT EXISTS for completeness.
  NOTE: upstream dropped the "Respondent First Name" column from
  jz4z-kudi; nycdb still creates ``respondentfirstname`` (always NULL),
  so its index exists but is vestigial.

- ``public.oath_ecb_hearings`` (socrata_direct, a3tu-zh2h): has
  ``respondent_last_name`` only — upstream provides **no**
  ``respondent_first_name`` (full names live in respondent_last_name) and
  **no** ``violation_location_bbl`` (only borough/block_no/lot_no parts),
  so only the last-name index can be created. The socrata_direct loader
  drops and recreates this table on every load; ``db/facts/oath_ecb.sql``
  re-creates the same index after each successful load so it survives
  reloads.

Raw tables are loader-owned: indexes here are additive only and the whole
revision logs-and-skips when a raw table has not been ingested yet (the
DDL is idempotent; re-run the body after ingest per db/README.md, or just
ingest before migrating).
"""

from alembic import op

from db.util import table_exists

# revision identifiers, used by Alembic.
revision = "3b01"
down_revision = "0001"
branch_labels = None
depends_on = None

# (table, column, index name); index what exists, log what doesn't.
OATH_INDEXES = [
    ("oath_hearings", "respondentfirstname", "oath_hearings_respondentfirstname_idx"),
    ("oath_hearings", "respondentlastname", "oath_hearings_respondentlastname_idx"),
    ("oath_hearings", "bbl", "oath_hearings_bbl_idx"),  # nycdb also creates this
    (
        "oath_ecb_hearings",
        "respondent_first_name",
        "oath_ecb_hearings_respondent_first_name_idx",
    ),
    (
        "oath_ecb_hearings",
        "respondent_last_name",
        "oath_ecb_hearings_respondent_last_name_idx",
    ),
    (
        "oath_ecb_hearings",
        "violation_location_bbl",
        "oath_ecb_hearings_violation_location_bbl_idx",
    ),
]

_COLUMN_EXISTS_SQL = """
SELECT EXISTS (
  SELECT 1
  FROM information_schema.columns
  WHERE table_schema = %s AND table_name = %s AND column_name = %s
)
"""


def _execute(conn, sql: str, params=None):
    """Run SQL on either a SQLAlchemy Connection or a psycopg connection."""
    if hasattr(conn, "exec_driver_sql"):  # SQLAlchemy
        return conn.exec_driver_sql(sql, params) if params else conn.exec_driver_sql(sql)
    return conn.execute(sql, params) if params else conn.execute(sql)


def column_exists(conn, schema: str, table: str, column: str) -> bool:
    result = _execute(conn, _COLUMN_EXISTS_SQL, (schema, table, column))
    if hasattr(result, "scalar"):  # SQLAlchemy CursorResult
        return bool(result.scalar())
    return bool(result.fetchone()[0])  # psycopg cursor


def ensure_oath_indexes(conn, log=None) -> list[str]:
    """Create the guarded OATH indexes; returns the index names created.

    ``conn`` may be a SQLAlchemy Connection (alembic) or a psycopg
    connection (tests / re-running after ingest). Idempotent.
    """
    import logging

    log = log or logging.getLogger("alembic.runtime.migration")
    created: list[str] = []
    for table, column, index in OATH_INDEXES:
        if not table_exists(conn, "public", table):
            log.info(
                "raw table public.%s not ingested yet; skipping index %s",
                table,
                index,
            )
            continue
        if not column_exists(conn, "public", table, column):
            log.info(
                "column %s.%s does not exist upstream; skipping index %s",
                table,
                column,
                index,
            )
            continue
        _execute(
            conn,
            f"CREATE INDEX IF NOT EXISTS {index} ON public.{table} ({column})",
        )
        created.append(index)
    return created


def upgrade() -> None:
    ensure_oath_indexes(op.get_bind())


def downgrade() -> None:
    conn = op.get_bind()
    for _table, _column, index in OATH_INDEXES:
        if index == "oath_hearings_bbl_idx":
            continue  # nycdb's own post-load index; leave it alone
        _execute(conn, f"DROP INDEX IF EXISTS public.{index}")
