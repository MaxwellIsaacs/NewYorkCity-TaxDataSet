"""ACRIS documentid indexes — make app.latest_deed / latest_mortgage usable.

Revision ID: 5a02
Revises: 5a01
Create Date: 2026-07-15

``app.latest_deed(bbl)`` / ``app.latest_mortgage(bbl)`` do per-BBL lateral
lookups into ``real_property_master`` (17M rows) and
``real_property_parties`` (46M rows) by ``documentid``. Without these indexes
each call is a pair of full sequential scans, and 5.a's SIGNATORIES_SQL
(~190K BBLs) runs for weeks; with them it is index probes. Raw-table
decoration behind the guard, same as 3a02.
"""

from __future__ import annotations

from alembic import op

from db.util import skip_unless_table

# revision identifiers, used by Alembic.
revision = "5a02"
down_revision = "5a01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if skip_unless_table(op, "public", "real_property_master"):
        op.execute(
            "CREATE INDEX IF NOT EXISTS real_property_master_documentid_idx "
            "ON public.real_property_master (documentid)"
        )
    if skip_unless_table(op, "public", "real_property_parties"):
        op.execute(
            "CREATE INDEX IF NOT EXISTS "
            "real_property_parties_documentid_partytype_idx "
            "ON public.real_property_parties (documentid, partytype)"
        )


def downgrade() -> None:
    op.execute(
        "DROP INDEX IF EXISTS public.real_property_parties_documentid_partytype_idx"
    )
    op.execute("DROP INDEX IF EXISTS public.real_property_master_documentid_idx")
