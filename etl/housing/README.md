# etl/housing

Rental housing accountability pipeline (from whosmylandlord): 20 NYC datasets loaded into PostgreSQL with per-row provenance, then projected into `app.fact`, address and portfolio tables.

Read first: [`LEGAL-POSTURE.md`](LEGAL-POSTURE.md). Nothing here publishes tenant identities or natural-person home addresses.

```bash
cd etl/housing
python -m ingest.run --dry-run           # list every dataset with upstream freshness, loads nothing
python -m ingest.run --dataset hpd_violations
python -m ingest.run --all               # in datasets.yml order
alembic upgrade heads                    # app-layer schema (needs DATABASE_URL)
```

| Path | Role |
| --- | --- |
| `ingest/datasets.yml` | Registry of every upstream dataset (slug, Socrata id, loader) |
| `ingest/` | Downloaders and loaders |
| `db/migrations/` | Alembic revisions, raw SQL only |
| `db/facts/*.sql` | One projection per dataset into `app.fact` |
| `etl/delta/` | Keyset delta pulls |
| `etl/portfolio/` | Owner portfolio graph rebuild |
| `etl/acris_enrichment/` | Deed and mortgage enrichment |
| `geocoder/` | Address to BBL service with a lookup log |
| `scripts/` | Address index builds, dump fetch and restore, freshness checks |

Needs PostgreSQL and `pip install .[etl]` from the repo root. The committed `datasets/housing/` extracts come from `etl/crossover/`, not from this folder directly.

## Known gaps in this copy

These were referenced by the original whosmylandlord repository and did not come across:

- `tests/db/` (database tests, run against `RML_TEST_DATABASE_URL`): not carried over, so migrations and fact projections are untested here.
- `vendor/nycdb` (git submodule used by `ingest/bootstrap.sh`): not included and no `.gitmodules` exists. `nycdb`-based loaders need it added by hand.
- `etl/housing/whosmylandlord/` (output folder of `regenerate_aggregates.sh`): created on demand, nothing is committed there.
- The join that produces the `wml` table used by `etl/crossover/` (violation, litigation and harassment counts per BBL) lives in the private WhosMyLandlord / wpt-wml-maps code, not here. `etl/crossover/build_combined.py` consumes its output. See `etl/crossover/README.md`.
