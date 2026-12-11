"""Deterministic parser: NYS Open Legislation v3 `laws` JSON -> provisions.

No LLM calls. Input shape (OpenLeg v3 /api/3/laws/{lawId}/{locationId}):
`result.documents` is a node with `lawId`, `locationId`, `docType`, `title`,
`text`, and `activeDate`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

LAW_ABBR = {
    "RPT": "RPTL",
    "TAX": "TAX",
    "RPP": "RPAPL",
    "RPA": "RPAPL",
    "PVH": "PHFL",
    "GMU": "GML",
    "MDW": "MDL",
    "LFN": "LFL",
}
SPLIT_TOKENS = 900


def norm(s: str) -> str:
    """Normalize statutory text: NFKC, straight ASCII quotes, collapsed whitespace."""
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", s).strip()


def est_tokens(s: str) -> int:
    """Deterministic character-based token estimate (4 chars/token)."""
    return max(1, len(s) // 4)


@dataclass
class Prov:
    cite: str
    heading: str
    text: str
    parent: str | None = None
    structural: bool = False


def find_node(obj):
    if isinstance(obj, dict):
        if "text" in obj and "locationId" in obj:
            return obj
        for v in obj.values():
            n = find_node(v)
            if n:
                return n
    elif isinstance(obj, list):
        for v in obj:
            n = find_node(v)
            if n:
                return n
    return None


def canon_section(loc: str) -> str:
    return loc.strip().lower()


def parse_section(payload: dict) -> list[Prov]:
    node = find_node(payload)
    if not node:
        raise ValueError("no node with text/locationId in payload")
    abbr = LAW_ABBR.get(node.get("lawId", ""), node.get("lawId", "?"))
    sec = canon_section(node["locationId"] if not str(node.get("docLevelId", "")).strip() else node["docLevelId"])
    base = f"NYS-{abbr} §{sec}"
    raw = node["text"].replace("\r", "")
    if "\n" not in raw and "\\n" in raw:
        raw = raw.replace("\\n", "\n")
    lines = raw.split("\n")
    first = lines[0].strip()
    m = re.match(r"^§\s*[\w.\-]+\.\s*(.*)$", first)
    heading = (m.group(1) if m else node.get("title", "")).strip().rstrip(".")
    body = "\n".join(lines[1:] if m else lines)
    parts = re.split(r"(?m)^[ \t]*(?=\d+(?:-[a-z])?\.\s)", body)
    parts = [p for p in parts if p.strip()]
    subs = [(re.match(r"(\d+(?:-[a-z])?)\.\s", p).group(1), p) for p in parts if re.match(r"\d+(?:-[a-z])?\.\s", p)]
    lead = parts[0] if parts and not re.match(r"\d+(?:-[a-z])?\.\s", parts[0]) else ""
    if len(subs) < 2:
        return [Prov(base, f"§{sec} {heading}", norm(body))]
    out = [Prov(base, f"§{sec} {heading}", norm(lead or heading), structural=True)]
    for num, ptxt in subs:
        cite = f"{base}({num})"
        txt = norm(re.sub(r"^\d+(?:-[a-z])?\.\s*", "", ptxt))
        paras = re.split(r"(?<=[.;:])\s+(?=\([a-z]\)\s)", txt)
        if est_tokens(txt) > SPLIT_TOKENS and len(paras) > 1:
            out.append(Prov(cite, f"§{sec}({num})", paras[0], parent=base, structural=True))
            for para in paras[1:]:
                pm = re.match(r"\(([a-z])\)", para)
                if pm:
                    out.append(Prov(f"{cite}({pm.group(1)})", f"§{sec}({num})({pm.group(1)})", para, parent=cite))
        else:
            out.append(Prov(cite, f"§{sec}({num})", txt, parent=base))
    return out
