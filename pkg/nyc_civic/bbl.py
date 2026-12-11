"""NYC Borough-Block-Lot (BBL) and BBLE normalization utilities.

Canonical BBL format across nyc-civic-data is a 10-character zero-padded digit
string: ``{borough:1d}{block:05d}{lot:04d}`` (for example, ``"1002340056"`` for
Manhattan Block 234, Lot 56).
"""

from __future__ import annotations

import re

BOROUGH_NAMES: dict[int, str] = {
    1: "Manhattan",
    2: "Bronx",
    3: "Brooklyn",
    4: "Queens",
    5: "Staten Island",
}

_BOROUGH_ALIASES: dict[str, int] = {
    "1": 1,
    "MN": 1,
    "MANHATTAN": 1,
    "NEW YORK": 1,
    "NY": 1,
    "2": 2,
    "BX": 2,
    "BRONX": 2,
    "THE BRONX": 2,
    "3": 3,
    "BK": 3,
    "BROOKLYN": 3,
    "KINGS": 3,
    "4": 4,
    "QN": 4,
    "QUEENS": 4,
    "5": 5,
    "SI": 5,
    "STATEN ISLAND": 5,
    "STATEN_ISLAND": 5,
    "RICHMOND": 5,
}


def _parse_boro(boro: int | str) -> int:
    if isinstance(boro, bool):
        raise ValueError(f"Invalid borough value: {boro!r}")
    if isinstance(boro, int):
        b = boro
    else:
        raw = str(boro).strip().strip('"').strip("'").upper()
        raw = re.sub(r"\.0+$", "", raw)
        if raw in _BOROUGH_ALIASES:
            b = _BOROUGH_ALIASES[raw]
        elif raw.isdigit():
            b = int(raw)
        else:
            raise ValueError(f"Unknown NYC borough: {boro!r}")
    if b not in BOROUGH_NAMES:
        raise ValueError(f"NYC borough code must be 1..5, got {b!r}")
    return b


def _parse_int_part(val: int | float | str, name: str, max_val: int) -> int:
    if isinstance(val, bool):
        raise ValueError(f"Invalid {name}: {val!r}")
    s = str(val).strip().strip('"').strip("'")
    s = re.sub(r"\.0+$", "", s)
    if not s or not s.lstrip("+").isdigit():
        raise ValueError(f"Invalid {name}: {val!r}")
    n = int(s)
    if n < 0 or n > max_val:
        raise ValueError(f"{name} out of range (0..{max_val}): {n}")
    return n


def join_bbl(boro: int | str, block: int | str, lot: int | str) -> str:
    """Join ``(boro, block, lot)`` into a 10-character zero-padded BBL string."""
    b = _parse_boro(boro)
    blk = _parse_int_part(block, "block", 99999)
    lt = _parse_int_part(lot, "lot", 9999)
    return f"{b}{blk:05d}{lt:04d}"


def normalize_bble(bble: str | int) -> str:
    """Normalize a concatenated BBLE / PARID value to a 10-character zero-padded BBL string.

    Strips surrounding quotes, trailing float ``.0`` suffixes, and any trailing
    single-letter DOF easement suffix (such as ``E`` in 11-character RPAD PARIDs).
    """
    if isinstance(bble, bool) or bble is None:
        raise ValueError(f"Invalid BBLE: {bble!r}")
    s = str(bble).strip().strip('"').strip("'")
    s = re.sub(r"\.0+$", "", s)
    if not s:
        raise ValueError("Empty BBLE string")
    # Strip trailing DOF easement character on 11-character PARIDs (e.g. 1002340056E)
    m = re.fullmatch(r"(\d{10})[A-Za-z]", s)
    if m:
        return m.group(1)
    if len(s) == 10 and s.isdigit():
        return s
    # Support delimited BBL strings passed into normalize_bble
    if re.search(r"[-/_:\s]", s):
        parts = [p for p in re.split(r"[-/_:\s]+", s) if p]
        if len(parts) == 3:
            return join_bbl(parts[0], parts[1], parts[2])
    return f"{int(s):010d}"


def normalize_bbl(
    borough_or_bbl: int | str,
    block: int | str | None = None,
    lot: int | str | None = None,
) -> str:
    """Normalize a BBL to a 10-character zero-padded string ``{boro:1}{block:05d}{lot:04d}``.

    Accepts either:
    - Three components: ``normalize_bbl(borough, block, lot)``
    - A single concatenated or delimited BBL: ``normalize_bbl("1-00234-0056")``,
      ``normalize_bbl("1002340056")``, ``normalize_bbl(1002340056)``.
    """
    if block is not None and lot is not None:
        return join_bbl(borough_or_bbl, block, lot)
    if block is not None or lot is not None:
        raise ValueError(
            "normalize_bbl requires either 1 argument (bbl) or 3 arguments (borough, block, lot)"
        )

    if isinstance(borough_or_bbl, bool) or borough_or_bbl is None:
        raise ValueError(f"Invalid BBL: {borough_or_bbl!r}")
    s = str(borough_or_bbl).strip().strip('"').strip("'")
    s = re.sub(r"\.0+$", "", s)
    if not s:
        raise ValueError("Empty BBL")

    if re.search(r"[-/_:\s]", s):
        parts = [p for p in re.split(r"[-/_:\s]+", s) if p]
        if len(parts) != 3:
            raise ValueError(f"Cannot split BBL into 3 components: {borough_or_bbl!r}")
        return join_bbl(parts[0], parts[1], parts[2])

    norm = normalize_bble(s)
    if len(norm) != 10 or not norm.isdigit() or int(norm[0]) not in BOROUGH_NAMES:
        raise ValueError(f"Invalid 10-digit NYC BBL: {borough_or_bbl!r}")
    return norm


def split_bbl(bbl: str | int) -> tuple[int, int, int]:
    """Split a BBL into ``(borough, block, lot)`` integers."""
    norm = normalize_bbl(bbl)
    return int(norm[0]), int(norm[1:6]), int(norm[6:10])


def is_condo_billing_lot(bbl: str | int) -> bool:
    """Return True if the BBL is a DOF condominium billing lot (lots 7501..7599)."""
    _, _, lot = split_bbl(bbl)
    return 7501 <= lot <= 7599


def is_condo_unit_lot(bbl: str | int) -> bool:
    """Return True if the BBL is an individual condominium unit lot.

    In NYC DOF / DCP tax map numbering, condo unit lots have ``lot >= 1001``,
    excluding condominium building-level billing lots (``7501..7599``).
    """
    _, _, lot = split_bbl(bbl)
    return lot >= 1001 and not (7501 <= lot <= 7599)
