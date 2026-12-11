#!/usr/bin/env python3
"""Build the public NY statute provision + cross-reference graph. No LLM calls.

Steps: init SQLite schema -> ingest NYS Senate OpenLeg v3 section JSON (from a directory of saved
payloads, or live with --fetch) -> extract "section N of ..." references from provision text ->
resolve each deterministically with etl.tax_law.cite -> write `xref` rows.

Usage (from the repo root):
  python3 -m etl.tax_law.build_statute_graph --db out/statutes.sqlite --from-raw-dir raw/
  NYSENATE_API_KEY=... python3 -m etl.tax_law.build_statute_graph --db out/statutes.sqlite --fetch RPT:421-a
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import db
from .cite import known_cites, resolve

# "section 421-a", "subdivision 2 of section 425", "section 1305 of the private housing finance law"
REF_RE = re.compile(
    r"(?:(?:subdivisions?|paragraphs?|subparagraphs?)\s+[\w().\-]+\s+of\s+)*"
    r"sections?\s+\d+[\w.\-]*(?:\s*\([\w]+\))*"
    r"(?:\s+of\s+(?:this\s+(?:chapter|article|title)|the\s+[a-z][a-z ,&]*?\blaw))?",
    re.IGNORECASE,
)


def extract_xrefs(con, law_default: str = "NYS-RPTL") -> int:
    known = known_cites(con)
    con.execute("DELETE FROM xref WHERE kind='textual'")
    n = 0
    for pid, cite, text in con.execute("SELECT id, cite, text FROM provision").fetchall():
        for m in REF_RE.finditer(text):
            quote = m.group(0).strip()
            r = resolve(cite, quote, law_default=law_default, known=known)
            to_id = None
            if r.to_cite:
                row = con.execute("SELECT id FROM provision WHERE cite=?", (r.to_cite,)).fetchone()
                to_id = row["id"] if row else None
            con.execute(
                "INSERT INTO xref(from_provision_id, to_cite, to_provision_id, kind, quote, verified, resolution) "
                "VALUES(?,?,?,?,?,?,?)",
                (pid, r.to_cite, to_id, "textual", quote, 1, r.resolution),
            )
            n += 1
    con.commit()
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default=str(db.DEFAULT_DB), help="output SQLite path")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--from-raw-dir", help="directory of saved OpenLeg v3 section JSON files")
    src.add_argument("--fetch", nargs="+", metavar="LAW:SECTION", help="e.g. RPT:421-a (needs NYSENATE_API_KEY)")
    ap.add_argument("--law-default", default="NYS-RPTL")
    a = ap.parse_args(argv)

    try:
        from . import fetch_nysenate as fn  # needs httpx
    except ImportError as e:
        raise SystemExit(f"missing dependency ({e}); run: pip install httpx") from e

    con = db.init(a.db)
    n_prov = 0
    if a.from_raw_dir:
        for p in sorted(Path(a.from_raw_dir).glob("*.json")):
            raw = p.read_bytes()
            n_prov += fn.store_payload(con, json.loads(raw), raw_bytes=raw, source_url=p.name)
    else:
        client = fn.Client()
        for spec in a.fetch:
            law, _, sec = spec.partition(":")
            n_prov += fn.ingest(con, client, law, sec)
    n_x = extract_xrefs(con, a.law_default)
    stats = dict(con.execute("SELECT resolution, COUNT(*) FROM xref GROUP BY 1").fetchall())
    print(f"provisions upserted: {n_prov}; xrefs: {n_x} {stats}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
