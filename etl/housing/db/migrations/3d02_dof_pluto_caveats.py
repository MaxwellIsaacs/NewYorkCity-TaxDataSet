"""Seed app.dataset_caveats for the DOF RPAD + PLUTO datasets.

Revision ID: 3d02
Revises: 3d01
Create Date: 2026-06-24

Idempotent (ON CONFLICT DO NOTHING against the (dataset_slug, caveat) PK).
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "3d02"
down_revision = "3d01"
branch_labels = None
depends_on = None

CAVEATS: list[tuple[str, str]] = [
    (
        "dof_rpad",
        "assessed_value and market_value in app.bbl_tax are DOF valuations "
        "from the assessment roll (RPAD 8y4t-faws), NOT sale prices. Market "
        "value is DOF's estimate; assessed value is a statutory fraction of "
        "it. The superseded RPAD id is frozen and never used (8y4t-faws is "
        "the live tax-classes-1-4 dataset).",
    ),
    (
        "dof_rpad",
        "Exemption $/yr (j51_per_year / 421a_per_year / 421g_per_year / "
        "icap_per_year) is DERIVED by this project: exempt value (DOF "
        "Property Exemption Detail, muvi-b6kx) × the FY2024/25 tax rate for "
        "the lot's class. It is NOT a DOF-published abatement figure and is "
        "NULL when not computable (unknown tax class or no exempt value).",
    ),
    (
        "dof_rpad",
        "Exemption program flags (has_j51/has_421a/has_421g/has_icap) come "
        "from the DOF Property Exemption Detail (muvi-b6kx), loaded as a "
        "companion step (python -m ingest.dof_rpad) — the RPAD valuation "
        "dataset itself carries only a total exempt value, not program "
        "codes. Codes map to programs per DOF Exemption Classification Codes "
        "(myn9-hwsy). Without the companion load, flags are FALSE / $-NULL.",
    ),
    (
        "pluto",
        "PLUTO is a quarterly, versioned DCP release (v1..v4 per year) and "
        "LAGS the live tax roll — the loaded release version is recorded in "
        "app.dataset_freshness (socrata_id column holds the release token, "
        "e.g. 26v1). Lot-level only; condo unit BBLs roll up to the billing "
        "BBL, so per-unit lookups may miss.",
    ),
    (
        "pluto",
        "unitsres/yearbuilt/bldgclass/lotarea in app.bbl_tax come from PLUTO "
        "and are DCP's best reconciliation of city sources, not a live feed; "
        "unitsres can disagree with HPD registration unit counts.",
    ),
]


def upgrade() -> None:
    conn = op.get_bind()
    for slug, caveat in CAVEATS:
        conn.exec_driver_sql(
            "INSERT INTO app.dataset_caveats (dataset_slug, caveat) "
            "VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (slug, caveat),
        )


def downgrade() -> None:
    conn = op.get_bind()
    for slug, caveat in CAVEATS:
        conn.exec_driver_sql(
            "DELETE FROM app.dataset_caveats WHERE dataset_slug = %s AND caveat = %s",
            (slug, caveat),
        )
