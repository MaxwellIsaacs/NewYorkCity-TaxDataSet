"""hpd_contacts.portfolio_id — the sanctioned raw-table exception for 4.a.

Revision ID: 4a01
Revises: 0001
Create Date: 2026-06-24

The portfolio graph (``etl.portfolio.rebuild``) writes a ``portfolio_id`` back
onto every ``public.hpd_contacts`` row so downstream tasks (5.a/5.b/6.a) can
join a contact directly to its connected-component portfolio. This is the
**single sanctioned exception** to the raw-tables-untouched rule (see the 4.a
prompt). The column is additive (``ADD COLUMN IF NOT EXISTS``), nullable, and
guarded on the raw table via ``db.util.table_exists`` so ``just migrate``
log-and-skips on a fresh, pre-ingest database. After ``hpd_contacts`` is
ingested, materialize with::

    alembic downgrade 0001 && alembic upgrade heads

then populate via ``just rebuild-graph``. A btree index on ``portfolio_id``
supports the per-portfolio aggregate scans and downstream lookups.
"""

from __future__ import annotations

from alembic import op

from db.util import skip_unless_table

# revision identifiers, used by Alembic.
revision = "4a01"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not skip_unless_table(op, "public", "hpd_contacts"):
        return
    op.execute(
        "ALTER TABLE public.hpd_contacts "
        "ADD COLUMN IF NOT EXISTS portfolio_id bigint"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS hpd_contacts_portfolio_id_idx "
        "ON public.hpd_contacts (portfolio_id)"
    )


def downgrade() -> None:
    # Raw table is loader-owned; only drop what this revision added, and only
    # if the table is present.
    if not skip_unless_table(op, "public", "hpd_contacts"):
        return
    op.execute("DROP INDEX IF EXISTS public.hpd_contacts_portfolio_id_idx")
    op.execute("ALTER TABLE public.hpd_contacts DROP COLUMN IF EXISTS portfolio_id")
