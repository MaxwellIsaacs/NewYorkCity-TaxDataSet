#!/usr/bin/env bash
# Bootstrap the vendored nycdb (vendor/nycdb, a git submodule pinned to a
# release tag) so it is importable inside the nix dev shell WITHOUT editing
# flake.nix.
#
# How it works
# ------------
#   * NOTE: the vendor/nycdb submodule is not part of this repository (no .gitmodules).
#     Add it under etl/housing/vendor/nycdb before running this script.
#   * nycdb's own code is used straight from the submodule checkout:
#     ingest/run.py prepends vendor/nycdb/src to sys.path at startup.
#   * nycdb has three runtime dependencies that the dev-shell python does not
#     ship (tqdm, openpyxl, xlrd). The dev-shell python has no pip, but it can
#     create venvs, so this script builds a throwaway venv just to obtain pip
#     and installs those wheels into vendor/.pydeps (gitignored), which
#     ingest/run.py also prepends to sys.path.
#
# Usage (from the repo root, inside `nix develop`):
#   bash ingest/bootstrap.sh
#
# Idempotent: re-running refreshes vendor/.pydeps in place.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYDEPS_DIR="$REPO_ROOT/vendor/.pydeps"
BOOTSTRAP_VENV="$(mktemp -d)/venv"

if [ ! -f "$REPO_ROOT/vendor/nycdb/src/pyproject.toml" ]; then
    echo "error: vendor/nycdb submodule is not checked out." >&2
    echo "run: git submodule update --init" >&2
    exit 1
fi

echo "==> creating bootstrap venv (for pip only)"
python -m venv "$BOOTSTRAP_VENV"

echo "==> installing nycdb's missing runtime deps into vendor/.pydeps"
"$BOOTSTRAP_VENV/bin/pip" install --quiet --upgrade \
    --target "$PYDEPS_DIR" \
    "tqdm>=4.28.1" "openpyxl>=3.0.9" "xlrd>=2.0.1"

rm -rf "$(dirname "$BOOTSTRAP_VENV")"

echo "==> verifying nycdb imports with the dev-shell python"
PYTHONPATH="$REPO_ROOT/vendor/nycdb/src:$PYDEPS_DIR" \
    python -c "import nycdb; print('nycdb', nycdb.VERSION, 'ok')"

echo "==> bootstrap complete"
