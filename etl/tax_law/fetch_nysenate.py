"""NYS Senate Open Legislation v3 fetcher.

Reads an API key from ``NYSENATE_API_KEY`` or ``~/.config/nyc-civic-data/nysenate.key``
(falling back to ``~/.config/taxred/nysenate.key``). Respects ``robots.txt``,
limits requests to <=1/sec, and logs SHA-256 digests in ``fetch_log`` without
storing the API key.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import urllib.robotparser
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

try:
    from .parse_nysenate import est_tokens, norm, parse_section
except ImportError:
    from parse_nysenate import est_tokens, norm, parse_section

HOST = "https://legislation.nysenate.gov"
USER_AGENT = "nyc-civic-data/1.0 (+https://data.paperroute.nyc)"
KEY_PATHS = (
    Path.home() / ".config/nyc-civic-data/nysenate.key",
    Path.home() / ".config/taxred/nysenate.key",
)
DEFAULT_SECTIONS: list[tuple[str, str]] = [
    ("RPT", "339-y"),
    ("RPT", "420-a"),
    ("RPT", "421-a"),
    ("RPT", "425"),
    ("RPT", "458-a"),
    ("RPT", "467"),
    ("RPT", "485-b"),
    ("RPT", "489"),
    ("RPT", "581"),
    ("RPT", "581-a"),
    ("RPT", "1802"),
    ("RPT", "1803"),
    ("RPT", "1804"),
    ("RPT", "1805"),
    ("PVH", "33"),
    ("GMU", "696"),
]


class NoKey(RuntimeError):
    pass


def _resolve_key(explicit_key: str | None = None) -> str:
    if explicit_key:
        return explicit_key.strip()
    env_key = os.environ.get("NYSENATE_API_KEY", "").strip()
    if env_key:
        return env_key
    for kp in KEY_PATHS:
        if kp.exists():
            val = kp.read_text(encoding="utf-8").strip()
            if val:
                return val
    raise NoKey(
        "No NYS Senate OpenLeg API key found. Set NYSENATE_API_KEY or write key to "
        "~/.config/nyc-civic-data/nysenate.key (register free at https://legislation.nysenate.gov)."
    )


class Client:
    def __init__(self, key: str | None = None, transport=None, sleep=time.sleep):
        self.key = _resolve_key(key)
        self.sleep = sleep
        self.last = 0.0
        self.http = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30, transport=transport)
        self.robots = urllib.robotparser.RobotFileParser()
        self.robots.parse(self.http.get(f"{HOST}/robots.txt").text.splitlines())

    def get(self, path: str) -> tuple[str, bytes, int]:
        url = f"{HOST}{path}"
        if not self.robots.can_fetch(USER_AGENT, url):
            raise PermissionError(f"robots.txt disallows {url}")
        wait = 1.0 - (time.time() - self.last)
        if wait > 0:
            self.sleep(wait)
        self.last = time.time()
        r = self.http.get(url, params={"key": self.key})
        return url, r.content, r.status_code


def store_payload(
    con: sqlite3.Connection,
    payload: dict,
    *,
    raw_bytes: bytes | None = None,
    source_url: str = "",
) -> int:
    """Parse an OpenLeg v3 JSON payload and upsert its provisions into SQLite."""
    body = raw_bytes if raw_bytes is not None else json.dumps(payload, sort_keys=True).encode("utf-8")
    sha = hashlib.sha256(body).hexdigest()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    provs = parse_section(payload)
    node = payload.get("result", {}).get("documents", {})
    version = str(node.get("activeDate", "")) if isinstance(node, dict) else ""
    ids: dict[str, int] = {}
    for p in provs:
        row = con.execute("SELECT id, text_norm FROM provision WHERE cite=?", (p.cite,)).fetchone()
        tn = norm(p.text)
        if row and row["text_norm"] == tn:
            ids[p.cite] = row["id"]
            continue
        if row:
            con.execute(
                "INSERT INTO provision_version(provision_id, text_sha256, text, retrieved_at) "
                "SELECT id, ?, text, retrieved_at FROM provision WHERE id=?",
                (hashlib.sha256(row["text_norm"].encode("utf-8")).hexdigest(), row["id"]),
            )
            con.execute(
                "UPDATE provision SET text=?, text_norm=?, heading=?, retrieved_at=?, raw_sha256=?, "
                "source_version=?, status='stale', tokens=? WHERE id=?",
                (p.text, tn, p.heading, now, sha, version, est_tokens(tn), row["id"]),
            )
            ids[p.cite] = row["id"]
            continue
        cur = con.execute(
            "INSERT INTO provision(cite, source, parent_id, wave, priority, heading, text, text_norm, "
            "source_url, source_version, retrieved_at, raw_sha256, tokens, status) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                p.cite,
                "nysenate",
                ids.get(p.parent) if p.parent else None,
                1,
                10.0,
                p.heading,
                p.text,
                tn,
                source_url.split("?")[0] if source_url else None,
                version,
                now,
                sha,
                est_tokens(tn),
                "container" if p.structural else "unread",
            ),
        )
        ids[p.cite] = cur.lastrowid
    con.commit()
    return len(provs)


def ingest(
    con: sqlite3.Connection,
    client: Client,
    law: str,
    section: str,
    raw_root: Path | None = None,
) -> int:
    url, body, status = client.get(f"/api/3/laws/{law}/{section.upper()}?full=true")
    if status != 200:
        raise RuntimeError(f"{url} -> HTTP {status}")
    sha = hashlib.sha256(body).hexdigest()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    base_raw = raw_root or (Path(__file__).resolve().parent / "data" / "raw" / "nysenate")
    rawdir = base_raw / date.today().isoformat()
    rawdir.mkdir(parents=True, exist_ok=True)
    (rawdir / f"{law}-{section}-{sha[:12]}.json").write_bytes(body)
    con.execute(
        "INSERT OR REPLACE INTO fetch_log(url, etag, sha256, fetched_at, status) VALUES(?,?,?,?,?)",
        (url.split("?")[0], None, sha, now, status),
    )
    payload = json.loads(body)
    return store_payload(con, payload, raw_bytes=body, source_url=url)
