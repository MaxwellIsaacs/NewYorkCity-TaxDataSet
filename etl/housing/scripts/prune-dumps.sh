#!/usr/bin/env bash
#
# prune-dumps.sh — retention for the local dump store. Keeps the newest
# RETENTION_COUNT dumps (by mtime) and removes older ones together with their
# ".sha256" sidecars. The "latest.dump" symlink is never counted or pruned.
# (OPERATION BROADWAY tier 1.b)
#
# Config knobs (env vars):
#   DUMP_DIR          dump store (default: <repo>/dumps)
#   RETENTION_COUNT   dumps to keep (default: 3)
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

DUMP_DIR="${DUMP_DIR:-${REPO_ROOT}/dumps}"
RETENTION_COUNT="${RETENTION_COUNT:-3}"

log() { printf '[prune-dumps] %s\n' "$*" >&2; }

[ -d "$DUMP_DIR" ] || { log "no dump dir (${DUMP_DIR}); nothing to prune."; exit 0; }

# List regular *.dump files (excluding the 'latest.dump' symlink), newest first,
# as "<mtime> <path>" then strip the mtime. Null-delimited for safe paths.
mapfile -t dumps < <(
  find "$DUMP_DIR" -maxdepth 1 -type f -name '*.dump' -printf '%T@\t%p\n' \
    | sort -rn \
    | cut -f2-
)

total="${#dumps[@]}"
if [ "$total" -le "$RETENTION_COUNT" ]; then
  log "keeping all ${total} dump(s) (retention=${RETENTION_COUNT}); nothing to prune."
  exit 0
fi

log "found ${total} dumps; keeping newest ${RETENTION_COUNT}, pruning the rest."
idx=0
for f in "${dumps[@]}"; do
  if [ "$idx" -lt "$RETENTION_COUNT" ]; then
    log "keep:  $(basename "$f")"
  else
    rm -f -- "$f" "${f}.sha256"
    log "prune: $(basename "$f")"
  fi
  idx=$((idx + 1))
done
