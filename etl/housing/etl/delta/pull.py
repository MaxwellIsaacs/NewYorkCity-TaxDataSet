"""Nightly Socrata delta pull for HPD datasets.

Pulls changed rows from NYC Open Data (SODA API), upserts them into the raw
tables, re-projects only the touched rows into ``app.fact`` via the repo's
``db/facts/*.sql`` projections, and stamps ``app.dataset_freshness``.

Datasets covered (the ones that power user-facing counts):

* hpd_violations   (wvxf-dwi5) — delta by currentstatusdate/approveddate
  watermark (catches both new violations and open->close transitions).
* hpd_registrations (tesw-yqqr) — full re-pull (203K rows), upsert.
* hpd_contacts      (feu5-w2e2) — full re-pull (782K rows), upsert; the
  locally-computed ``portfolio_id`` column is preserved (never overwritten).

ACRIS is deliberately NOT here — it updates weekly and needs its own pass.

Run: ``python -m etl.delta.pull`` (DATABASE_URL env, defaults to local rml).
"""
from __future__ import annotations

import json
import logging
import os
import sys
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import psycopg

log = logging.getLogger("etl.delta.pull")

DSN = os.environ.get("DATABASE_URL", "postgresql://max@localhost:5471/rml")
SODA = "https://data.cityofnewyork.us/resource/{sid}.json"
PAGE = 50_000
FACTS_DIR = Path(__file__).resolve().parents[2] / "db" / "facts"

# Watermark safety margin: re-pull this many days before the newest
# currentstatusdate we already have, so late-arriving edits are not missed.
VIOL_LOOKBACK_DAYS = 7


def _fetch(sid: str, where: str | None) -> list[dict]:
    """Page through a SODA dataset, keyset-ordered by :id."""
    rows: list[dict] = []
    last_id = None
    while True:
        clauses = [where] if where else []
        if last_id is not None:
            clauses.append(f":id > '{last_id}'")
        params = {"$order": ":id", "$limit": str(PAGE), "$select": "*,:id"}
        if clauses:
            params["$where"] = " AND ".join(f"({c})" for c in clauses)
        url = SODA.format(sid=sid) + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as resp:
            batch = json.load(resp)
        if not batch:
            return rows
        rows.extend(batch)
        last_id = batch[-1][":id"]
        log.info("  fetched %d rows (total %d)", len(batch), len(rows))
        if len(batch) < PAGE:
            return rows


def _upsert_jsonb(cur, rows: list[dict], *, table: str, coldefs: str,
                  cols: list[str], key: str, skip_update: tuple[str, ...] = (),
                  rename: dict[str, str] | None = None) -> None:
    """Upsert API rows into ``table`` via jsonb_to_recordset (PG does casts)."""
    if rename:
        rows = [{rename.get(k, k): v for k, v in r.items()} for r in rows]
    # The source can repeat a key within one feed; Postgres refuses to upsert the
    # same key twice in one statement. Keep the last occurrence (newest in feed order).
    rows = list({r[key]: r for r in rows if r.get(key) is not None}.values())
    collist = ", ".join(cols)
    sets = ", ".join(
        f"{c} = EXCLUDED.{c}" for c in cols if c != key and c not in skip_update
    )
    sql = (
        f"INSERT INTO {table} ({collist}) "
        f"SELECT {collist} FROM jsonb_to_recordset(%s::jsonb) AS r({coldefs}) "
        f"WHERE r.{key} IS NOT NULL "
        f"ON CONFLICT ({key}) DO UPDATE SET {sets}"
    )
    for i in range(0, len(rows), 20_000):
        cur.execute(sql, (json.dumps(rows[i:i + 20_000]),))


def _stamp(cur, slug: str, sid: str) -> None:
    cur.execute(
        """
        INSERT INTO app.dataset_freshness (dataset_slug, socrata_id, last_ingest_at, checked_at)
        VALUES (%s, %s, now(), now())
        ON CONFLICT (dataset_slug) DO UPDATE
            SET socrata_id = EXCLUDED.socrata_id,
                last_ingest_at = now(), checked_at = now()
        """,
        (slug, sid),
    )


VIOL_COLDEFS = """
    violationid integer, buildingid integer, registrationid integer,
    boroid char(1), borough text, housenumber text, lowhousenumber text,
    highhousenumber text, streetname text, streetcode text, postcode char(5),
    apartment text, story text, block integer, lot integer, "class" char(1),
    inspectiondate date, approveddate date, originalcertifybydate date,
    originalcorrectbydate date, newcertifybydate date, newcorrectbydate date,
    certifieddate date, ordernumber text, novid integer, novdescription text,
    novissueddate date, currentstatusid smallint, currentstatus text,
    currentstatusdate date, novtype text, violationstatus text,
    latitude numeric, longitude numeric, communityboard text,
    councildistrict smallint, censustract text, bin char(7), bbl char(10),
    nta text, rentimpairing boolean
""".strip()
VIOL_COLS = [c.strip().split()[0] for c in VIOL_COLDEFS.replace("\n", " ").split(",")]

