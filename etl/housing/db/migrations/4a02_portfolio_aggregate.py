"""app.portfolio_aggregate table + app.portfolio(portfolio_id) view.

Revision ID: 4a02
Revises: 4a01
Create Date: 2026-06-24

Per-portfolio rollups consumed by 5.a / 5.b / 6.a. The table is **app-owned**
(not a raw nycdb table), so it is created unconditionally by ``just migrate``
on a fresh DB — empty until ``just rebuild-graph`` populates it. The rebuild
(``etl.portfolio.rebuild``) computes every column from ``app.fact`` /
``app.bbl_tax`` / ``app.oath_by_bbl`` / ``public.marshals_evictions`` keyed by
the BBLs belonging to each portfolio, and bulk-replaces the table contents.

Column contract (downstream reads these names EXACTLY — do not rename):
  portfolio_id          bigint  PK (matches hpd_contacts.portfolio_id)
  bbl_count             bigint  distinct BBLs in the portfolio
  unit_count            bigint  sum of PLUTO unitsres over the portfolio BBLs
  open_violations_a     bigint  open Class A HPD violations
  open_violations_b     bigint  open Class B HPD violations
  open_violations_c     bigint  open Class C HPD violations
  open_complaints       bigint  open HPD complaints
  oath_penalties        numeric summed OATH imposed penalties (app.oath_by_bbl)
  evictions_executed    bigint  marshal-executed evictions
  exemption_per_year    numeric summed 421-a + J-51 exemption $/yr
  contact_count         bigint  hpd_contacts rows in the portfolio
  rebuilt_at            timestamptz  when the rebuild last wrote this row

``app.portfolio(p_portfolio_id bigint)`` is a SQL set-returning function
("view by id"): ``SELECT * FROM app.portfolio(<id>)`` returns the single
aggregate row (or no rows for an unknown id).
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "4a02"
down_revision = "4a01"
branch_labels = None
depends_on = None


_COLUMNS = """
    portfolio_id       bigint PRIMARY KEY,
    bbl_count          bigint  NOT NULL DEFAULT 0,
    unit_count         bigint  NOT NULL DEFAULT 0,
    open_violations_a  bigint  NOT NULL DEFAULT 0,
    open_violations_b  bigint  NOT NULL DEFAULT 0,
    open_violations_c  bigint  NOT NULL DEFAULT 0,
    open_complaints    bigint  NOT NULL DEFAULT 0,
    oath_penalties     numeric NOT NULL DEFAULT 0,
    evictions_executed bigint  NOT NULL DEFAULT 0,
    exemption_per_year numeric NOT NULL DEFAULT 0,
    contact_count      bigint  NOT NULL DEFAULT 0,
    rebuilt_at         timestamptz NOT NULL DEFAULT now()
"""


def upgrade() -> None:
    op.execute(f"CREATE TABLE IF NOT EXISTS app.portfolio_aggregate ({_COLUMNS})")

    # SQL "view by id". A set-returning function keeps the call ergonomic
    # (SELECT * FROM app.portfolio(id)) and STABLE for planner reuse.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.portfolio(p_portfolio_id bigint)
        RETURNS SETOF app.portfolio_aggregate
        LANGUAGE sql STABLE
        AS $$
            SELECT * FROM app.portfolio_aggregate
            WHERE portfolio_id = p_portfolio_id
        $$
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.portfolio(bigint)")
    op.execute("DROP TABLE IF EXISTS app.portfolio_aggregate")
