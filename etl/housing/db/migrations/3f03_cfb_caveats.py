"""Seed app.dataset_caveats for the cfb_donations slug.

Revision ID: 3f03
Revises: 3f02
Create Date: 2026-06-23

Caveats are append-only documentation rows surfaced verbatim by the API
(task 6.a). One of them carries the stable ``disclaimer:`` prefix so the web
layer can render the donation-matching disclaimer consistently — the API
selects the caveat whose text starts with ``disclaimer:`` and surfaces it as
the dataset disclaimer. The prefix is part of the contract; do not drop it.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "3f03"
down_revision = "3f02"
branch_labels = None
depends_on = None

DISCLAIMER = (
    "disclaimer: Donation matches are EXACT normalized-name matches against "
    "public NYC Campaign Finance Board filings. A match means a contributor "
    "on file shares an identical normalized name with this person; it may "
    "conflate distinct individuals who share or vary a name, and it will miss "
    "contributions filed under a different spelling or form of the name. "
    "Presence or absence of a match is not proof of who actually donated."
)

CAVEATS: list[str] = [
    DISCLAIMER,
    "Bulk contribution CSVs from nyccfb.info, one file per election cycle; "
    "this dataset loads the most recent four cycles. Older cycles exist "
    "upstream but are not ingested.",
    "Donor (and intermediary) ADDRESSES are withheld by CFB and are NOT "
    "stored, derived, inferred, or geocoded here. Only contribution facts, "
    "the contributor name, recipient/committee, amount and date are kept.",
    "Contributions are not parcel-bound: rows carry no BBL, so donations are "
    "matched to people by name only and never to a specific building.",
    "Amounts reflect what was filed and may include in-kind contributions, "
    "transfers, forgiven loans and receipt adjustments per the CFB schedule "
    "codes; they are not all simple cash donations.",
]


def upgrade() -> None:
    for caveat in CAVEATS:
        op.execute(
            "INSERT INTO app.dataset_caveats (dataset_slug, caveat) "
            f"VALUES ('cfb_donations', {_lit(caveat)}) "
            "ON CONFLICT (dataset_slug, caveat) DO NOTHING"
        )


def downgrade() -> None:
    for caveat in CAVEATS:
        op.execute(
            "DELETE FROM app.dataset_caveats "
            f"WHERE dataset_slug = 'cfb_donations' AND caveat = {_lit(caveat)}"
        )


def _lit(s: str) -> str:
    """Quote a Python string as a SQL literal."""
    return "'" + s.replace("'", "''") + "'"
