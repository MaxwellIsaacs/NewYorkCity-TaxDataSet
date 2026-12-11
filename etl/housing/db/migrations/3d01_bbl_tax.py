"""app.bbl_tax — per-BBL tax class, assessed/market value + exemption $/yr.

Revision ID: 3d01
Revises: 0001
Create Date: 2026-06-24

``app.bbl_tax`` is the per-BBL tax + exemption layer consumed by 4.a
(portfolio aggregates) and 5.b (``bbl_summary``). It is a **TABLE** (not a
view): it materializes a three-way per-BBL join over loader-owned raw tables
(RPAD valuations, PLUTO, DOF exemption detail), so downstream point-lookups
on ``bbl`` stay O(index) rather than re-running the join. The body is
idempotent (``DROP TABLE IF EXISTS`` + rebuild) and **guarded** on the RPAD
raw table via ``db.util.table_exists`` so ``just migrate`` log-and-skips on a
fresh, pre-ingest database. After ingest, rematerialize with::

    alembic downgrade 0001 && alembic upgrade heads

Column contract (4.a / 5.b read these names EXACTLY — do not rename):
  bbl            char(10)  normalized BBL (PK)
  tax_class      text      DOF tax class 1-4 (leading digit; subclass dropped)
  assessed_value bigint    current actual total assessed value (land+total)
  market_value   bigint    current market total value
  has_j51        boolean   J-51 exemption present
  has_421a       boolean   421-a exemption present
  has_421g       boolean   421-g exemption present
  has_icap       boolean   ICAP / ICIP exemption present
  j51_per_year   numeric   J-51 exempt value × class tax rate (NULL if N/C)
  421a_per_year  numeric   421-a exempt value × class tax rate (NULL if N/C)
  421g_per_year  numeric   421-g exempt value × class tax rate (NULL if N/C)
  icap_per_year  numeric   ICAP/ICIP exempt value × class tax rate (NULL if N/C)
  unitsres       integer   PLUTO residential unit count
  yearbuilt      smallint  PLUTO year built
  bldgclass      text      PLUTO building class
  lotarea        bigint    PLUTO lot area (sq ft)

Tax-rate table (encoded below): NYC **fiscal year 2024/25** final rates from
NYC Open Data "Property Tax Rates by Tax Class" (7zb8-7bpk), year ``24/25``:
  class 1 = 20.085%, class 2 = 12.500%, class 3 = 11.181%, class 4 = 10.762%.
``*_per_year`` = exempt value (from DOF Property Exemption Detail) × the rate
for the BBL's tax class. NULL ("not computable") when the tax class is
unknown / not 1-4, or no exempt value is recorded for that program — i.e. the
product cannot be formed. These are **derived** figures (rate × exempt
value), NOT DOF-published abatement amounts (see app.dataset_caveats).

Exemption code → program map (authoritative source: NYC DOF "Exemption
Classification Codes", Socrata myn9-hwsy):
  * J-51   : exmp_code LIKE '1920%'   (J51, J51 14YR/34YR variants)
  * 421-a  : exmp_code in the 421A code block 5110..5123 (legal_ref RPTL 421A;
             the 467M/485X successor codes 5124+ are deliberately excluded —
             those are not the 421-a program)
  * 421-g  : exmp_code LIKE '1925%'   (1925L landmark / 1925N non-landmark)
  * ICAP   : exmp_code LIKE '1984%' / '1985%' / '1986%' / '1988%'
             (Industrial & Commercial Incentive/Abatement Program, legal_ref
             NYC Admin Code §11-489 — ICIP and its ICAP successor)

Sources & shapes:
  * RPAD  : public.dof_property_valuation_and_assessments (nycdb load of
            Socrata 8y4t-faws). curacttot/curactland = current actual
            assessed totals; curmkttot = current market total;
            curtaxclass = current tax class.
  * PLUTO : public.pluto (ingest/pluto.py) — bbl, unitsres, yearbuilt,
            bldgclass, lotarea.
  * EXMPT : public.dof_exemptions (ingest/dof_rpad.py companion load of
            Socrata muvi-b6kx) — parid (BBL), exmp_code, curexmptot
            (current exempt total for that exemption line). OPTIONAL: when
            absent, all program flags read FALSE and *_per_year are NULL.
"""

from alembic import op

from db.util import skip_unless_table, table_exists

# revision identifiers, used by Alembic.
revision = "3d01"
down_revision = "0001"
branch_labels = None
depends_on = None

RPAD = "dof_property_valuation_and_assessments"

# FY2024/25 NYC final tax rates as decimal fractions of assessed value.
RATE_1 = "0.20085"
RATE_2 = "0.12500"
RATE_3 = "0.11181"
RATE_4 = "0.10762"


