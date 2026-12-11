"""app.oath_by_bbl(bbl): per-issuing-agency OATH counts + penalties.

Revision ID: 3b02
Revises: 3b01
Create Date: 2026-06-09

``app.oath_by_bbl(bbl char(10))`` aggregates OATH records at the violation
location BBL **by issuing agency**, returning rows of
``(issuing_agency, record_count, total_penalties)``.

Source table: ``public.oath_hearings`` only (nycdb's load of the full OATH
Hearings Division case-status dataset jz4z-kudi). ``oath_ecb_hearings``
(a3tu-zh2h) is a filtered view of the same OATH case-status family, so
including it would double-count; it is ingested for cross-agency analysis
but deliberately excluded here (see app.dataset_caveats).

Penalty column: ``penaltyimposed`` ("Penalty Imposed") is treated as
authoritative — the penalty actually imposed by the hearing officer.
``totalviolationamount`` (charged), ``balancedue`` (outstanding) and
``additionalpenaltiesorlatefees`` are deliberately not summed.
NULL penalties count toward record_count but add 0 to total_penalties.

The function is plpgsql, so its body is late-bound: it can be created
before ``oath_hearings`` has been ingested (calling it then raises
undefined_table, which is the honest answer). The input is passed through
``app.normalize_bbl`` so callers may hand it any already-valid 10-char BBL.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "3b02"
down_revision = "3b01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.oath_by_bbl(p_bbl char(10))
        RETURNS TABLE (
          issuing_agency text,
          record_count bigint,
          total_penalties numeric
        )
        LANGUAGE plpgsql
        STABLE
        AS $func$
        BEGIN
          RETURN QUERY
            SELECT
              COALESCE(o.issuingagency, 'UNKNOWN')           AS issuing_agency,
              count(*)::bigint                               AS record_count,
              COALESCE(sum(o.penaltyimposed), 0)::numeric    AS total_penalties
            FROM public.oath_hearings o
            WHERE o.bbl = app.normalize_bbl(p_bbl)
            GROUP BY 1
            ORDER BY 2 DESC, 1;
        END
        $func$
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.oath_by_bbl(char(10))")
