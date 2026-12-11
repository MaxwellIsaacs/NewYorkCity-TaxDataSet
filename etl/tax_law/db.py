"""SQLite connection and initialization for the public NY statutory citation graph."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
SCHEMA = SCHEMA_PATH.read_text(encoding="utf-8")
DEFAULT_DB = Path(__file__).resolve().parent / "output" / "statutes.sqlite"


def connect(path: Path | str | None = None, readonly: bool = False) -> sqlite3.Connection:
    target = Path(path) if path is not None else DEFAULT_DB
    if readonly:
        con = sqlite3.connect(f"file:{target}?mode=ro", uri=True, timeout=10)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(target, timeout=30)
        con.execute("PRAGMA journal_mode=WAL")
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init(path: Path | str | None = None) -> sqlite3.Connection:
    con = connect(path, readonly=False)
    con.executescript(SCHEMA)
    con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', '2')")
    con.commit()
    return con
