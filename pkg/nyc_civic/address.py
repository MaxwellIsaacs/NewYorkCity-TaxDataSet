"""NYC street address normalization in exact lockstep with ``address.ts``.

Abbreviates street types, directionals, and spelled ordinals rather than
expanding them, so ``"ST NICHOLAS AVENUE"`` and ``"SAINT NICHOLAS AVE"`` both
collapse to ``"ST NICHOLAS AVE"`` without ever turning ``"ST NICHOLAS"`` into
``"STREET NICHOLAS"``. Collapses ``"MC DONALD"`` to ``"MCDONALD"`` and strips
numeric ordinal suffixes (``"13TH"`` -> ``"13"``).
"""

from __future__ import annotations

import json
import re

# [whole-word, replacement], applied in exact lockstep order with address.ts.
WORD_MAP: tuple[tuple[str, str], ...] = (
    ("STREET", "ST"),
    ("AVENUE", "AVE"),
    ("AV", "AVE"),
    ("BOULEVARD", "BLVD"),
    ("PLACE", "PL"),
    ("ROAD", "RD"),
    ("DRIVE", "DR"),
    ("LANE", "LN"),
    ("COURT", "CT"),
    ("PARKWAY", "PKWY"),
    ("TERRACE", "TER"),
    ("HIGHWAY", "HWY"),
    ("EAST", "E"),
    ("WEST", "W"),
    ("NORTH", "N"),
    ("SOUTH", "S"),
    ("SAINT", "ST"),
    # Spelled ordinals: HPD files "202 EIGHTH STREET" where renters type "8th".
    ("FIRST", "1"),
    ("SECOND", "2"),
    ("THIRD", "3"),
    ("FOURTH", "4"),
    ("FIFTH", "5"),
    ("SIXTH", "6"),
    ("SEVENTH", "7"),
    ("EIGHTH", "8"),
    ("NINTH", "9"),
    ("TENTH", "10"),
    ("ELEVENTH", "11"),
    ("TWELFTH", "12"),
    ("THIRTEENTH", "13"),
    ("FOURTEENTH", "14"),
    ("FIFTEENTH", "15"),
    ("SIXTEENTH", "16"),
    ("SEVENTEENTH", "17"),
    ("EIGHTEENTH", "18"),
    ("NINETEENTH", "19"),
    ("TWENTIETH", "20"),
)

_NON_ALNUM_RE = re.compile(r"[^A-Z0-9]+", re.ASCII)
_SPACE_RE = re.compile(r"\s+", re.ASCII)
_ORDINAL_RE = re.compile(r"\b(\d+)(ST|ND|RD|TH)\b", re.ASCII)
_WORD_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(rf"\b{a}\b", re.ASCII), b) for a, b in WORD_MAP
)
_MC_RE = re.compile(r"\bMC ([A-Z])", re.ASCII)


def normalize_nyc_address(raw: str) -> str:
    """Return the canonical uppercase NYC address key matching ``address.ts``."""
    s = _NON_ALNUM_RE.sub(" ", (raw or "").upper())
    s = _SPACE_RE.sub(" ", s).strip()
    s = _ORDINAL_RE.sub(r"\1", s)
    for pattern, repl in _WORD_PATTERNS:
        s = pattern.sub(repl, s)
    s = _MC_RE.sub(r"MC\1", s)
    return _SPACE_RE.sub(" ", s).strip()


# Convenience alias matching the TypeScript function name in address.ts.
normalize_address = normalize_nyc_address


def norm_sql_expr(col: str) -> str:
    """Return a PostgreSQL scalar expression normalizing ``col`` identically to ``normalize_nyc_address``."""
    e = f"regexp_replace(regexp_replace(upper({col}),'[^A-Z0-9]+',' ','g'),'\\s+',' ','g')"
    e = f"regexp_replace({e},'\\y([0-9]+)(ST|ND|RD|TH)\\y','\\1','g')"
    mapping = json.dumps(dict(WORD_MAP), separators=(",", ":"))
    e = (
        f"array_to_string(ARRAY(SELECT coalesce('{mapping}'::jsonb->>w, w) "
        f"FROM unnest(string_to_array({e},' ')) WITH ORDINALITY AS t(w, i) ORDER BY i),' ')"
    )
    e = f"regexp_replace({e},'\\yMC ([A-Z])','MC\\1','g')"
    return f"btrim(regexp_replace({e},'\\s+',' ','g'))"
