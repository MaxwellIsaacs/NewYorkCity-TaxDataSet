"""Geocode request log.

Revision ID: 2c01
Revises: 0001
Create Date: 2026-06-09

Every geocoder request outcome lands here (written by geocoder.app via
geocoder.geocode_log); task 8.c computes a 7-day failure rate from it.
The service also issues an identical CREATE TABLE IF NOT EXISTS as a
bootstrap, so this revision is idempotent against a bootstrapped table.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "2c01"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS app")
    op.execute("""
        CREATE TABLE IF NOT EXISTS app.geocode_log (
          id bigserial PRIMARY KEY,
          requested_at timestamptz NOT NULL DEFAULT now(),
          input_address text NOT NULL,
          success boolean NOT NULL,
          bbl char(10),
          error text
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.geocode_log")
