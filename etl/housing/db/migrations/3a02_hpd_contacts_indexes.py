"""Indexes on the raw hpd_contacts table for name/address lookups.

Revision ID: 3a02
Revises: 3a01
Create Date: 2026-06-09

The spec (task 2.a) names the indexed columns in Socrata API style
(``last_name``, ``business_house_street_name``); the columns nycdb actually
loads are ``lastname`` / ``firstname`` / ``businessstreetname``, so the
indexes are built on those. Additive only — raw tables are never altered.

Guarded on ``public.hpd_contacts``; DDL is idempotent (IF NOT EXISTS) so
the body can be re-run after a later ingest (see db/README.md).
"""

from alembic import op

from db.util import skip_unless_table

# revision identifiers, used by Alembic.
revision = "3a02"
down_revision = "3a01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not skip_unless_table(op, "public", "hpd_contacts"):
        return
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS hpd_contacts_type_lastname_firstname_idx
            ON public.hpd_contacts (type, lastname, firstname)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS hpd_contacts_businessstreetname_idx
            ON public.hpd_contacts (businessstreetname)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS hpd_contacts_type_lastname_firstname_idx")
    op.execute("DROP INDEX IF EXISTS hpd_contacts_businessstreetname_idx")
