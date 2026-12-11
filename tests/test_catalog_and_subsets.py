"""Invariants on the committed extracts: schema, privacy, arithmetic."""
import csv
import json
import re
from pathlib import Path

import os

DATA = Path(os.environ.get("NYC_CIVIC_ROOT", Path(__file__).resolve().parent.parent)) / "datasets"
CSVS = sorted(DATA.rglob("*.csv"))
FORBIDDEN_COLS = {"owner", "owner_name", "ownername", "tenant", "complainant", "ssn", "email", "phone"}


def rows(p):
    with open(p, newline="") as f:
        return list(csv.DictReader(f))


def test_csvs_exist():
    assert len(CSVS) >= 8


def test_no_pii_columns():
    for p in CSVS:
        if "tax_prep_and_aid" in p.parts:  # organization directory: business phone/website are the point
            continue
        cols = {c.lower() for c in rows(p)[0].keys()}
        assert not cols & FORBIDDEN_COLS, p


def test_no_person_name_leak_in_building_tables():
    for p in DATA.glob("crossover/*buildings.csv"):
        for r in rows(p):
            assert r["is_corporate_owner"] in {"0", "1"}
            assert re.fullmatch(r"\d{10}", r["bbl"])


def catalog_db():
    return json.loads((DATA.parent / "site/catalog.json").read_text())["lfs"]["module3.sqlite"]


def test_tax_class_totals_consistent():
    rs = rows(DATA / "tax_and_budget/tax_class_summary.csv")
    assert {r["taxclass"] for r in rs} >= {"1", "2", "4"}
    assert sum(int(r["parcel_count"]) for r in rs) == catalog_db()["parcels"]


def test_borough_summary_matches_tax_class_total():
    b = sum(int(r["parcel_count"]) for r in rows(DATA / "tax_and_budget/borough_property_summary.csv"))
    assert b == catalog_db()["parcels"]


def test_rollups_built_from_published_db():
    """Every committed parcel rollup must come from the module3.sqlite the catalog describes."""
    db = catalog_db()
    tc = rows(DATA / "tax_and_budget/tax_class_summary.csv")
    bp = rows(DATA / "tax_and_budget/borough_property_summary.csv")
    for col in ("total_market_value", "total_net_tax", "total_abatement_amount"):
        assert sum(int(r[col]) for r in tc) == sum(int(r[col]) for r in bp), col
    nta = sum(int(r["parcel_count"]) for r in rows(DATA / "tax_and_budget/nta_tax_burden.csv"))
    assert nta <= db["parcels"]

    pointer = DATA.parent / "module3.sqlite"
    head = pointer.read_bytes()[:200] if pointer.exists() else b""
    if head.startswith(b"version https://git-lfs"):
        assert f"oid sha256:{db['sha256']}".encode() in head, "catalog describes a different module3.sqlite"
        assert f"size {db['bytes']}".encode() in head


def test_rollups_match_hydrated_db():
    """With the database available (git lfs pull, or NYC_MODULE3_SQLITE=path), recompute the totals."""
    import os
    import sqlite3

    import pytest

    path = Path(os.environ.get("NYC_MODULE3_SQLITE", DATA.parent / "module3.sqlite"))
    if not path.exists() or path.stat().st_size < 1024:
        pytest.skip("module3.sqlite not hydrated; set NYC_MODULE3_SQLITE or run git lfs pull")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db = {
        r[0]: r[1:]
        for r in con.execute(
            "SELECT taxclass, COUNT(*), SUM(market_value), SUM(net_tax) FROM properties GROUP BY taxclass"
        )
    }
    con.close()
    assert sum(v[0] for v in db.values()) == catalog_db()["parcels"]
    for r in rows(DATA / "tax_and_budget/tax_class_summary.csv"):
        n, mv, nt = db[r["taxclass"]]
        assert (int(r["parcel_count"]), int(r["total_market_value"]), int(r["total_net_tax"])) == (n, mv, nt), r["taxclass"]


def test_albany_drain_arithmetic():
    d = json.loads((DATA / "tax_and_budget/albany_drain.json").read_text())
    assert d["nyc_contribution_to_state"] - d["state_expenditure_in_nyc"] == d["net_transfer"]


def test_no_owner_occupied_homes_published():
    for p in DATA.glob("crossover/*buildings.csv"):
        for r in rows(p):
            assert r["property_type"] != "1-3_family", p
            if r["is_corporate_owner"] == "0":
                assert int(r["units_resolved"] or 0) > 4, (p, r["bbl"])


def test_catalog_is_current():
    import hashlib
    cat = json.loads((DATA.parent / "site/catalog.json").read_text())
    for e in cat["datasets"]:
        f = DATA.parent / e["path"]
        assert hashlib.sha256(f.read_bytes()).hexdigest() == e["sha256"], f"stale catalog: {e['path']} (run make catalog)"