REG_COLDEFS = """
    registrationid integer, buildingid integer, boroid smallint, boro text,
    housenumber text, lowhousenumber text, highhousenumber text,
    streetname text, streetcode integer, zip text, block integer,
    lot smallint, bin text, communityboard smallint,
    lastregistrationdate date, registrationenddate date
""".strip()
REG_COLS = [c.strip().split()[0] for c in REG_COLDEFS.replace("\n", " ").split(",")]

CONTACT_COLDEFS = """
    registrationcontactid integer, registrationid integer, type text,
    contactdescription text, corporationname text, title text,
    firstname text, middleinitial text, lastname text,
    businesshousenumber text, businessstreetname text, businessapartment text,
    businesscity text, businessstate text, businesszip text
""".strip()
CONTACT_COLS = [c.strip().split()[0] for c in CONTACT_COLDEFS.replace("\n", " ").split(",")]


def _normalize_bool(rows: list[dict], field: str) -> None:
    for r in rows:
        v = r.get(field)
        if isinstance(v, str):
            r[field] = v.strip().upper() in ("YES", "TRUE", "Y", "1")


def pull_violations(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("SELECT max(currentstatusdate) FROM public.hpd_violations WHERE currentstatusdate <= current_date")
        (wm,) = cur.fetchone()
    wm = (wm or date(1900, 1, 1)) - timedelta(days=VIOL_LOOKBACK_DAYS)
    where = (
        f"currentstatusdate >= '{wm.isoformat()}' "
        f"OR approveddate >= '{wm.isoformat()}'"
    )
    log.info("hpd_violations: pulling since %s", wm)
    rows = _fetch("wvxf-dwi5", where)
    log.info("hpd_violations: %d changed rows", len(rows))
    if not rows:
        return
    _normalize_bool(rows, "rentimpairing")
    with conn.cursor() as cur:
        _upsert_jsonb(
            cur, rows, table="public.hpd_violations", coldefs=VIOL_COLDEFS,
            cols=VIOL_COLS, key="violationid",
            rename={"boro": "borough", "zip": "postcode"},
        )
        # Re-project ONLY the touched rows into app.fact using the repo's
        # canonical projection, restricted to the pulled violationids.
        ids = [int(r["violationid"]) for r in rows if r.get("violationid")]
        cur.execute(
            "CREATE TEMP TABLE IF NOT EXISTS delta_viol (violationid integer PRIMARY KEY) ON COMMIT DROP"
        )
        with cur.copy("COPY delta_viol (violationid) FROM STDIN") as cp:
            for i in ids:
                cp.write_row((i,))
        proj = (FACTS_DIR / "hpd_violations.sql").read_text()
        needle = "WHERE v.violationid IS NOT NULL"
        assert needle in proj, "facts/hpd_violations.sql projection changed; update etl.delta.pull"
        cur.execute(proj.replace(
            needle,
            "WHERE v.violationid IN (SELECT violationid FROM delta_viol)",
        ))
        _stamp(cur, "hpd_violations", "wvxf-dwi5")
    conn.commit()


def pull_registrations(conn) -> None:
    log.info("hpd_registrations: full re-pull")
    rows = _fetch("tesw-yqqr", None)
    log.info("hpd_registrations: %d rows", len(rows))
    if not rows:
        return
    with conn.cursor() as cur:
        _upsert_jsonb(
            cur, rows, table="public.hpd_registrations", coldefs=REG_COLDEFS,
            cols=REG_COLS, key="registrationid",
        )
        cur.execute((FACTS_DIR / "hpd_registrations.sql").read_text())
        _stamp(cur, "hpd_registrations", "tesw-yqqr")
    conn.commit()


def pull_contacts(conn) -> None:
    log.info("hpd_contacts: full re-pull")
    rows = _fetch("feu5-w2e2", None)
    log.info("hpd_contacts: %d rows", len(rows))
    if not rows:
        return
    with conn.cursor() as cur:
        # portfolio_id is computed locally by the portfolio graph — never touch it.
        _upsert_jsonb(
            cur, rows, table="public.hpd_contacts", coldefs=CONTACT_COLDEFS,
            cols=CONTACT_COLS, key="registrationcontactid",
        )
        cur.execute((FACTS_DIR / "hpd_contacts.sql").read_text())
        _stamp(cur, "hpd_contacts", "feu5-w2e2")
    conn.commit()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    with psycopg.connect(DSN) as conn:
        pull_violations(conn)
        pull_registrations(conn)
        pull_contacts(conn)
    log.info("delta pull complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
