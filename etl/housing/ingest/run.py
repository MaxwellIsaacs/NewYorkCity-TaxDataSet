"""Single ingest entrypoint: ``python -m ingest.run`` (== ``just ingest``).

Usage:
    python -m ingest.run --dry-run             # enumerate + upstream freshness
    python -m ingest.run --dataset <slug>      # load one dataset
    python -m ingest.run --all                 # load all, datasets.yml order

Per dataset: rowcount before -> loader (nycdb | socrata_direct | custom)
-> rowcount after -> app.ingest_log row; then ``db/facts/<slug>.sql`` is
executed if present, and ``app.dataset_freshness`` is updated.
"""

from __future__ import annotations

import argparse
import datetime
import logging
import sys
from pathlib import Path
from typing import Any

from common.settings import Settings
from ingest import db, loaders, socrata_meta
from ingest.registry import REGISTRY_PATH, by_slug, load_registry

log = logging.getLogger("ingest.run")

REPO_ROOT = Path(__file__).resolve().parents[1]
FACTS_DIR = REPO_ROOT / "db" / "facts"
DEFAULT_ROOT_DIR = REPO_ROOT / "data"


class Blocked(RuntimeError):
    """A verify_id_at_ingest probe failed; the dataset must not load."""


# --------------------------------------------------------------------------
# CLI plumbing


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m ingest.run", description=__doc__.split("\n")[0]
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="enumerate every dataset with current upstream freshness; no loading",
    )
    mode.add_argument("--dataset", metavar="SLUG", help="load a single dataset")
    mode.add_argument(
        "--all", action="store_true", help="load every dataset in datasets.yml order"
    )
    parser.add_argument(
        "--root-dir",
        type=Path,
        default=DEFAULT_ROOT_DIR,
        help=f"download directory for raw files (default: {DEFAULT_ROOT_DIR})",
    )
    return parser.parse_args(argv)


def resolve_datasets(args: argparse.Namespace, registry: list[dict]) -> list[dict]:
    """Map CLI mode to the registry entries to operate on, in file order."""
    if args.dataset:
        index = by_slug(registry)
        if args.dataset not in index:
            known = ", ".join(sorted(index))
            raise SystemExit(f"unknown dataset {args.dataset!r}; known slugs: {known}")
        return [index[args.dataset]]
    return list(registry)


# --------------------------------------------------------------------------
# Dry run


def build_dry_run_rows(
    registry: list[dict], app_token: str | None = None
) -> list[dict[str, Any]]:
    """Probe upstream freshness for every dataset (network)."""
    rows = []
    for entry in registry:
        fresh = socrata_meta.probe_entry(entry, app_token)
        note = fresh.error or ""
        if entry["loader"] == "custom" and not _custom_module_exists(entry["slug"]):
            note = (note + "; " if note else "") + "custom loader pending (phase 3)"
        rows.append(
            {
                "slug": entry["slug"],
                "loader": entry["loader"],
                "source": entry.get("socrata_id") or entry.get("source") or "-",
                "rows_updated_at": _fmt_ts(fresh.rows_updated_at),
                "view_last_modified": _fmt_ts(fresh.view_last_modified),
                "note": note,
                "_freshness": fresh,
            }
        )
    return rows


