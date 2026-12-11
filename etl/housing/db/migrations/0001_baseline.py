"""Baseline: extensions, schema app, normalization authority, core tables.

Revision ID: 0001
Revises:
Create Date: 2026-06-09

Everything the API reads lives in schema ``app``; raw nycdb-loaded tables
are loader-owned and are never created or altered here. This revision is
the single authority for BBL / name / entity-name / address normalization —
no other task may reimplement these functions.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- Extensions + schema -------------------------------------------
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent WITH SCHEMA public")
    op.execute("CREATE EXTENSION IF NOT EXISTS fuzzystrmatch WITH SCHEMA public")
    op.execute("CREATE SCHEMA IF NOT EXISTS app")

    # public.unaccent(text) is only STABLE (it dereferences the dictionary
    # by search_path). The two-argument form with an explicit regdictionary
    # is deterministic, so we wrap it once and mark it IMMUTABLE; every
    # app.* normalizer builds on this wrapper and can itself be IMMUTABLE
    # (and therefore usable in indexes and generated columns).
    op.execute("""
        CREATE OR REPLACE FUNCTION app.immutable_unaccent(text)
        RETURNS text
        LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
        RETURN public.unaccent('public.unaccent'::regdictionary, $1)
    """)

    # --- app.normalize_bbl ---------------------------------------------
    # Canonical 10-char BBL: 1 borough digit (1-5) + 5 block digits +
    # 4 lot digits. Handles the pad-difference issue across HPD / DOF /
    # PLUTO / ACRIS:
    #   * hyphenated borough-block-lot ('1-00012-0001', '1-12-1'):
    #     borough exactly one digit 1-5, block 1-5 digits, lot 1-4 digits,
    #     zero-padded to 1+5+4;
    #   * already-normalized: exactly 10 digits with a valid borough digit;
    #   * anything else (including 9-digit unhyphenated forms, which are
    #     ambiguous between block- and lot-underpadding) -> NULL.
    op.execute(r"""
        CREATE OR REPLACE FUNCTION app.normalize_bbl(raw text)
        RETURNS char(10)
        LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE STRICT
        AS $$
        DECLARE
            s text := trim(raw);
            parts text[];
        BEGIN
            IF s ~ '^[1-5]-[0-9]{1,5}-[0-9]{1,4}$' THEN
                parts := string_to_array(s, '-');
                RETURN parts[1] || lpad(parts[2], 5, '0') || lpad(parts[3], 4, '0');
            ELSIF s ~ '^[1-5][0-9]{9}$' THEN
                RETURN s;
            ELSE
                RETURN NULL;
            END IF;
        END;
        $$
    """)

    # --- Name / address normalization authority -------------------------
    # app.normalize_name(text): for human names. unaccent, uppercase,
    # punctuation -> space, collapse whitespace, trim; empty -> NULL.
    op.execute(r"""
        CREATE OR REPLACE FUNCTION app.normalize_name(raw text)
        RETURNS text
        LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
        RETURN NULLIF(
            trim(
                regexp_replace(
                    regexp_replace(
                        upper(app.immutable_unaccent(raw)),
                        '[^A-Z0-9 ]+', ' ', 'g'
                    ),
                    ' +', ' ', 'g'
                )
            ),
            ''
        )
    """)

    # app.normalize_entity_name(text): normalize_name plus stripping of
    # TRAILING corporate designators (repeatedly, so 'X CO LLC' -> 'X').
    # Because normalize_name turns punctuation into spaces, 'L.L.C.'
    # arrives as 'L L C'. Designator list (documented in db/README.md):
    #   LLC, L L C, PLLC, P L L C, INC, INCORPORATED, CORP, CORPORATION,
    #   CO, COMPANY, LP, L P, LLP, L L P, LTD, LIMITED.
    # If stripping would consume the whole name (e.g. the name IS 'LLC'),
    # the unstripped normalized name is returned instead.
    op.execute(r"""
        CREATE OR REPLACE FUNCTION app.normalize_entity_name(raw text)
        RETURNS text
        LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE STRICT
        AS $$
        DECLARE
            n text := app.normalize_name(raw);
            stripped text;
        BEGIN
            IF n IS NULL THEN
                RETURN NULL;
            END IF;
            stripped := regexp_replace(
                n,
                '( (LLC|L L C|PLLC|P L L C|INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|LP|L P|LLP|L L P|LTD|LIMITED))+$',
                ''
            );
            RETURN COALESCE(NULLIF(stripped, ''), n);
        END;
        $$
    """)

    # app.normalize_address(text): uppercase, unaccent, punctuation other
    # than hyphens -> space (hyphens are load-bearing in Queens addresses
    # like 34-12 31ST AVE), standardize whole-word suffix/directional
    # abbreviations (table documented in db/README.md), collapse
    # whitespace, trim; empty -> NULL.
    op.execute(r"""
        CREATE OR REPLACE FUNCTION app.normalize_address(raw text)
        RETURNS text
        LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE STRICT
        AS $$
        DECLARE
            s text;
            pair text[];
        BEGIN
            s := upper(app.immutable_unaccent(raw));
            -- punctuation (except hyphen) to space
            s := regexp_replace(s, '[^A-Z0-9 -]+', ' ', 'g');
            FOREACH pair SLICE 1 IN ARRAY ARRAY[
                ['STREET',     'ST'],
                ['AVENUE',     'AVE'],
                ['BOULEVARD',  'BLVD'],
                ['PLACE',      'PL'],
                ['ROAD',       'RD'],
                ['DRIVE',      'DR'],
                ['LANE',       'LN'],
                ['COURT',      'CT'],
                ['TERRACE',    'TER'],
                ['PARKWAY',    'PKWY'],
                ['HIGHWAY',    'HWY'],
                ['EXPRESSWAY', 'EXPY'],
                ['SQUARE',     'SQ'],
                ['PLAZA',      'PLZ'],
                ['CONCOURSE',  'CONC'],
                ['CRESCENT',   'CRES'],
                ['EAST',       'E'],
                ['WEST',       'W'],
                ['NORTH',      'N'],
                ['SOUTH',      'S'],
                ['APARTMENT',  'APT'],
                ['FLOOR',      'FL'],
                ['SUITE',      'STE'],
                ['BASEMENT',   'BSMT']
            ] LOOP
                s := regexp_replace(s, '\m' || pair[1] || '\M', pair[2], 'g');
            END LOOP;
            RETURN NULLIF(trim(regexp_replace(s, ' +', ' ', 'g')), '');
        END;
        $$
    """)

    # --- Core tables -----------------------------------------------------
    op.execute("""
        CREATE TABLE app.person (
            person_id        bigserial PRIMARY KEY,
            normalized_name  text NOT NULL,
            display_name     text,
            source_dataset   text NOT NULL,
            source_pk        text NOT NULL,
            created_at       timestamptz DEFAULT now(),
            UNIQUE (normalized_name, source_dataset, source_pk)
        )
    """)
    op.execute("CREATE INDEX person_normalized_name_idx ON app.person (normalized_name)")
    op.execute(
        "CREATE INDEX person_normalized_name_trgm_idx ON app.person "
        "USING gin (normalized_name public.gin_trgm_ops)"
    )

    op.execute("""
        CREATE TABLE app.entity (
            entity_id        bigserial PRIMARY KEY,
            normalized_name  text NOT NULL,
            dos_id           text,
            source_dataset   text NOT NULL,
            source_pk        text NOT NULL,
            created_at       timestamptz DEFAULT now(),
            UNIQUE (normalized_name, source_dataset, source_pk)
        )
    """)
    op.execute("CREATE INDEX entity_normalized_name_idx ON app.entity (normalized_name)")
    op.execute(
        "CREATE INDEX entity_normalized_name_trgm_idx ON app.entity "
        "USING gin (normalized_name public.gin_trgm_ops)"
    )

    op.execute("""
        CREATE TABLE app.fact (
            fact_id          bigserial PRIMARY KEY,
            bbl              char(10),
            source_dataset   text NOT NULL,
            source_pk        text NOT NULL,
            source_row_url   text,
            source_timestamp timestamptz,
            ingested_at      timestamptz NOT NULL DEFAULT now(),
            payload          jsonb NOT NULL,
            UNIQUE (source_dataset, source_pk)
        )
    """)
    op.execute("CREATE INDEX fact_bbl_idx ON app.fact (bbl)")
    op.execute("CREATE INDEX fact_source_dataset_idx ON app.fact (source_dataset)")

    op.execute("""
        CREATE TABLE app.dataset_caveats (
            dataset_slug text,
            caveat       text,
            PRIMARY KEY (dataset_slug, caveat)
        )
    """)

    # Ingest bookkeeping. EXACT contract shared with task 2.a, whose
    # bootstrap may already have created these -> IF NOT EXISTS.
    op.execute("""
        CREATE TABLE IF NOT EXISTS app.ingest_log (
            id bigserial PRIMARY KEY,
            dataset_slug text NOT NULL,
            started_at timestamptz NOT NULL,
            finished_at timestamptz,
            rows_before bigint,
            rows_after bigint,
            status text NOT NULL CHECK (status IN ('running','success','failure')),
            error text
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS app.dataset_freshness (
            dataset_slug text PRIMARY KEY,
            socrata_id text,
            rows_updated_at timestamptz,
            view_last_modified timestamptz,
            last_ingest_at timestamptz,
            checked_at timestamptz NOT NULL
        )
    """)


def downgrade() -> None:
    # Drops everything app-owned. Extensions are shared (raw nycdb tables
    # and other databases' objects may depend on them) and are kept.
    op.execute("DROP SCHEMA app CASCADE")
