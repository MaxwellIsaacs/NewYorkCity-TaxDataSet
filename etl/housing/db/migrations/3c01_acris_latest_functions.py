"""ACRIS per-BBL lookups: app.latest_deed / app.latest_mortgage.

Revision ID: 3c01
Revises: 0001
Create Date: 2026-06-09

Task 3.c (spec 2.c). Both functions take an ``app.normalize_bbl``-normalized
10-char BBL and return the most recent qualifying ACRIS document for that
BBL plus its relevant party rows (one output row per party; party fields
NULL when the document has no recorded parties).

Doc-type lists (against live ACRIS master vocabulary, 2026-06-09; the
upstream document-control-codes table currently publishes blank DOC. TYPE
values, so the lists are pinned explicitly here):

* deed class — every DEED-family conveyance code observed in the live
  master: DEED, DEEDO, "DEED, LE", "DEED, RC", "DEED, TS", "DEED COR",
  DEEDP, CONDEED. Contracts of sale, leases, assignments etc. are
  deliberately excluded.
* mortgage class — MTGE, which is exactly the membership of the upstream
  "ACRIS Mortgages" filtered view (qjp4-ri2f).

"Most recent" = ORDER BY recordedfiled DESC NULLS LAST, docdate DESC NULLS
LAST, documentid DESC. The recorded date is the primary key of recency
because docdate is instrument-entered and frequently wrong/stale (e.g.
deeds executed years before recording).

Staten Island sentinel: Richmond County (borough 5) instruments are not
recorded in ACRIS, so for any borough-5 BBL both functions return exactly
one row with ``excluded_richmond_county = true`` and NULL document/party
fields instead of an empty set (an empty set would read as "no deed on
record"). All non-SI rows carry ``excluded_richmond_county = false``.

The functions are plpgsql so they can be created before the loader-owned
raw tables exist; calling them for a non-borough-5 BBL requires the nycdb
``acris`` family (real_property_master / _legals / _parties, with the
``bbl`` column nycdb's acris.sql derives — identical by construction to
``app.normalize_bbl`` output for in-range boroughs).

Also adds a guarded additive index on the raw ``acris_mortgages`` table
(document_id) for the fact projection join.
"""

from alembic import op

from db.util import table_exists

# revision identifiers, used by Alembic.
revision = "3c01"
down_revision = "0001"
branch_labels = None
depends_on = None

DEED_DOC_TYPES = (
    "'DEED', 'DEEDO', 'DEED, LE', 'DEED, RC', 'DEED, TS', 'DEED COR', "
    "'DEEDP', 'CONDEED'"
)
MORTGAGE_DOC_TYPES = "'MTGE'"

_FUNCTION_TEMPLATE = r"""
    CREATE OR REPLACE FUNCTION app.{name}(p_bbl char(10))
    RETURNS TABLE (
        bbl char(10),
        excluded_richmond_county boolean,
        document_id text,
        doc_type text,
        document_date date,
        recorded_filed date,
        doc_amount bigint,
        crfn text,
        party_seq integer,
        party_type smallint,
        party_name text
    )
    LANGUAGE plpgsql STABLE STRICT
    AS $func$
    BEGIN
        -- Richmond County (Staten Island) is not in ACRIS: sentinel row,
        -- never an empty set, for any borough-5 BBL.
        IF left(p_bbl, 1) = '5' THEN
            RETURN QUERY SELECT
                p_bbl, true,
                NULL::text, NULL::text, NULL::date, NULL::date,
                NULL::bigint, NULL::text,
                NULL::integer, NULL::smallint, NULL::text;
            RETURN;
        END IF;

        RETURN QUERY
        WITH doc AS (
            SELECT m.documentid, m.doctype, m.docdate, m.recordedfiled,
                   m.docamount, m.crfn
            FROM public.real_property_legals l
            JOIN public.real_property_master m ON m.documentid = l.documentid
            WHERE l.bbl = p_bbl
              AND m.doctype IN ({doc_types})
            ORDER BY m.recordedfiled DESC NULLS LAST,
                     m.docdate DESC NULLS LAST,
                     m.documentid DESC
            LIMIT 1
        )
        SELECT
            p_bbl, false,
            d.documentid, d.doctype, d.docdate, d.recordedfiled,
            d.docamount, d.crfn,
            p.seq, p.partytype, p.name
        FROM doc d
        LEFT JOIN LATERAL (
            SELECT (row_number() OVER (
                        ORDER BY pp.name NULLS LAST,
                                 pp.address1 NULLS LAST,
                                 pp.zip NULLS LAST
                    ))::integer AS seq,
                   pp.partytype, pp.name
            FROM public.real_property_parties pp
            WHERE pp.documentid = d.documentid
              AND pp.partytype = {party_type}
        ) p ON true;
    END;
    $func$
"""


def upgrade() -> None:
    # latest_deed: deed-class documents; party rows are Party_2
    # (grantee/buyer side per the ACRIS document control codes).
    op.execute(
        _FUNCTION_TEMPLATE.format(
            name="latest_deed", doc_types=DEED_DOC_TYPES, party_type=2
        )
    )
    # latest_mortgage: mortgage documents; party rows are Party_1
    # (mortgagor/borrower side).
    op.execute(
        _FUNCTION_TEMPLATE.format(
            name="latest_mortgage", doc_types=MORTGAGE_DOC_TYPES, party_type=1
        )
    )

    # Additive index on the raw socrata_direct table (loader-owned; guarded
    # and idempotent per db/README.md "Raw-table guard").
    if table_exists(op, "public", "acris_mortgages"):
        op.execute(
            "CREATE INDEX IF NOT EXISTS acris_mortgages_document_id_idx "
            "ON public.acris_mortgages (document_id)"
        )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.latest_deed(char)")
    op.execute("DROP FUNCTION IF EXISTS app.latest_mortgage(char)")
    if table_exists(op, "public", "acris_mortgages"):
        op.execute("DROP INDEX IF EXISTS acris_mortgages_document_id_idx")
