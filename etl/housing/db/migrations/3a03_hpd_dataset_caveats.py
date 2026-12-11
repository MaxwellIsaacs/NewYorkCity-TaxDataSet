"""Seed app.dataset_caveats for the six HPD dataset slugs.

Revision ID: 3a03
Revises: 3a02
Create Date: 2026-06-09

Caveats are append-only documentation rows surfaced by the API. The
registration/contacts caveat language required by the spec is included
verbatim: self-reported; expiry common; Head Officer may be site manager
or attorney rather than beneficial owner.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "3a03"
down_revision = "3a02"
branch_labels = None
depends_on = None

CAVEATS: list[tuple[str, str]] = [
    (
        "hpd_registrations",
        "Self-reported by owners; expiry common — lapsed registrations are "
        "routine, so absence of an active registration is not proof of "
        "non-ownership. Head Officer may be site manager or attorney rather "
        "than beneficial owner.",
    ),
    (
        "hpd_contacts",
        "Self-reported; expiry common. Head Officer may be site manager or "
        "attorney rather than beneficial owner. Contact rows carry business "
        "addresses only; join to hpd_registrations on registrationid.",
    ),
    (
        "hpd_violations",
        "Classes A/B/C/I; class I (vacate orders / HLD orders) is often "
        "missed in naive counts. Open/close status lags inspection reality.",
    ),
    (
        "hpd_complaints",
        "Loaded from the combined HPD Complaints and Problems dataset "
        "ygpa-z7cr (the spec-era complaint dataset uwyv-629c was retired "
        "upstream); complaint rows are de-duplicated by complaintid from "
        "problem-level rows. Complaint volume reflects tenant reporting "
        "propensity, not just conditions.",
    ),
    (
        "hpd_complaint_problems",
        "Loaded from the combined HPD Complaints and Problems dataset "
        "ygpa-z7cr (the spec-era problem dataset a2nx-4u46 was retired "
        "upstream); one row per problemid, join to complaints via "
        "complaintid. Duplicate problems are flagged, not removed.",
    ),
    (
        "hpd_litigations",
        "HPD-initiated cases only (heat, repair orders, 7A); "
        "tenant-initiated HP actions are not in this dataset. Respondent is "
        "the named defendant, who may be an agent rather than the owner.",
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