def format_dry_run_table(rows: list[dict[str, Any]]) -> str:
    headers = ["slug", "loader", "source", "rows_updated_at", "view_last_modified", "note"]
    table = [headers] + [[str(r[h]) for h in headers] for r in rows]
    widths = [max(len(line[i]) for line in table) for i in range(len(headers))]
    lines = ["  ".join(cell.ljust(w) for cell, w in zip(line, widths)).rstrip() for line in table]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def run_dry_run(settings: Settings, registry: list[dict]) -> int:
    rows = build_dry_run_rows(registry, settings.socrata_app_token)
    print(format_dry_run_table(rows))
    # Best-effort persistence of the probe; a dry run must not require a DB.
    try:
        with db.connect(settings.database_url) as conn:
            db.ensure_app_tables(conn)
            for row in rows:
                socrata_meta.record_freshness(conn, row["slug"], row["_freshness"])
    except Exception as exc:  # noqa: BLE001 - degrade, don't fail the dry run
        print(f"warning: could not persist freshness to the database: {exc}", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------
# Loading


def load_one(
    settings: Settings,
    conn,
    entry: dict,
    *,
    root_dir: Path,
    loaded_nycdb: set[str],
) -> str:
    """Load one dataset; returns final ingest_log status."""
    slug = entry["slug"]
    table = entry.get("nycdb_table")

    rows_before = db.table_rowcount(conn, table)
    log_id = db.start_ingest_log(conn, slug, rows_before)
    log.info("[%s] loading (rows before: %s)", slug, rows_before)

    try:
        if entry.get("verify_id_at_ingest"):
            _verify_socrata_id(entry, settings.socrata_app_token)

        loader = entry["loader"]
        if loader == "nycdb":
            nycdb_dataset = entry.get("nycdb_dataset") or slug
            if nycdb_dataset in loaded_nycdb:
                log.info(
                    "[%s] nycdb dataset %r already loaded this run; reusing",
                    slug,
                    nycdb_dataset,
                )
            else:
                loaders.load_nycdb(entry, settings.database_url, root_dir)
                loaded_nycdb.add(nycdb_dataset)
        elif loader == "socrata_direct":
            loaders.load_socrata_direct(conn, entry, settings.socrata_app_token)
        elif loader == "custom":
            loaders.load_custom(settings, conn, entry, root_dir)
        else:  # unreachable: registry validation rejects unknown loaders
            raise ValueError(f"unknown loader {loader!r}")
    except loaders.LoaderUnavailable as exc:
        db.finish_ingest_log(conn, log_id, status="failure", error=str(exc))
        log.warning("[%s] %s", slug, exc)
        return "unavailable"
    except Exception as exc:  # noqa: BLE001 - recorded, then re-raised to caller
        conn.rollback()
        db.finish_ingest_log(conn, log_id, status="failure", error=f"{type(exc).__name__}: {exc}")
        log.error("[%s] failed: %s", slug, exc)
        return "failure"

    rows_after = db.table_rowcount(conn, table)
    db.finish_ingest_log(conn, log_id, status="success", rows_after=rows_after)
    _run_fact_projection(conn, slug)
    fresh = socrata_meta.probe_entry(entry, settings.socrata_app_token)
    socrata_meta.record_freshness(
        conn, slug, fresh, last_ingest_at=datetime.datetime.now(datetime.timezone.utc)
    )
    log.info("[%s] success (rows after: %s)", slug, rows_after)
    return "success"


def _verify_socrata_id(entry: dict, app_token: str | None) -> None:
    fresh = socrata_meta.probe_entry(entry, app_token)
    if fresh.error:
        raise Blocked(
            f"BLOCKED: verify_id_at_ingest failed for {entry['slug']} "
            f"({entry.get('socrata_id')}): {fresh.error}"
        )


def _run_fact_projection(conn, slug: str) -> None:
    """Execute db/facts/<slug>.sql (idempotent app.fact upsert) if present."""
    sql_path = FACTS_DIR / f"{slug}.sql"
    if not sql_path.exists():
        return
    log.info("[%s] running fact projection %s", slug, sql_path)
    conn.execute(sql_path.read_text(encoding="utf-8"))
    conn.commit()


def _custom_module_exists(slug: str) -> bool:
    return (REPO_ROOT / "ingest" / f"{slug}.py").exists()


def _fmt_ts(ts: datetime.datetime | None) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ") if ts else "-"


# --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args(argv)
    settings = Settings()
    registry = load_registry(REGISTRY_PATH)

    if args.dry_run:
        return run_dry_run(settings, registry)

    entries = resolve_datasets(args, registry)
    statuses: dict[str, str] = {}
    loaded_nycdb: set[str] = set()
    with db.connect(settings.database_url) as conn:
        db.ensure_app_tables(conn)
        for entry in entries:
            statuses[entry["slug"]] = load_one(
                settings, conn, entry, root_dir=args.root_dir, loaded_nycdb=loaded_nycdb
            )

    for slug, status in statuses.items():
        print(f"{slug}: {status}")
    return 1 if any(s == "failure" for s in statuses.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
