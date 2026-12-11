import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "etl/tax_prep"))

SECTIONS = {
    "rpt-425.json": {"result": {"documents": {"lawId": "RPT", "locationId": "425", "docType": "SECTION",
        "title": "Exemption", "activeDate": "2026-01-01",
        "text": "§ 425. Exemption.\n1. Exempt as provided in section 421-a of this chapter.\n"
                "2. Not applicable to property described in section 1305 of the private housing finance law."}}},
    "rpt-421a.json": {"result": {"documents": {"lawId": "RPT", "locationId": "421-a", "docType": "SECTION",
        "title": "New dwellings", "activeDate": "2026-01-01", "text": "§ 421-a. New dwellings.\nSee section 425."}}},
}


def test_statute_graph_resolves_internal_and_external(tmp_path):
    pytest.importorskip("httpx")
    from etl.tax_law.build_statute_graph import main
    raw = tmp_path / "raw"
    raw.mkdir()
    for name, payload in SECTIONS.items():
        (raw / name).write_text(json.dumps(payload))
    dbp = tmp_path / "s.sqlite"
    assert main(["--db", str(dbp), "--from-raw-dir", str(raw)]) == 0
    rows = sqlite3.connect(dbp).execute("SELECT to_cite, resolution FROM xref").fetchall()
    assert ("NYS-RPTL §421-a", "exact") in rows
    assert any(r == "external" for _, r in rows)


def test_resource_matcher_hard_filters():
    from resource_matcher import DEMO_FORM, extract_profile, match_resources
    prof = extract_profile(DEMO_FORM)
    assert prof["citizenship"] == "visa" and prof["borough"] == "queens"
    out = match_resources(prof)
    assert len(out["crisis"]) == 2 and out["community"]
    # Undocumented profiles must only ever see resources that serve undocumented people.
    und = dict(DEMO_FORM, statusChecks={"usCitizen": "no", "onVisa": "no", "totallyDisabled": "no"})
    res = {r["id"]: r for r in json.loads((ROOT / "datasets/tax_prep_and_aid/resources.json").read_text())["resources"]}
    out = match_resources(extract_profile(und))
    for group in out.values():
        for r in group:
            if r["id"] not in {"nyc-988", "nyc-mobile-crisis"}:
                assert res[r["id"]]["eligibility"]["serves_undocumented"]
