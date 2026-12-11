"""app.portfolio_merge_candidate table (ACRIS signatory enrichment).

Revision ID: 5a01
Revises: 0001
Create Date: 2026-06-24

Task 5.a (spec 3.b). Records *suggested* portfolio merges discovered from
ACRIS instrument-of-record signatories: a single resolved ``app.person`` who
signs deeds (Party_2 grantee) / mortgages (Party_1 borrower) across BBLs that
HPD's portfolio graph (task 4.a) currently assigns to >= 2 DISTINCT
``portfolio_id``s.

These are API SUGGESTIONS ONLY. Task 5.a NEVER writes
``hpd_contacts.portfolio_id`` (the spec's hardest line: no auto-merge).
Task 6.a's ``/api/person`` reads this table by this exact name/shape.

The table is **app-owned** (not a raw nycdb table), so it is created
unconditionally by ``just migrate`` on a fresh DB — empty until
``etl.acris_enrichment.run`` populates it.

Column contract (downstream reads these EXACTLY — do not rename):
  id            bigint  PK
  person_id     bigint  FK app.person(person_id) — the shared signatory
  portfolio_ids bigint[]  >= 2 DISTINCT HPD portfolio_ids the person ties
  evidence      jsonb   per-BBL supporting facts: doc id, doc type, party
                        role, fact_id, bbl, portfolio_id (provenance chain)
  created_at    timestamptz
  UNIQUE (person_id, portfolio_ids)  — idempotent reruns upsert this key
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "5a01"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.portfolio_merge_candidate (
            id            bigserial PRIMARY KEY,
            person_id     bigint NOT NULL REFERENCES app.person(person_id),
            portfolio_ids bigint[] NOT NULL,
            evidence      jsonb NOT NULL,
            created_at    timestamptz NOT NULL DEFAULT now(),
            UNIQUE (person_id, portfolio_ids)
        )
        """
    )
    # Support /api/person lookups by person_id (6.a reads this directly).
    op.execute(
        "CREATE INDEX IF NOT EXISTS portfolio_merge_candidate_person_id_idx "
        "ON app.portfolio_merge_candidate (person_id)"
    )
    # GIN over the portfolio_ids array supports "candidates touching portfolio
    # X" lookups (array-contains).
    op.execute(
        "CREATE INDEX IF NOT EXISTS portfolio_merge_candidate_portfolio_ids_idx "
        "ON app.portfolio_merge_candidate USING gin (portfolio_ids)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.portfolio_merge_candidate")
