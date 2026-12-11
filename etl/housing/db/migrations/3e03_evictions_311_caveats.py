"""Seed app.dataset_caveats for marshals_evictions and 311_housing.

Revision ID: 3e03
Revises: 3e02
Create Date: 2026-06-23

Append-only documentation rows surfaced by the API. Records the binding
caveats: evictions are marshal-EXECUTED only (not filings/scheduled); 311 is
reporter-driven and duplicates the same condition under multiple complaint
types; eviction geocode failures leave a NULL bbl on the fact.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "3e03"
down_revision = "3e02"
branch_labels = None
depends_on = None

CAVEATS: list[tuple[str, str]] = [
    (
        "marshals_evictions",
        "Marshal-EXECUTED warrants of eviction only — not filings, not "
        "scheduled or stayed evictions, and not lawful self-help or DHCR "
        "actions; absence here is not proof a tenant was not displaced. "
        "Tenant/respondent names are redacted at source and are never "
        "recovered. The eviction address is keyed to a court docket, not to "
        "a named person; its BBL is derived at ingest by geocoding the "
        "address through the local Geosupport service — a geocode failure "
        "leaves bbl NULL (the row is still loaded and counted).",
    ),
    (
        "311_housing",
        "Filtered to housing complaint types (Heat/Hot Water, Plumbing, "
        "Unsanitary Condition, General Construction, Paint/Plaster, "
        "Electrical, Door/Window, Flooring/Stairs, Safety, Water Leak, Mold, "
        "Rodent) server-side; the unfiltered dataset is never ingested. "
        "311 is reporter-driven: volume reflects tenant reporting propensity, "
        "not just conditions, and the SAME underlying problem is routinely "
        "duplicated under multiple complaint types and multiple calls — "
        "counts are of service requests, not distinct defects. Resolution "
        "text is free-form. bbl is the upstream-supplied value.",
    ),
]


def upgrade() -> None:
    for slug, caveat in CAVEATS:
        op.execute(
            "INSERT INTO app.dataset_caveats (dataset_slug, caveat) "
            f"VALUES ({_lit(slug)}, {_lit(caveat)}) "
            "ON CONFLICT (dataset_slug, caveat) DO NOTHING"
        )


def downgrade() -> None:
    for slug, caveat in CAVEATS:
        op.execute(
            "DELETE FROM app.dataset_caveats "
            f"WHERE dataset_slug = {_lit(slug)} AND caveat = {_lit(caveat)}"
        )


def _lit(s: str) -> str:
    """Quote a Python string as a SQL literal."""
    return "'" + s.replace("'", "''") + "'"
