#!/usr/bin/env bash
#
# Regenerate the whosmylandlord/*.csv extracts from the WhosMyLandlord Postgres
# database. Read-only: every query is a SELECT wrapped in \copy ... TO STDOUT.
#
# Point DATABASE_URL at a read replica or local copy of the WML database, e.g.
#   export DATABASE_URL="postgresql://readonly@HOST:PORT/rml"
# then run it from etl/housing:
#   ./regenerate_aggregates.sh [OUT_DIR]   (default OUT_DIR: ./whosmylandlord, created if missing)
#
# source_datasets.csv is NOT produced here — it is derived from the pipeline's
# ingest/datasets.yml registry.

set -euo pipefail

DB="${DATABASE_URL:?set DATABASE_URL to the WhosMyLandlord Postgres connection string}"
OUT="${1:-$(cd "$(dirname "$0")" && pwd)/whosmylandlord}"
mkdir -p "$OUT"

copy() { psql "$DB" -c "\copy ($1) TO STDOUT WITH CSV HEADER"; }

copy "SELECT dataset_slug, socrata_id, rows_updated_at, view_last_modified, last_ingest_at, checked_at
      FROM app.dataset_freshness ORDER BY dataset_slug" > "$OUT/dataset_freshness.csv"

copy "SELECT dataset_slug, caveat FROM app.dataset_caveats ORDER BY dataset_slug" \
      > "$OUT/dataset_caveats.csv"

copy "SELECT n.nspname AS schema, c.relname AS table_name, c.reltuples::bigint AS approx_rows
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname IN ('app','public') AND c.relkind = 'r' AND c.reltuples >= 0
      ORDER BY c.reltuples DESC" > "$OUT/table_row_counts.csv"

copy "SELECT count(*) AS portfolios,
             sum(bbl_count) AS total_buildings,
             sum(open_violations_a) AS open_violations_class_a,
             sum(open_violations_b) AS open_violations_class_b,
             sum(open_violations_c) AS open_violations_class_c,
             sum(open_complaints) AS open_complaints,
             round(sum(oath_penalties)) AS oath_penalties_total
      FROM app.portfolio_aggregate" > "$OUT/citywide_portfolio_totals.csv"

echo "Regenerated CSVs in $OUT"
