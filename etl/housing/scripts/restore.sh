#!/usr/bin/env bash
#
# restore.sh — drop the build database, recreate it fresh, and restore from a
# verified pg_dump (custom format, -Fc) via pg_restore. Produces a build-ready
# Postgres for the static build (tier 1.c points postgres.js at this DB).
# (OPERATION BROADWAY tier 1.b)
#
# Dump selection (first match wins):
#   1. first CLI argument                 (path to a .dump file)
#   2. $DUMP_FILE                          (path to a .dump file)
#   3. ${DUMP_DIR}/latest.dump            (symlink maintained by fetch-dump.sh)
#
# If a "<dump>.sha256" sidecar exists, the dump is re-verified before restore;
# a mismatch aborts. A missing sidecar warns but proceeds (e.g. synthetic dumps).
#
# Config knobs (env vars):
#   PGHOST            host or socket dir (default: /tmp/rml-pg-web1b)
#   PGPORT            port              (default: 5450)
#   MAINTENANCE_DB    db to connect to for DROP/CREATE (default: postgres)
#   BUILD_DB          build database name (default: rml_build)
#   DUMP_DIR          dump store (default: <repo>/dumps)
#   PG_RESTORE_JOBS   parallel restore workers (default: 1)
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

export PGHOST="${PGHOST:-/tmp/rml-pg-web1b}"
export PGPORT="${PGPORT:-5450}"
MAINTENANCE_DB="${MAINTENANCE_DB:-postgres}"
BUILD_DB="${BUILD_DB:-rml_build}"
DUMP_DIR="${DUMP_DIR:-${REPO_ROOT}/dumps}"
PG_RESTORE_JOBS="${PG_RESTORE_JOBS:-1}"

log()  { printf '[restore] %s\n' "$*" >&2; }
warn() { printf '[restore] WARNING: %s\n' "$*" >&2; }
err()  { printf '[restore] ERROR: %s\n' "$*" >&2; }

# Resolve the dump path.
DUMP_FILE="${1:-${DUMP_FILE:-${DUMP_DIR}/latest.dump}}"
if [ ! -f "$DUMP_FILE" ]; then
  err "dump not found: ${DUMP_FILE}"
  err "run 'just fetch-dump' first, or pass a dump path: just restore path/to.dump"
  exit 1
fi
# Resolve symlink to its real target for logging + sidecar lookup.
DUMP_REAL="$(readlink -f "$DUMP_FILE")"
log "dump: ${DUMP_REAL}"

# Re-verify checksum if a sidecar is present.
if [ -f "${DUMP_REAL}.sha256" ]; then
  expected="$(awk '{print $1; exit}' "${DUMP_REAL}.sha256")"
  actual="$(sha256sum "$DUMP_REAL" | awk '{print $1}')"
  if [ "$expected" != "$actual" ]; then
    err "checksum mismatch on ${DUMP_REAL} — refusing to restore a corrupt dump."
    exit 1
  fi
  log "checksum verified."
else
  warn "no .sha256 sidecar for dump; restoring without re-verification."
fi

log "target: db='${BUILD_DB}' host='${PGHOST}' port='${PGPORT}'"

# Drop & recreate the build DB. Terminate stragglers so DROP doesn't block.
log "terminating connections to '${BUILD_DB}' (if any)..."
psql -d "$MAINTENANCE_DB" -v ON_ERROR_STOP=1 -tAc \
  "SELECT pg_terminate_backend(pid) FROM pg_stat_activity
   WHERE datname = '${BUILD_DB}' AND pid <> pg_backend_pid();" >/dev/null || true

log "dropping '${BUILD_DB}' (if exists)..."
dropdb --if-exists "$BUILD_DB"

log "creating '${BUILD_DB}'..."
createdb "$BUILD_DB"

# Restore. --no-owner/--no-privileges keep it portable across roles; --exit-on-error
# fails loudly. pg_restore auto-detects the custom (-Fc) format.
log "restoring (pg_restore, jobs=${PG_RESTORE_JOBS})..."
pg_restore \
  --dbname="$BUILD_DB" \
  --no-owner \
  --no-privileges \
  --jobs="$PG_RESTORE_JOBS" \
  --exit-on-error \
  "$DUMP_REAL"

# Sanity: report table count so the caller can see the restore took.
tbls="$(psql -d "$BUILD_DB" -tAc \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';")"
log "restore complete: '${BUILD_DB}' has ${tbls} public table(s)."
log "connection: postgresql://localhost:${PGPORT}/${BUILD_DB}?host=${PGHOST}"
