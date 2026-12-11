#!/usr/bin/env bash
#
# fetch-dump.sh — fetch the latest pg_dump from ratemylandlord-data, verify its
# SHA256 against the published checksum, promote it into the local dump store,
# and prune to the retention count. (OPERATION BROADWAY tier 1.b)
#
# Source of truth: ratemylandlord-data's phase-8 dump-serving endpoint, reached
# over Tailscale. The default URL is the one documented in the data spec.
#
# Failure modes (per spec § 1.b):
#   - dump/endpoint unavailable  -> BLOCKED message naming the data spec, exit 1.
#   - SHA256 mismatch            -> abort, exit 1, NOTHING promoted.
#   - dump older than 48h        -> warning, but proceed.
#
# Offline testing: set DUMP_SOURCE to a local path or file:// URL pointing at a
# .dump file. Its checksum is read from a sibling "<file>.sha256" if present,
# otherwise computed on the fly (so the verify path is still exercised). Set
# DUMP_SOURCE_SHA256 to inject an *expected* checksum (used to prove mismatch
# aborts).
#
# Config knobs (env vars, with spec defaults):
#   DATA_HOST            Tailscale host of ratemylandlord-data
#                        (default: ratemylandlord-data.tailnet)
#   DUMP_URL             full URL of the latest dump
#                        (default: https://${DATA_HOST}/dumps/latest)
#   CHECKSUM_URL         URL of the published SHA256 sidecar
#                        (default: ${DUMP_URL}.sha256)
#   DUMP_SOURCE          local-file / file:// override (offline mode)
#   DUMP_SOURCE_SHA256   expected checksum override (offline mode, optional)
#   DUMP_DIR             local dump store (default: <repo>/dumps)
#   RETENTION_COUNT      dumps to keep (default: 3)
#   STALE_HOURS          age (hours) past which we warn (default: 48)
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

DATA_HOST="${DATA_HOST:-ratemylandlord-data.tailnet}"
DUMP_URL="${DUMP_URL:-https://${DATA_HOST}/dumps/latest}"
CHECKSUM_URL="${CHECKSUM_URL:-${DUMP_URL}.sha256}"
DUMP_DIR="${DUMP_DIR:-${REPO_ROOT}/dumps}"
RETENTION_COUNT="${RETENTION_COUNT:-3}"
STALE_HOURS="${STALE_HOURS:-48}"

log()  { printf '[fetch-dump] %s\n' "$*" >&2; }
warn() { printf '[fetch-dump] WARNING: %s\n' "$*" >&2; }
err()  { printf '[fetch-dump] ERROR: %s\n' "$*" >&2; }

# BLOCKED message — emitted when the dump/endpoint is unavailable. Named so a
# Telegram-bridge watcher can forward it to the operator. Names the data spec
# explicitly per § 1.b.
blocked() {
  cat >&2 <<EOF
[fetch-dump] BLOCKED: latest dump is unavailable.
[fetch-dump]   Source: ${DUMP_SOURCE:-$DUMP_URL}
[fetch-dump]   Cause:  $1
[fetch-dump]   The ratemylandlord-data phase-8 dump-serving endpoint (see the
[fetch-dump]   ratemylandlord-data spec) is unreachable or has not yet been
[fetch-dump]   built. The web build cannot proceed without a verified dump.
[fetch-dump]   TELEGRAM-BRIDGE: notify operator — BROADWAY 1.b fetch-dump BLOCKED.
EOF
  exit 1
}

# Strip an optional file:// prefix, yielding a filesystem path.
strip_file_scheme() {
  case "$1" in
    file://*) printf '%s' "${1#file://}" ;;
    *)        printf '%s' "$1" ;;
  esac
}

# Echo the epoch-seconds last-modified time of the dump source, or empty if
# unknown. Local source -> file mtime. Remote -> HTTP Last-Modified header.
source_mtime_epoch() {
  if [ -n "${DUMP_SOURCE:-}" ]; then
    local path
    path="$(strip_file_scheme "$DUMP_SOURCE")"
    [ -f "$path" ] && stat -c %Y "$path" 2>/dev/null || true
    return 0
  fi
  # Remote: parse Last-Modified from headers. Best-effort; absence is non-fatal.
  local lm
  lm="$(curl -fsSL -I "$DUMP_URL" 2>/dev/null \
        | tr -d '\r' \
        | awk -F': ' 'tolower($1)=="last-modified"{print $2}' \
        | tail -n1)" || return 0
  [ -n "$lm" ] && date -d "$lm" +%s 2>/dev/null || true
}

