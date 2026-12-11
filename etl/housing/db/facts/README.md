# db/facts — fact projection contract

Each file `db/facts/<dataset_slug>.sql` is an **idempotent upsert** projecting
raw rows into `app.fact`; `ingest/run.py` executes it after loading that
dataset.

Rules:

- One file per dataset slug, named exactly after the slug in
  `ingest/datasets.yml` (e.g. `hpd_violations.sql`).
- The statement must be safe to run repeatedly (`ON CONFLICT` upsert keyed on
  `(source_dataset, source_pk)`); re-ingestion must converge, never duplicate.
- Every projected row must populate the full provenance chain:
  `source_dataset`, `source_pk`, `source_row_url`, `source_timestamp`.
- Files here contain SQL only; no application logic.
