"""Invariants on the committed extracts: schema, privacy, arithmetic."""
import csv
import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "datasets"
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


def test_tax_class_totals_consistent():
    rs = rows(DATA / "tax_and_budget/tax_class_summary.csv")
    assert {r["taxclass"] for r in rs} >= {"1", "2", "4"}
    assert sum(int(r["parcel_count"]) for r in rs) == 1_101_373


def test_borough_summary_matches_tax_class_total():
    b = sum(int(r["parcel_count"]) for r in rows(DATA / "tax_and_budget/borough_property_summary.csv"))
    assert b == 1_101_373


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