def _build_sql(has_exemptions: bool) -> str:
    # Per-BBL aggregation of the exemption detail into the four program buckets.
    if has_exemptions:
        exempt_cte = """
        exempt AS (
            SELECT
                app.normalize_bbl(parid) AS bbl,
                sum(curexmptot::numeric) FILTER (WHERE exmp_code LIKE '1920%')
                    AS j51_exempt,
                sum(curexmptot::numeric) FILTER (
                    WHERE substring(exmp_code from 1 for 4) IN
                        ('5110','5113','5114','5116','5117','5118','5119',
                         '5120','5121','5122','5123')
                ) AS a421_exempt,
                sum(curexmptot::numeric) FILTER (WHERE exmp_code LIKE '1925%')
                    AS g421_exempt,
                sum(curexmptot::numeric) FILTER (
                    WHERE exmp_code LIKE '1984%' OR exmp_code LIKE '1985%'
                       OR exmp_code LIKE '1986%' OR exmp_code LIKE '1988%'
                ) AS icap_exempt
            FROM public.dof_exemptions
            WHERE app.normalize_bbl(parid) IS NOT NULL
            GROUP BY 1
        )
        """
    else:
        # No exemption detail loaded: a single all-NULL stand-in so the join
        # shape is identical and every program reads FALSE / NULL.
        exempt_cte = """
        exempt AS (
            SELECT NULL::char(10) AS bbl,
                   NULL::numeric AS j51_exempt,
                   NULL::numeric AS a421_exempt,
                   NULL::numeric AS g421_exempt,
                   NULL::numeric AS icap_exempt
            WHERE false
        )
        """

    return f"""
    DROP TABLE IF EXISTS app.bbl_tax;
    CREATE TABLE app.bbl_tax AS
    WITH rpad AS (
        -- One current-roll row per BBL (latest year wins; deterministic).
        SELECT DISTINCT ON (app.normalize_bbl(r.bbl))
            app.normalize_bbl(r.bbl)                       AS bbl,
            left(NULLIF(r.curtaxclass, ''), 1)             AS tax_class,
            r.curacttot::bigint                            AS assessed_value,
            r.curmkttot::bigint                            AS market_value
        FROM public.{RPAD} r
        WHERE app.normalize_bbl(r.bbl) IS NOT NULL
        ORDER BY app.normalize_bbl(r.bbl), r.year DESC NULLS LAST
    ),
    {exempt_cte}
    SELECT
        rpad.bbl,
        rpad.tax_class,
        rpad.assessed_value,
        rpad.market_value,
        -- program flags
        (e.j51_exempt  IS NOT NULL AND e.j51_exempt  > 0) AS has_j51,
        (e.a421_exempt IS NOT NULL AND e.a421_exempt > 0) AS has_421a,
        (e.g421_exempt IS NOT NULL AND e.g421_exempt > 0) AS has_421g,
        (e.icap_exempt IS NOT NULL AND e.icap_exempt > 0) AS has_icap,
        -- derived $/yr = exempt value × class rate; NULL when not computable
        round(e.j51_exempt  * app.tax_rate_for_class(rpad.tax_class), 2)
            AS j51_per_year,
        round(e.a421_exempt * app.tax_rate_for_class(rpad.tax_class), 2)
            AS "421a_per_year",
        round(e.g421_exempt * app.tax_rate_for_class(rpad.tax_class), 2)
            AS "421g_per_year",
        round(e.icap_exempt * app.tax_rate_for_class(rpad.tax_class), 2)
            AS icap_per_year,
        -- PLUTO join
        p.unitsres,
        p.yearbuilt,
        p.bldgclass,
        p.lotarea
    FROM rpad
    LEFT JOIN exempt e ON e.bbl = rpad.bbl
    LEFT JOIN public.pluto p ON p.bbl = rpad.bbl;

    ALTER TABLE app.bbl_tax ADD PRIMARY KEY (bbl);
    """


# The class -> FY2024/25 rate helper. IMMUTABLE so it can be used freely; a
# NULL/unknown class yields NULL, which makes the *_per_year product NULL
# ("not computable").
TAX_RATE_FN = f"""
CREATE OR REPLACE FUNCTION app.tax_rate_for_class(tax_class text)
RETURNS numeric
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
    SELECT CASE left(tax_class, 1)
        WHEN '1' THEN {RATE_1}::numeric
        WHEN '2' THEN {RATE_2}::numeric
        WHEN '3' THEN {RATE_3}::numeric
        WHEN '4' THEN {RATE_4}::numeric
        ELSE NULL::numeric
    END
$$;
"""


def upgrade() -> None:
    # The rate helper is always safe to (re)create.
    op.execute(TAX_RATE_FN)
    # Guard on the RPAD raw table — it anchors every bbl_tax row.
    if not skip_unless_table(op, "public", RPAD):
        return
    has_exemptions = table_exists(op, "public", "dof_exemptions")
    op.execute(_build_sql(has_exemptions))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.bbl_tax")
    op.execute("DROP FUNCTION IF EXISTS app.tax_rate_for_class(text)")
