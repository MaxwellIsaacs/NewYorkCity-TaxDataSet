"""app.cfb_donations_by_normalized_name(name): exact-name donation lookup.

Revision ID: 3f02
Revises: 3f01
Create Date: 2026-06-23

Returns every CFB contribution across all loaded cycles whose normalized
donor name (``app.normalize_name(donor_name)``, stored as
``cfb_contributions.normalized_donor_name``) is EXACTLY equal to the
normalized form of the argument. This is the v1 exact-normalized-match
contract: no fuzzy matching, no manual queue.

INTERFACE (frozen — consumed by 5.b ``person_summary`` and 6.a
``/api/person``): one row per matching contribution with columns
``(cycle, recipient, candidate, amount, contribution_date)``. ``recipient``
is the committee id (COMMITTEE) and ``candidate`` is the recipient display
name (RECIPNAME); ``amount`` is the monetary amount, ``contribution_date``
the date received.

Guarded on the loader-owned raw table ``public.cfb_contributions``; the body
is idempotent (CREATE OR REPLACE). If stamped before the loader created the
table, re-run the body after ingesting (see db/README.md).
"""

from alembic import op

from db.util import skip_unless_table

# revision identifiers, used by Alembic.
revision = "3f02"
down_revision = "3f01"
branch_labels = None
depends_on = None

CREATE_FUNCTION = """
    CREATE OR REPLACE FUNCTION app.cfb_donations_by_normalized_name(name text)
    RETURNS TABLE (
        cycle             text,
        recipient         text,
        candidate         text,
        amount            numeric,
        contribution_date date
    )
    LANGUAGE sql STABLE PARALLEL SAFE
    AS $func$
        SELECT c.cycle,
               c.committee   AS recipient,
               c.recipname   AS candidate,
               c.amnt        AS amount,
               c.contrib_date AS contribution_date
        FROM public.cfb_contributions AS c
        WHERE c.normalized_donor_name IS NOT NULL
          AND c.normalized_donor_name = app.normalize_name($1)
        ORDER BY c.cycle DESC, c.contrib_date DESC NULLS LAST, c.contribution_pk
    $func$
"""

# A no-op definition used when the raw table is absent at stamp time, so the
# function signature still exists (returns no rows). Replaced by the real
# body on the next migrate after the loader has created the table.
CREATE_FUNCTION_STUB = """
    CREATE OR REPLACE FUNCTION app.cfb_donations_by_normalized_name(name text)
    RETURNS TABLE (
        cycle             text,
        recipient         text,
        candidate         text,
        amount            numeric,
        contribution_date date
    )
    LANGUAGE sql STABLE PARALLEL SAFE
    AS $func$
        SELECT NULL::text, NULL::text, NULL::text, NULL::numeric, NULL::date
        WHERE false
    $func$
"""


def upgrade() -> None:
    if skip_unless_table(op, "public", "cfb_contributions"):
        op.execute(CREATE_FUNCTION)
    else:
        op.execute(CREATE_FUNCTION_STUB)


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION IF EXISTS app.cfb_donations_by_normalized_name(text)"
    )
