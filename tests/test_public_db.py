"""etl/crossover/build_public_db.py: owner-free copy of the parcel database."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "etl" / "crossover"))
from build_public_db import build_public_db  # noqa: E402


def _fixture(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE properties (bbl TEXT PRIMARY KEY, owner TEXT, market_value INTEGER, taxclass TEXT)")
    con.execute("CREATE INDEX idx_properties_taxclass ON properties(taxclass)")
    con.execute("CREATE TABLE reference_rates (rate_name TEXT PRIMARY KEY, rate_value REAL)")
    con.executemany(
        "INSERT INTO properties VALUES (?, ?, ?, ?)",
        [
            ("1000010001", "123 MAIN STREET REALTY LLC", 1_000_000, "4"),
            ("3000010002", "DOE, JANE", 800_000, "1"),
            ("2000010003", None, 50_000, "1"),
        ],
    )
    con.execute("INSERT INTO reference_rates VALUES ('citywide_avg', 0.02)")
    con.commit()
    con.close()


def test_public_db_drops_owner_and_flags_corporations(tmp_path):
    src, out = tmp_path / "src.sqlite", tmp_path / "public.sqlite"
    _fixture(src)
    before = src.read_bytes()

    assert build_public_db(src, out) == 3

    con = sqlite3.connect(out)
    cols = [r[1] for r in con.execute("PRAGMA table_info(properties)")]
    assert "owner" not in cols
    assert "is_corporate_owner" in cols
    flags = dict(con.execute("SELECT bbl, is_corporate_owner FROM properties"))
    assert flags == {"1000010001": 1, "3000010002": 0, "2000010003": 0}
    assert con.execute("SELECT SUM(market_value) FROM properties").fetchone()[0] == 1_850_000
    assert con.execute("SELECT rate_value FROM reference_rates").fetchone()[0] == 0.02
    assert con.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='idx_properties_taxclass'").fetchone()[0] == 1
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    dump = "\n".join(con.iterdump())
    assert "DOE, JANE" not in dump and "REALTY LLC" not in dump
    con.close()

    assert src.read_bytes() == before, "source database must not be modified"


def test_public_db_refuses_to_overwrite_source(tmp_path):
    src = tmp_path / "src.sqlite"
    _fixture(src)
    try:
        build_public_db(src, src)
    except ValueError:
        return
    raise AssertionError("expected ValueError")
