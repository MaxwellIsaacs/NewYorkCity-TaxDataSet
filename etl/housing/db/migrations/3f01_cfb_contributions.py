"""Raw table cfb_contributions for the CFB "Follow the Money" custom loader.

Revision ID: 3f01
Revises: 0001
Create Date: 2026-06-23

The CFB bulk contribution CSVs (one per election cycle, from nyccfb.info)
are loaded by ``ingest/cfb_donations.py`` into ``public.cfb_contributions``.

LEGAL POSTURE: donor (and intermediary) ADDRESS fields disclosed in the
bulk file are deliberately NOT stored here. The CSV carries STRNO, STRNAME,
APARTMENT, BOROUGHCD, CITY, STATE, ZIP, and the employer/intermediary
address columns; none of those have a column in this table. Only
contribution facts, the contributor display name, recipient/committee
metadata, amount, date, occupation and employer NAME (not employer address)
are retained. A test in ``tests/cfb/`` guard-asserts that no address-like
column exists here.

The table is loader-owned but its DDL lives in this migration so the schema
is reproducible on a fresh database (the loader only writes rows). It is
created here unconditionally (it does not depend on any raw nycdb table).
``app.normalize_name`` (baseline 0001) is the single name normalizer; the
``normalized_donor_name`` column is a stored generated column over it, and
is the matching key against ``app.person.normalized_name``.
"""

from alembic import op

from db.util import table_exists

# revision identifiers, used by Alembic.
revision = "3f01"
down_revision = "0001"
branch_labels = None
depends_on = None

CREATE_TABLE = """
    CREATE TABLE public.cfb_contributions (
        -- synthetic stable key: '<cycle>:<row ordinal within that cycle file>'
        contribution_pk text PRIMARY KEY,
        cycle           text NOT NULL,
        -- recipient / committee metadata
        officecd        text,
        recipid         text,
        canclass        text,
        recipname       text,
        committee       text,
        filing          text,
        schedule        text,
        pageno          text,
        sequenceno      text,
        refno           text,
        contrib_date    date,
        refunddate      date,
        -- contributor: NAME only, NO address columns (legal posture)
        donor_name      text,
        c_code          text,
        occupation      text,
        empname         text,
        amnt            numeric,
        matchamnt       numeric,
        prevamnt        numeric,
        pay_method      text,
        -- intermediary: number/name only, NO address columns
        intermno        text,
        intermname      text,
        intoccupa       text,
        purposecd       text,
        exemptcd        text,
        adjtypecd       text,
        rr_ind          text,
        seg_ind         text,
        int_c_code      text,
        -- matching key: app.normalize_name(donor_name), stored & indexed
        normalized_donor_name text
            GENERATED ALWAYS AS (app.normalize_name(donor_name)) STORED,
        source_row_url  text
    )
"""


def upgrade() -> None:
    # Idempotent: only create if not already present. The loader owns rows;
    # this guards a re-stamp on a database where the loader already ran the
    # equivalent DDL.
    if table_exists(op, "public", "cfb_contributions"):
        return
    op.execute(CREATE_TABLE)
    op.execute(
        "CREATE INDEX cfb_contributions_normalized_donor_name_idx "
        "ON public.cfb_contributions (normalized_donor_name)"
    )
    op.execute(
        "CREATE INDEX cfb_contributions_cycle_idx "
        "ON public.cfb_contributions (cycle)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.cfb_contributions")
