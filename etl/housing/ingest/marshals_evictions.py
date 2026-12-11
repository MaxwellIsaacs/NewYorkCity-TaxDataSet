"""Custom loader for Marshals Evictions (Socrata 6z8x-wfk4).

The dataset is tenant-redacted at source and is keyed by court index /
docket number, with an eviction ADDRESS but (for our purposes) no trusted
BBL. We geocode the eviction address through the local 2.c Geosupport HTTP
service at ingest time, storing the resulting ``bbl`` (nullable) and
``geocode_confidence`` on each row.

Table ownership: this module owns ``public.marshals_evictions`` end to end.
It is recreated on every load (all-text raw mirror) plus the two added
columns ``bbl char(10)`` and ``geocode_confidence text``. Migration 3e02
adds the executed_date / bbl indexes; because this loader DROPs and
recreates the table, the fact projection re-creates those indexes after each
load (db/facts/marshals_evictions.sql).

Geocoding is batched politely (sequential GETs against the local service,
which is fast) and CACHED on the normalized address key so the many repeat
addresses in the dataset are geocoded once. Failures (404 / service down)
degrade gracefully: the row loads with NULL bbl and a confidence sentinel,
and the gap is counted and logged loudly.

Contract entrypoint (called by ingest.loaders.load_custom):
    load(settings, conn, entry, root_dir) -> None
"""

from __future__ import annotations

import logging
from typing import Any

import requests
from psycopg import sql as pgsql

log = logging.getLogger(__name__)

SOCRATA_RESOURCE_URL = "https://data.cityofnewyork.us/resource/{id}.json"
SOCRATA_PAGE_SIZE = 50_000
SOCRATA_TIMEOUT = 300
GEOCODE_TIMEOUT = 10

TABLE = "marshals_evictions"

# Raw (all-text) columns mirrored from the Socrata resource, in a stable
# order. Anything upstream adds beyond this is ignored (the raw mirror is
# intentionally a fixed projection so the fact SQL and indexes are stable).
RAW_COLUMNS = [
    "court_index_number",
    "docket_number",
    "eviction_address",
    "eviction_apt_num",
    "executed_date",
    "marshal_first_name",
    "marshal_last_name",
    "residential_commercial_ind",
    "borough",
    "eviction_zip",
    "ejectment",
    "eviction_possession",
    "community_board",
    "council_district",
    "census_tract",
    "nta",
]

# Added columns: our geocode result. NOT the upstream bbl — we geocode the
# address ourselves so coverage/quality is ours to measure.
ADDED_COLUMNS = ["bbl", "geocode_confidence"]
ALL_COLUMNS = RAW_COLUMNS + ADDED_COLUMNS

# geocode_confidence sentinels for the non-success paths (distinct from the
# service's high/medium/low so the gap is visible and queryable).
CONF_NOT_FOUND = "geocode_not_found"   # service returned 404
CONF_UNAVAILABLE = "geocode_unavailable"  # service down / errored


def load(settings, conn, entry: dict[str, Any], root_dir) -> None:
    socrata_id = entry["socrata_id"]
    geocoder_url = settings.geocoder_url.rstrip("/")

    session = requests.Session()
    if settings.socrata_app_token:
        session.headers["X-App-Token"] = settings.socrata_app_token

    page_limit = int((entry.get("_options") or {}).get("limit") or 0) or None

    _recreate_table(conn)

    cache: dict[str, tuple[str | None, str]] = {}
    stats = {"rows": 0, "geocoded": 0, "not_found": 0, "unavailable": 0}

    offset = 0
    while True:
        params: dict[str, str] = {
            "$order": "executed_date",
            "$limit": str(SOCRATA_PAGE_SIZE if page_limit is None else min(page_limit, SOCRATA_PAGE_SIZE)),
            "$offset": str(offset),
        }
        resp = session.get(
            SOCRATA_RESOURCE_URL.format(id=socrata_id),
            params=params,
            timeout=SOCRATA_TIMEOUT,
        )
        resp.raise_for_status()
        page = resp.json()
        if not page:
            break

        out_rows = [_build_row(r, session, geocoder_url, cache, stats) for r in page]
        _copy_rows(conn, out_rows)
        stats["rows"] += len(page)
        log.info(
            "marshals_evictions: %d rows loaded (geocoded %d, not_found %d, "
            "unavailable %d, cache size %d)",
            stats["rows"], stats["geocoded"], stats["not_found"],
            stats["unavailable"], len(cache),
        )

        if page_limit is not None and stats["rows"] >= page_limit:
            break
        if len(page) < SOCRATA_PAGE_SIZE:
            break
        offset += SOCRATA_PAGE_SIZE

    conn.commit()

    total = stats["rows"]
    pct = (stats["geocoded"] / total * 100.0) if total else 0.0
    log.info(
        "marshals_evictions DONE: %d rows, geocoded BBL coverage %.1f%% "
        "(%d geocoded / %d not_found / %d unavailable)",
        total, pct, stats["geocoded"], stats["not_found"], stats["unavailable"],
    )
    if stats["unavailable"]:
        log.warning(
            "marshals_evictions: GEOCODER GAP — %d rows loaded with NULL bbl "
            "because the geocoder service was unavailable; re-run after the "
            "service is healthy to backfill BBLs.",
            stats["unavailable"],
        )


