"""Indexes on the loader-owned marshals_evictions table.

Revision ID: 3e02
Revises: 3e01
Create Date: 2026-06-23

``public.marshals_evictions`` is created by the custom loader
(``ingest/marshals_evictions.py``), which owns its DDL including the added
``bbl char(10)`` and ``geocode_confidence text`` columns (the geocode result
attached at ingest). This revision only adds the two required indexes,
guarded on the raw table existing and idempotent (IF NOT EXISTS), so it can
be re-applied after a later ingest first materializes the table.

Indexes: ``executed_date`` (eviction date range scans, 4.a per-portfolio
counts) and ``bbl`` (join to portfolios / per-BBL rollups).
"""

from alembic import op

from db.util import skip_unless_table

# revision identifiers, used by Alembic.
revision = "3e02"
down_revision = "3e01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not skip_unless_table(op, "public", "marshals_evictions"):
        return
    op.execute(
        "CREATE INDEX IF NOT EXISTS marshals_evictions_executed_date_idx "
        "ON public.marshals_evictions (executed_date)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS marshals_evictions_bbl_idx "
        "ON public.marshals_evictions (bbl)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS public.marshals_evictions_executed_date_idx")
    op.execute("DROP INDEX IF EXISTS public.marshals_evictions_bbl_idx")
