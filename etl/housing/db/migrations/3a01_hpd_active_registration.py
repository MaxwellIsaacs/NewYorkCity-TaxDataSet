"""app.hpd_active_registration(bbl): latest non-expired HPD registration.

Revision ID: 3a01
Revises: 0001
Create Date: 2026-06-09

Returns exactly one row: the most-recent non-expired registration for the
BBL (``registrationenddate >= current_date``, latest ``lastregistrationdate``
first, ``registrationid`` as a deterministic tiebreak), or a single all-NULL
row when the BBL has no active registration.

Guarded on the raw nycdb table ``public.hpd_registrations`` (which carries
the ``bbl char(10)`` column added by nycdb's ``add_bbl.sql``). The body is
idempotent (``CREATE OR REPLACE``); if this revision is stamped while the
raw table is absent, re-run the body after ingesting (see db/README.md).
"""

from alembic import op

from db.util import skip_unless_table

# revision identifiers, used by Alembic.
revision = "3a01"
down_revision = "0001"
branch_labels = None
depends_on = None

CREATE_FUNCTION = """
    CREATE OR REPLACE FUNCTION app.hpd_active_registration(_bbl char(10))
    RETURNS TABLE (
        registrationid       integer,
        buildingid           integer,
        boroid               smallint,
        boro                 text,
        housenumber          text,
        lowhousenumber       text,
        highhousenumber      text,
        streetname           text,
        streetcode           integer,
        zip                  text,
        block                integer,
        lot                  smallint,
        bin                  char(7),
        communityboard       smallint,
        lastregistrationdate date,
        registrationenddate  date,
        bbl                  char(10)
    )
    LANGUAGE sql STABLE PARALLEL SAFE
    AS $func$
        SELECT r.registrationid,
               r.buildingid,
               r.boroid,
               r.boro,
               r.housenumber,
               r.lowhousenumber,
               r.highhousenumber,
               r.streetname,
               r.streetcode,
               r.zip,
               r.block,
               r.lot,
               r.bin,
               r.communityboard,
               r.lastregistrationdate,
               r.registrationenddate,
               r.bbl
        FROM (SELECT 1) AS one
        LEFT JOIN LATERAL (
            SELECT *
            FROM public.hpd_registrations reg
            WHERE reg.bbl = _bbl
              AND reg.registrationenddate >= current_date
            ORDER BY reg.lastregistrationdate DESC NULLS LAST,
                     reg.registrationid DESC
            LIMIT 1
        ) AS r ON true
    $func$
"""


def upgrade() -> None:
    if not skip_unless_table(op, "public", "hpd_registrations"):
        return
    op.execute(CREATE_FUNCTION)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.hpd_active_registration(char(10))")
