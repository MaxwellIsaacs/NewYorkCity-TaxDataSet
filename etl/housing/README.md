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
