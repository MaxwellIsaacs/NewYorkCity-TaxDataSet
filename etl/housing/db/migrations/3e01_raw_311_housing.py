"""raw_311_housing: month-partitioned parent + partition-creation helper.

Revision ID: 3e01
Revises: 0001
Create Date: 2026-06-23

Task 3.e owns ``public.raw_311_housing`` end to end: it is loaded by the
custom ``ingest/r311_housing.py`` path (NOT nycdb), so its DDL lives here
rather than being loader-owned in the generic socrata_direct sense. It is a
native Postgres RANGE-partitioned table on ``created_date`` (one partition
per calendar month); the loader creates partitions on demand by calling the
``app.ensure_311_month_partition(date)`` helper this revision installs.

All columns are ``text`` except ``created_date`` (the partition key, typed
``timestamptz`` so range routing works) and the added ``bbl``/``geocode``
columns are absent here — 311 carries its own upstream ``bbl`` and is keyed
by ``unique_key``; geocoding is an evictions-only concern.

Idempotent: every object uses IF NOT EXISTS / CREATE OR REPLACE, and the
table-creation is guarded so re-running after a load does not clobber data.
"""

from alembic import op

from db.util import table_exists

# revision identifiers, used by Alembic.
revision = "3e01"
down_revision = "0001"
branch_labels = None
depends_on = None

# Columns the loader writes (sanitized Socrata field names). created_date is
# the partition key and is typed; everything else stays text (raw mirror).
TEXT_COLUMNS = [
    "unique_key",
    "closed_date",
    "agency",
    "agency_name",
    "complaint_type",
    "descriptor",
    "descriptor_2",
    "location_type",
    "incident_zip",
    "incident_address",
    "street_name",
    "address_type",
    "city",
    "status",
    "resolution_description",
    "resolution_action_updated_date",
    "community_board",
    "council_district",
    "police_precinct",
    "bbl",
    "borough",
    "x_coordinate_state_plane",
    "y_coordinate_state_plane",
    "open_data_channel_type",
    "park_facility_name",
    "park_borough",
    "latitude",
    "longitude",
]


def upgrade() -> None:
    if not table_exists(op, "public", "raw_311_housing"):
        cols = ",\n            ".join(f"{c} text" for c in TEXT_COLUMNS)
        op.execute(
            f"""
            CREATE TABLE public.raw_311_housing (
                unique_key_pk bigserial,
                created_date timestamptz NOT NULL,
                {cols},
                PRIMARY KEY (unique_key_pk, created_date)
            ) PARTITION BY RANGE (created_date)
            """
        )
        # Catch-all partition for rows whose created_date is NULL/unparseable
        # or falls outside any month partition the loader has created. RANGE
        # partitioning has no implicit default, so a DEFAULT partition keeps
        # the load from erroring on a stray date. The loader still creates
        # month partitions for the bulk of rows; only stragglers land here.
        op.execute(
            "CREATE TABLE IF NOT EXISTS public.raw_311_housing_default "
            "PARTITION OF public.raw_311_housing DEFAULT"
        )

    # Index helpers on the parent (propagate to every partition). complaint
    # type + status are the slim-payload columns 5.b/4.a read; bbl supports
    # bbl_summary 311-by-BBL counts.
    op.execute(
        "CREATE INDEX IF NOT EXISTS raw_311_housing_complaint_type_idx "
        "ON public.raw_311_housing (complaint_type)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS raw_311_housing_bbl_idx "
        "ON public.raw_311_housing (bbl)"
    )

    # Partition-creation helper the custom loader calls per distinct month it
    # sees. Given any date, it ensures the [month_start, next_month_start)
    # partition exists. Safe to call concurrently-ish: CREATE TABLE IF NOT
    # EXISTS on the partition name + a guard that the bound is not already
    # attached. Returns the partition relation name.
    op.execute(
        r"""
        CREATE OR REPLACE FUNCTION app.ensure_311_month_partition(d date)
        RETURNS text
        LANGUAGE plpgsql
        AS $$
        DECLARE
            m_start date := date_trunc('month', d)::date;
            m_end   date := (date_trunc('month', d) + interval '1 month')::date;
            part    text := 'raw_311_housing_' || to_char(m_start, 'YYYY_MM');
        BEGIN
            IF to_regclass('public.' || part) IS NOT NULL THEN
                RETURN part;
            END IF;
            BEGIN
                EXECUTE format(
                    'CREATE TABLE public.%I PARTITION OF public.raw_311_housing '
                    'FOR VALUES FROM (%L) TO (%L)',
                    part, m_start::text, m_end::text
                );
            EXCEPTION
                WHEN duplicate_table THEN NULL;       -- raced; fine
                WHEN invalid_object_definition THEN NULL;  -- overlaps existing
            END;
            RETURN part;
        END;
        $$
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.ensure_311_month_partition(date)")
    op.execute("DROP TABLE IF EXISTS public.raw_311_housing CASCADE")