# Warn (but do not fail) if the dump is older than STALE_HOURS.
check_staleness() {
  local mtime now age_h
  mtime="$(source_mtime_epoch)" || mtime=""
  if [ -z "$mtime" ]; then
    warn "could not determine dump age (no mtime/Last-Modified); proceeding."
    return 0
  fi
  now="$(date +%s)"
  age_h=$(( (now - mtime) / 3600 ))
  if [ "$age_h" -ge "$STALE_HOURS" ]; then
    warn "dump is ${age_h}h old (>= ${STALE_HOURS}h threshold) — proceeding anyway."
  else
    log "dump age ${age_h}h (within ${STALE_HOURS}h freshness window)."
  fi
}

# Fetch the dump bytes into $1 and the *expected* checksum into stdout.
fetch_payload() {
  local out="$1"
  if [ -n "${DUMP_SOURCE:-}" ]; then
    local path
    path="$(strip_file_scheme "$DUMP_SOURCE")"
    [ -f "$path" ] || blocked "DUMP_SOURCE not found: ${path}"
    cp -- "$path" "$out"
    # Expected checksum: explicit override > sidecar > computed-from-source.
    if [ -n "${DUMP_SOURCE_SHA256:-}" ]; then
      printf '%s' "$DUMP_SOURCE_SHA256"
    elif [ -f "${path}.sha256" ]; then
      awk '{print $1; exit}' "${path}.sha256"
    else
      warn "no published checksum for DUMP_SOURCE; computing from source bytes." >&2
      sha256sum "$path" | awk '{print $1}'
    fi
    return 0
  fi

  # Remote fetch over Tailscale.
  log "fetching dump: ${DUMP_URL}"
  curl -fsSL --connect-timeout 15 -o "$out" "$DUMP_URL" \
    || blocked "curl failed for ${DUMP_URL} (endpoint down / not built / unreachable)"
  log "fetching checksum: ${CHECKSUM_URL}"
  local pub
  pub="$(curl -fsSL --connect-timeout 15 "$CHECKSUM_URL" 2>/dev/null | awk '{print $1; exit}')" \
    || blocked "could not fetch published checksum ${CHECKSUM_URL}"
  [ -n "$pub" ] || blocked "published checksum at ${CHECKSUM_URL} is empty"
  printf '%s' "$pub"
}

main() {
  mkdir -p "$DUMP_DIR"

  local tmp expected actual
  tmp="$(mktemp "${DUMP_DIR}/.incoming.XXXXXX.dump")"
  # shellcheck disable=SC2064
  trap "rm -f '$tmp'" EXIT

  expected="$(fetch_payload "$tmp")"
  expected="$(printf '%s' "$expected" | tr 'A-F' 'a-f' | tr -d '[:space:]')"
  actual="$(sha256sum "$tmp" | awk '{print $1}')"

  log "expected sha256: ${expected}"
  log "actual   sha256: ${actual}"
  if [ "$expected" != "$actual" ]; then
    err "SHA256 mismatch — dump is corrupt or tampered. ABORTING; nothing promoted."
    exit 1
  fi
  log "checksum OK."

  check_staleness

  # Promote: timestamped name + checksum sidecar + 'latest' symlink. The
  # promotion is the LAST step, so a mismatch above never leaves a usable dump.
  local stamp dest
  stamp="$(date +%Y%m%dT%H%M%SZ)"
  dest="${DUMP_DIR}/rml-${stamp}.dump"
  mv -- "$tmp" "$dest"
  trap - EXIT
  printf '%s  %s\n' "$actual" "$(basename "$dest")" > "${dest}.sha256"
  ln -sfn "$(basename "$dest")" "${DUMP_DIR}/latest.dump"
  log "promoted: ${dest}"
  log "latest -> $(basename "$dest")"

  # Retention: keep the newest RETENTION_COUNT dumps, prune older.
  RETENTION_COUNT="$RETENTION_COUNT" DUMP_DIR="$DUMP_DIR" \
    "${SCRIPT_DIR}/prune-dumps.sh"

  log "done."
}

main "$@"
