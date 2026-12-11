"""Seed app.dataset_caveats for the five DOB + OATH/ECB datasets.

Revision ID: 3b03
Revises: 3b02
Create Date: 2026-06-09

Idempotent (ON CONFLICT DO NOTHING against the (dataset_slug, caveat) PK).
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "3b03"
down_revision = "3b02"
branch_labels = None
depends_on = None

CAVEATS: list[tuple[str, str]] = [
    (
        "dob_violations",
        "BIS-era violations; device numbers and dispositions are free text "
        "and inconsistent. ECB/OATH-adjudicated violations live in dob_ecb.",
    ),
    (
        "dob_ecb",
        "Overlaps the OATH datasets (oath_hearings / oath_ecb): these are "
        "OATH-adjudicated DOB violations, so the same case appears in both "
        "sources — cross-agency duplication; do not sum penalties across "
        "dob_ecb and OATH for the same BBL. Upstream penalty column is "
        "misspelled 'penalityimposed'.",
    ),
    (
        "dob_complaints",
        "No BBL column upstream (house number / street / BIN only); facts "
        "carry a NULL bbl and must be joined via BIN. Complaint numbers can "
        "recur across DOB runs; the fact projection keeps the most recent "
        "row per complaint number.",
    ),
    (
        "oath_hearings",
        "Respondent names are as-charged on the ticket, not adjudicated "
        "identity — the named respondent may not be the beneficial owner. "
        "Upstream (jz4z-kudi) has dropped the Respondent First Name column: "
        "respondentfirstname is always NULL and full names appear in "
        "respondentlastname.",
    ),
    (
        "oath_hearings",
        "penaltyimposed is the authoritative penalty (used by "
        "app.oath_by_bbl); totalviolationamount is the amount charged and "
        "balancedue the amount outstanding — do not sum them together.",
    ),
    (
        "oath_ecb",
        "Filtered view (a3tu-zh2h) of the same OATH case-status family as "
        "oath_hearings (jz4z-kudi): every record here also appears in "
        "oath_hearings, and DOB-issued records also appear in dob_ecb — "
        "cross-agency duplication; excluded from app.oath_by_bbl to avoid "
        "double counting.",
    ),
    (
        "oath_ecb",
        "No respondent_first_name and no violation_location_bbl upstream: "
        "full respondent names are in respondent_last_name (as-charged, not "
        "adjudicated identity) and the BBL must be derived from the borough "
        "name + block + lot columns, which are blank for many records.",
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
