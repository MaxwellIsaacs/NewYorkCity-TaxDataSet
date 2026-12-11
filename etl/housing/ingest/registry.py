"""Load and validate the canonical dataset registry (``ingest/datasets.yml``).

The registry is written once by task 2.a and only read afterwards. Each
entry is a plain dict; see the header comment in ``datasets.yml`` for the
key schema.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REGISTRY_PATH = Path(__file__).resolve().parent / "datasets.yml"

VALID_LOADERS = {"nycdb", "socrata_direct", "custom"}
VALID_CADENCES = {"daily", "weekly", "monthly"}

#: Keys every entry must carry (socrata_id/source are checked separately).
REQUIRED_KEYS = ("slug", "name", "loader", "refresh_cadence", "caveats")


class RegistryError(ValueError):
    """The registry file is malformed."""


def load_registry(path: Path | str = REGISTRY_PATH) -> list[dict[str, Any]]:
    """Parse and validate datasets.yml, returning entries in file order."""
    with open(path, encoding="utf-8") as f:
        doc = yaml.safe_load(f)

    entries = doc.get("datasets") if isinstance(doc, dict) else None
    if not isinstance(entries, list) or not entries:
        raise RegistryError("datasets.yml must contain a non-empty 'datasets' list")

    seen: set[str] = set()
    for entry in entries:
        _validate_entry(entry)
        slug = entry["slug"]
        if slug in seen:
            raise RegistryError(f"duplicate slug in datasets.yml: {slug}")
        seen.add(slug)
        # Normalized defaults.
        entry.setdefault("socrata_id", None)
        entry.setdefault("source", None)
        entry.setdefault("nycdb_table", None)
        entry.setdefault("socrata_where", None)
        entry.setdefault("verify_id_at_ingest", False)
        if entry["loader"] == "nycdb":
            entry.setdefault("nycdb_dataset", slug)
    return entries


def _validate_entry(entry: Any) -> None:
    if not isinstance(entry, dict):
        raise RegistryError(f"dataset entry is not a mapping: {entry!r}")
    missing = [k for k in REQUIRED_KEYS if not entry.get(k)]
    if missing:
        raise RegistryError(f"entry {entry.get('slug', entry)!r} missing keys: {missing}")
    slug = entry["slug"]
    if entry["loader"] not in VALID_LOADERS:
        raise RegistryError(f"{slug}: invalid loader {entry['loader']!r}")
    if entry["refresh_cadence"] not in VALID_CADENCES:
        raise RegistryError(f"{slug}: invalid refresh_cadence {entry['refresh_cadence']!r}")
    if not entry.get("socrata_id") and not entry.get("source"):
        raise RegistryError(f"{slug}: needs socrata_id or source")
    if entry["loader"] == "nycdb" and not entry.get("nycdb_table"):
        raise RegistryError(f"{slug}: loader=nycdb requires nycdb_table")
    if entry["loader"] == "socrata_direct" and not entry.get("nycdb_table"):
        raise RegistryError(f"{slug}: loader=socrata_direct requires nycdb_table")


def by_slug(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {e["slug"]: e for e in entries}
