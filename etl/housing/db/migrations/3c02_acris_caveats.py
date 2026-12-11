"""Seed app.dataset_caveats for the ACRIS slugs.

Revision ID: 3c02
Revises: 3c01
Create Date: 2026-06-22

Task 3.c. Surfaces the three ACRIS-wide caveats the API must show alongside
every ACRIS-derived datum:

  * Staten Island / Richmond County instruments are NOT in ACRIS (the
    excluded_richmond_county sentinel from app.latest_deed / latest_mortgage
    exists precisely because of this gap);
  * party names are AS RECORDED on the instrument — unverified, unnormalized
    free text, and not an assertion of legal identity;
  * ACRIS lags real-world recording by days (the recorded date trails the
    document date, and the feed itself trails recording).

Idempotent: ON CONFLICT DO NOTHING against the (dataset_slug, caveat) PK.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "3c02"
down_revision = "3c01"
branch_labels = None
depends_on = None

SLUGS = ("acris_master", "acris_legals", "acris_parties", "acris_mortgages")

CAVEATS = (
    "Richmond County (Staten Island) instruments are not recorded in ACRIS; "
    "for borough-5 BBLs the latest_deed/latest_mortgage helpers return an "
    "excluded_richmond_county sentinel rather than an empty result.",
    "Party names are as recorded on the instrument: unverified, unnormalized "
    "free text and not an assertion of legal identity.",
    "ACRIS lags real-world recording by days; the recorded date trails the "
    "document (execution) date and the published feed trails recording.",
)


def upgrade() -> None:
    bind = op.get_bind()
    for slug in SLUGS:
        for caveat in CAVEATS:
            bind.exec_driver_sql(
                "INSERT INTO app.dataset_caveats (dataset_slug, caveat) "
                "VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (slug, caveat),
            )


def downgrade() -> None:
    bind = op.get_bind()
    for slug in SLUGS:
        bind.exec_driver_sql(
            "DELETE FROM app.dataset_caveats WHERE dataset_slug = %s", (slug,)
        )
