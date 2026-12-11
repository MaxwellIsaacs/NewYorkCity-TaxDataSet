# db/ — schema, migrations, normalization authority

Two-layer schema:

- **Raw layer** (`public.*`): tables loaded by nycdb. Loader-owned —
  migrations never `CREATE` or own them, and may only decorate them
  (indexes, the `portfolio_id` column) behind the raw-table guard below.
- **App layer** (`app.*`): everything the API reads. Owned exclusively by
  the migrations in this directory.

`just migrate` runs `alembic upgrade heads` from the repo root
(`alembic.ini` lives there; the environment is `db/env.py`, revisions are
`db/migrations/`). It is idempotent: re-running it is a no-op.
The database URL comes from `common.settings.Settings().database_url`
(env `DATABASE_URL`) via `db/env.py`, which also normalizes the scheme to
the psycopg-3 SQLAlchemy driver (`postgresql://` → `postgresql+psycopg://`).
Offline `--sql` mode is unsupported (the raw-table guard needs a live
catalog).

## Migration conventions

- DDL is written as **raw SQL** through `op.execute(...)`; no SQLAlchemy
  metadata, no autogenerate.
- **Deterministic rev-ids.** The baseline is `0001` (`down_revision=None`).
  Each downstream task uses its own prefix and numbers within it:

  | task | rev-ids        |
  |------|----------------|
  | 2.b  | `0001` (baseline, this dir) |
  | 3.a  | `3a01`, `3a02`, … |
  | 3.b  | `3b01`, … |
  | 3.c  | `3c01`, … |
  | 3.d  | `3d01`, … |
  | 3.e  | `3e01`, … |
  | 3.f  | `3f01`, … |
  | 5.a  | `5a01`, … |
  | 5.b  | `5b01`, … |

  A task's **first** revision chains `down_revision = "0001"`; later ones
  chain within the task's own prefix (`3a02` revises `3a01`). This yields
  one alembic branch per task and **no merge revisions**: `just migrate`
  applies all branch heads via `alembic upgrade heads` (plural — always
  use `heads`, never `head`).
- Generating a revision (or copy `db/script.py.mako` by hand and fill in
  `revision` / `down_revision` — both are fine, the rev-id must be set
  explicitly either way):

  ```sh
  # first revision of task 3.a (0001 already has children -> --splice)
  alembic revision --rev-id 3a01 --head 0001 --splice -m "hpd app views"
  # subsequent revisions chain within the prefix
  alembic revision --rev-id 3a02 --head 3a01 -m "hpd contact indexes"
  ```

- Migration files live flat in `db/migrations/` and are named
  `<rev_id>_<slug>.py`.

## Raw-table guard (migrations touching nycdb tables)

Raw tables may not exist yet (fresh database, dataset not ingested).
Any migration that decorates a raw table must inspect existence first and
log-and-skip, using `db/util.py`:

```python
from db.util import skip_unless_table

def upgrade():
    if not skip_unless_table(op, "public", "hpd_contacts"):
        return
    op.execute("CREATE INDEX IF NOT EXISTS hpd_contacts_name_idx ON ...")
```

- `db.util.table_exists(conn_or_op, schema, table) -> bool` accepts the
  alembic `op` object, a SQLAlchemy `Connection`, or a DB-API (psycopg)
  connection, and returns True only for ordinary/partitioned tables.
- `db.util.skip_unless_table(...)` is the same check plus an
  `alembic.runtime.migration` log line when skipping.
- **Write the guarded DDL idempotently** (`CREATE INDEX IF NOT EXISTS`,
  `ADD COLUMN IF NOT EXISTS`). Alembic records the revision as applied
  even when it skipped, so if the dataset is ingested later the DDL is
  applied by re-running the revision body:
  `alembic downgrade <rev>-1 && alembic upgrade heads` (safe because the
  body is idempotent), or by the ingest pipeline executing the same SQL.

## Baseline `0001` — what it provides

Extensions (schema `public`): `pg_trgm`, `postgis`, `unaccent`,
`fuzzystrmatch`. Schema `app`.

### Normalization authority (no other task may reimplement these)

All functions are `IMMUTABLE PARALLEL SAFE STRICT` (safe for indexes and
generated columns; `NULL` in → `NULL` out). `app.immutable_unaccent(text)`
is an internal immutable wrapper over the two-argument
`public.unaccent(regdictionary, text)`; use the `app.*` normalizers, not
it, in application code.

- **`app.normalize_bbl(text) -> char(10)`** — canonical 10-char BBL
  (1 borough digit 1–5, 5 block digits, 4 lot digits), handling the
  pad-difference issue across HPD / DOF / PLUTO / ACRIS:
  - hyphenated `borough-block-lot` (borough exactly 1 digit 1–5, block
    1–5 digits, lot 1–4 digits): zero-padded, e.g.
    `'1-00012-0001'` → `'1000120001'`, `'1-12-1'` → `'1000120001'`;
  - unhyphenated: accepted only if **exactly 10 digits** with a valid
    borough digit, returned as-is;
  - anything else → `NULL` — including 9-digit unhyphenated forms such
    as `'100012001'`, which are ambiguous between block- and
    lot-underpadding.