# --------------------------------------------------------------------------
# Geocoding


def geocode_address(
    session: requests.Session,
    geocoder_url: str,
    address: str | None,
    borough: str | None,
    zip_code: str | None,
    cache: dict[str, tuple[str | None, str]],
) -> tuple[str | None, str]:
    """Geocode one eviction address -> (bbl|None, confidence).

    Cached on the (address, borough, zip) key so the many repeat addresses
    geocode once. Returns a sentinel confidence on 404 / service-down so the
    gap is visible; never raises (the whole ingest must not stall on the
    geocoder).
    """
    if not address or not address.strip():
        return None, CONF_NOT_FOUND

    # Compose a borough/ZIP hint so borough-less Geosupport scans don't go
    # ambiguous (the dataset always carries a borough).
    query = address.strip()
    if borough and borough.strip():
        query = f"{query}, {borough.strip()}"
    elif zip_code and zip_code.strip():
        query = f"{query} {zip_code.strip()}"

    key = query.upper()
    if key in cache:
        return cache[key]

    try:
        resp = session.get(
            f"{geocoder_url}/geocode",
            params={"address": query},
            timeout=GEOCODE_TIMEOUT,
        )
    except requests.RequestException as exc:
        log.warning("geocode service unavailable for %r: %s", query, exc)
        result: tuple[str | None, str] = (None, CONF_UNAVAILABLE)
        # Do NOT cache service-down outcomes — a later row may succeed once
        # the service recovers mid-run.
        return result

    if resp.status_code == 404:
        result = (None, CONF_NOT_FOUND)
    elif resp.status_code == 200:
        body = resp.json()
        result = (body.get("bbl"), body.get("confidence") or "high")
    else:
        log.warning("geocode unexpected %d for %r", resp.status_code, query)
        result = (None, CONF_UNAVAILABLE)
        return result  # also not cached

    cache[key] = result
    return result


def _build_row(
    rec: dict[str, Any],
    session: requests.Session,
    geocoder_url: str,
    cache: dict[str, tuple[str | None, str]],
    stats: dict[str, int],
) -> list[Any]:
    bbl, conf = geocode_address(
        session,
        geocoder_url,
        rec.get("eviction_address"),
        rec.get("borough"),
        rec.get("eviction_zip"),
        cache,
    )
    if bbl:
        stats["geocoded"] += 1
    elif conf == CONF_UNAVAILABLE:
        stats["unavailable"] += 1
    else:
        stats["not_found"] += 1

    row = [rec.get(c) for c in RAW_COLUMNS]
    row.append(bbl)
    row.append(conf)
    return row


# --------------------------------------------------------------------------
# Table I/O


def _recreate_table(conn) -> None:
    ident = pgsql.Identifier(TABLE)
    raw_cols = pgsql.SQL(", ").join(
        pgsql.SQL("{} text").format(pgsql.Identifier(c)) for c in RAW_COLUMNS
    )
    conn.execute(pgsql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(ident))
    conn.execute(
        pgsql.SQL(
            "CREATE TABLE {} ({}, bbl char(10), geocode_confidence text)"
        ).format(ident, raw_cols)
    )
    conn.commit()


def _copy_rows(conn, rows: list[list[Any]]) -> None:
    if not rows:
        return
    stmt = pgsql.SQL("COPY {} ({}) FROM STDIN").format(
        pgsql.Identifier(TABLE),
        pgsql.SQL(", ").join(pgsql.Identifier(c) for c in ALL_COLUMNS),
    )
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row(row)
