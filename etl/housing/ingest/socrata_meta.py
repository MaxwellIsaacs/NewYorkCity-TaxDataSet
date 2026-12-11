"""Socrata views-API metadata probe.

For each registry entry with a ``socrata_id`` we GET
``https://data.cityofnewyork.us/api/views/<id>.json`` and record
``rowsUpdatedAt`` / ``viewLastModified`` into ``app.dataset_freshness``
(upsert by slug, bumping ``checked_at``).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any

import requests

from ingest import db

VIEWS_URL = "https://data.cityofnewyork.us/api/views/{id}.json"
TIMEOUT = 30


@dataclass
class Freshness:
    socrata_id: str | None
    rows_updated_at: datetime.datetime | None = None
    view_last_modified: datetime.datetime | None = None
    error: str | None = None


def _ts(epoch: Any) -> datetime.datetime | None:
    if epoch is None:
        return None
    return datetime.datetime.fromtimestamp(int(epoch), tz=datetime.timezone.utc)


def fetch_view_metadata(socrata_id: str, app_token: str | None = None) -> Freshness:
    """Fetch upstream freshness for one Socrata 4x4 id. Never raises."""
    headers = {}
    if app_token:
        headers["X-App-Token"] = app_token
    try:
        resp = requests.get(
            VIEWS_URL.format(id=socrata_id), headers=headers, timeout=TIMEOUT
        )
        payload = resp.json()
    except requests.RequestException as exc:
        return Freshness(socrata_id, error=f"request failed: {exc}")
    except ValueError as exc:
        return Freshness(socrata_id, error=f"bad JSON from views API: {exc}")

    if isinstance(payload, dict) and payload.get("error"):
        return Freshness(
            socrata_id,
            error=f"views API error: {payload.get('code') or payload.get('message')}",
        )
    if resp.status_code != 200:
        return Freshness(socrata_id, error=f"HTTP {resp.status_code}")

    return Freshness(
        socrata_id,
        rows_updated_at=_ts(payload.get("rowsUpdatedAt")),
        view_last_modified=_ts(payload.get("viewLastModified")),
    )


def probe_entry(entry: dict, app_token: str | None = None) -> Freshness:
    """Freshness for a registry entry; non-Socrata sources get a stub."""
    socrata_id = entry.get("socrata_id")
    if not socrata_id:
        return Freshness(None, error=f"non-Socrata source: {entry.get('source')}")
    return fetch_view_metadata(socrata_id, app_token)


def record_freshness(
    conn,
    slug: str,
    fresh: Freshness,
    last_ingest_at: datetime.datetime | None = None,
) -> None:
    """Persist a probe result for ``slug`` into app.dataset_freshness."""
    db.upsert_freshness(
        conn,
        slug,
        socrata_id=fresh.socrata_id,
        rows_updated_at=fresh.rows_updated_at,
        view_last_modified=fresh.view_last_modified,
        last_ingest_at=last_ingest_at,
    )