- **`app.normalize_name(text)`** — for human names: `unaccent`,
  uppercase, punctuation → space, collapse whitespace, trim;
  empty result → `NULL`.
- **`app.normalize_entity_name(text)`** — `normalize_name`, then strip
  *trailing* corporate designators, repeatedly (`'X CO LLC'` → `'X'`).
  Designator tokens (post-normalization, so `L.L.C.` matches as `L L C`):

  | designator | matches (pre-normalization examples) |
  |------------|--------------------------------------|
  | `LLC`, `L L C` | LLC, L.L.C. |
  | `PLLC`, `P L L C` | PLLC, P.L.L.C. |
  | `INC`, `INCORPORATED` | Inc, Inc., Incorporated |
  | `CORP`, `CORPORATION` | Corp, Corp., Corporation (so "X Realty Corp" → "X REALTY") |
  | `CO`, `COMPANY` | Co, Co., Company |
  | `LP`, `L P` | LP, L.P. |
  | `LLP`, `L L P` | LLP, L.L.P. |
  | `LTD`, `LIMITED` | Ltd, Ltd., Limited |

  If stripping would consume the entire name (the name *is* a
  designator), the unstripped normalized name is returned.
- **`app.normalize_address(text)`** — uppercase, `unaccent`, punctuation
  **except hyphens** → space (hyphens are load-bearing in Queens
  addresses: `34-12 31st Ave`), whole-word abbreviation table below,
  collapse whitespace, trim; empty → `NULL`. Abbreviation table:

  | word | abbrev | | word | abbrev |
  |------|--------|-|------|--------|
  | STREET | ST | | SQUARE | SQ |
  | AVENUE | AVE | | PLAZA | PLZ |
  | BOULEVARD | BLVD | | CONCOURSE | CONC |
  | PLACE | PL | | CRESCENT | CRES |
  | ROAD | RD | | EAST | E |
  | DRIVE | DR | | WEST | W |
  | LANE | LN | | NORTH | N |
  | COURT | CT | | SOUTH | S |
  | TERRACE | TER | | APARTMENT | APT |
  | PARKWAY | PKWY | | FLOOR | FL |
  | HIGHWAY | HWY | | SUITE | STE |
  | EXPRESSWAY | EXPY | | BASEMENT | BSMT |

  Known tradeoff: directionals are replaced wherever they appear as a
  whole word, so `90 EAST END AVENUE` → `90 E END AVE`. That is fine for
  matching as long as **both** sides of a comparison go through
  `app.normalize_address` — which is the rule.

### Tables

- `app.person (person_id bigserial PK, normalized_name text NOT NULL,
  display_name text, source_dataset text NOT NULL, source_pk text NOT
  NULL, created_at timestamptz DEFAULT now(),
  UNIQUE (normalized_name, source_dataset, source_pk))` — btree + trgm-gin
  indexes on `normalized_name`.
- `app.entity (entity_id bigserial PK, normalized_name text NOT NULL,
  dos_id text, source_dataset text NOT NULL, source_pk text NOT NULL,
  created_at timestamptz DEFAULT now(),
  UNIQUE (normalized_name, source_dataset, source_pk))` — same indexing.
- `app.fact (fact_id bigserial PK, bbl char(10), source_dataset text NOT
  NULL, source_pk text NOT NULL, source_row_url text, source_timestamp
  timestamptz, ingested_at timestamptz NOT NULL DEFAULT now(), payload
  jsonb NOT NULL, UNIQUE (source_dataset, source_pk))` — indexes on `bbl`
  and `source_dataset`. **Every API-surfaced datum is a fact row**;
  ingest tasks project into it via idempotent
  `INSERT ... ON CONFLICT (source_dataset, source_pk) DO UPDATE`
  statements in `db/facts/<dataset_slug>.sql` (see `db/facts/README.md`).
- `app.dataset_caveats (dataset_slug text, caveat text,
  PRIMARY KEY (dataset_slug, caveat))`.
- `app.ingest_log` / `app.dataset_freshness` — ingest bookkeeping, exact
  contract shared with `ingest/run.py` (task 2.a); created with
  `IF NOT EXISTS` because 2.a's bootstrap may have created them first.
  See `db/migrations/0001_baseline.py` for the column lists — do not
  alter them without coordinating with `ingest/`.

## Tests

`tests/db/` runs against `RML_TEST_DATABASE_URL` (skipped when unset).
`tests/db/conftest.py` upgrades that database to `heads` once per session,
so the suite is also a live check of migration idempotence.
