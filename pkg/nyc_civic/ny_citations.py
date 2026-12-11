"""Pure-Python deterministic New York statutory citation parser and resolver.

Ported from TaxRed's ``cite.py`` with zero database or LLM dependencies, and
extended with law aliases including ``PHFL``/``PVH`` (Private Housing Finance Law)
and ``GML``/``GMU`` (General Municipal Law) alongside ``RPTL``/``RPT``, ``TAX``,
``RPAPL``/``RPP``/``RPA``, ``RPL``, ``MDL``/``MDW``, and ``NYC-AC``.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Container, Iterator
from dataclasses import dataclass, field
from typing import Any

# Canonical NY statutory code aliases (NYS Senate OpenLeg 3-letter IDs, standard
# Bluebook/statutory abbreviations, NYS-* prefixes, and full chapter names).
LAW_ALIASES: dict[str, str] = {
    # Real Property Tax Law
    "RPT": "RPTL",
    "RPTL": "RPTL",
    "NYS-RPT": "RPTL",
    "NYS-RPTL": "RPTL",
    "REAL PROPERTY TAX LAW": "RPTL",
    "NY RPTL": "RPTL",
    "N.Y. RPTL": "RPTL",
    # Private Housing Finance Law (OpenLeg ID: PVH)
    "PVH": "PHFL",
    "PHFL": "PHFL",
    "NYS-PVH": "PHFL",
    "NYS-PHFL": "PHFL",
    "PRIVATE HOUSING FINANCE LAW": "PHFL",
    "NY PHFL": "PHFL",
    "N.Y. PHFL": "PHFL",
    # General Municipal Law (OpenLeg ID: GMU)
    "GMU": "GML",
    "GML": "GML",
    "NYS-GMU": "GML",
    "NYS-GML": "GML",
    "GENERAL MUNICIPAL LAW": "GML",
    "NY GML": "GML",
    "N.Y. GML": "GML",
    # Tax Law (OpenLeg ID: TAX)
    "TAX": "TAX",
    "NYS-TAX": "TAX",
    "TAX LAW": "TAX",
    "NY TAX LAW": "TAX",
    # Real Property Actions and Proceedings Law (OpenLeg ID: RPA / legacy RPP)
    "RPA": "RPAPL",
    "RPP": "RPAPL",
    "RPAPL": "RPAPL",
    "NYS-RPA": "RPAPL",
    "NYS-RPAPL": "RPAPL",
    "REAL PROPERTY ACTIONS AND PROCEEDINGS LAW": "RPAPL",
    # Real Property Law
    "RPL": "RPL",
    "NYS-RPL": "RPL",
    "REAL PROPERTY LAW": "RPL",
    # Multiple Dwelling Law (OpenLeg ID: MDW)
    "MDW": "MDL",
    "MDL": "MDL",
    "NYS-MDW": "MDL",
    "NYS-MDL": "MDL",
    "MULTIPLE DWELLING LAW": "MDL",
    # Local Finance Law (OpenLeg ID: LFN)
    "LFN": "LFL",
    "LFL": "LFL",
    "NYS-LFL": "LFL",
    "LOCAL FINANCE LAW": "LFL",
    # NYC Administrative Code
    "NYC-AC": "NYC-AC",
    "NYC AC": "NYC-AC",
    "NYC ADMIN CODE": "NYC-AC",
    "NYC ADMIN. CODE": "NYC-AC",
    "ADMIN CODE": "NYC-AC",
    "ADMIN. CODE": "NYC-AC",
    "ADMINISTRATIVE CODE": "NYC-AC",
    "ADMINISTRATIVE CODE OF THE CITY OF NEW YORK": "NYC-AC",
}


def normalize_law_code(raw_law: str) -> str | None:
    """Normalize a law identifier or full chapter title to its canonical code (e.g. ``RPTL``, ``PHFL``, ``GML``)."""
    cleaned = re.sub(r"\s+", " ", (raw_law or "").strip()).upper().rstrip(".,;")
    cleaned = re.sub(r"^THE\s+", "", cleaned)
    if cleaned in LAW_ALIASES:
        return LAW_ALIASES[cleaned]
    no_dots = cleaned.replace(".", "")
    if no_dots in LAW_ALIASES:
        return LAW_ALIASES[no_dots]
    return None


def canonical_law_prefix(law_code: str) -> str:
    """Format a canonical law code with its jurisdiction prefix (``NYS-RPTL``, ``NYC-AC``)."""
    norm = normalize_law_code(law_code)
    if norm is not None:
        return norm if norm.startswith(("NYS-", "NYC-")) else f"NYS-{norm}"
    raw = (law_code or "").strip()
    if raw.startswith(("NYS-", "NYC-", "EXT:")):
        return raw
    return f"NYS-{raw.upper()}" if raw else "NYS-RPTL"


@dataclass
class Resolved:
    """Low-level cross-reference resolution result compatible with ``taxred.cite.Resolved``."""

    to_cite: str | None
    resolution: str  # exact | section | external | relative | unresolved
    candidates: list[str] = field(default_factory=list)


@dataclass
class ParsedCitation:
    """Structured NY statutory citation supporting both attribute and dict-style access."""

    cite: str | None
    law: str | None
    section: str | None
    subdivisions: list[str] = field(default_factory=list)
    resolution: str = "unresolved"
    candidates: list[str] = field(default_factory=list)

    @property
    def to_cite(self) -> str | None:
        return self.cite

    @property
    def law_prefix(self) -> str | None:
        if not self.law:
            return None
        if self.resolution == "external" and normalize_law_code(self.law) is None:
            return f"EXT:{self.law}"
        return canonical_law_prefix(self.law)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cite": self.cite,
            "to_cite": self.cite,
            "law": self.law,
            "section": self.section,
            "subdivisions": list(self.subdivisions),
            "resolution": self.resolution,
            "candidates": list(self.candidates),
        }

    def __bool__(self) -> bool:
        return self.cite is not None

    def __str__(self) -> str:
        return self.cite or ""

    def __getitem__(self, key: str) -> Any:
        d = self.to_dict()
        if key in d:
            return d[key]
        raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)

    def keys(self):
        return self.to_dict().keys()

    def items(self):
        return self.to_dict().items()

    def values(self):
        return self.to_dict().values()

    def __contains__(self, key: object) -> bool:
        return key in self.to_dict()

    def __iter__(self) -> Iterator[str]:
        return iter(self.to_dict())


_UNITS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_NUMBER_WORDS = set(_UNITS) | set(_TENS) | {"hundred", "thousand", "and"}


def words_to_int(s: str) -> int | None:
    """Convert a spelled-out English cardinal to ``int``.

    Examples:
        ``"four hundred ninety"`` -> ``490``
        ``"sixty-five hundred nine"`` -> ``6509``
        ``"one thousand eight hundred two"`` -> ``1802``
        ``"421"`` -> ``421``
    Returns ``None`` when ``s`` is not a valid cardinal number.
    """
    s = (s or "").strip().lower()
    if s.isdigit():
        return int(s)
    words = [w for w in re.split(r"[\s-]+", s) if w]
    if not words or any(w not in _NUMBER_WORDS for w in words) or words[0] in ("hundred", "thousand", "and"):
        return None
    total = current = 0
    prev = None
    for w in words:
        if w == "and":
            continue
        if w in _UNITS:
            if prev in _UNITS:
                return None
            current += _UNITS[w]
        elif w in _TENS:
            if prev in _UNITS or prev in _TENS:
                return None
            current += _TENS[w]
        elif w == "hundred":
            if current == 0 or prev == "hundred":
                return None
            current *= 100
        else:  # thousand
            if current == 0:
                return None
            total += current * 1000
            current = 0
        prev = w
    return total + current


def _designator(tok: str) -> str | None:
    """Parse a single statutory designator token into canonical text."""
    tok = tok.strip().strip(",")
    m = re.fullmatch(r"\(([^()]+)\)", tok)
    if m:
        return m.group(1)
    if re.fullmatch(r"\d[\w.*]*(?:-[\w.]+)*", tok):
        return tok.lower()
    parts = tok.split("-")
    suffix: list[str] = []
    while parts and parts[-1].isalpha() and parts[-1].lower() not in _NUMBER_WORDS:
        suffix.insert(0, parts.pop().lower())
    if not parts:
        return tok.lower() if len(suffix) == 1 and len(suffix[0]) <= 2 else None
    n = words_to_int("-".join(parts))
    if n is None:
        return None
    return "-".join([str(n)] + suffix)


def parse_section_ref(s: str) -> tuple[str | None, str | None]:
    """Extract ``(section_number, letter_suffix)`` from a section phrase."""
    m = re.search(r"\bsections?\s+(.+?)(?:\s+of\b|,|\s+(?:and|or)\b|$)", s.strip(), re.I)
    if not m:
        return None, None
    d = _designator(m.group(1))
    if d is None:
        return None, None
    num, _, suffix = d.partition("-")
    return num, (suffix or None)


# ---- structural chain parsing

_LEVEL = {"section": 0, "subdivision": 1, "paragraph": 2, "subparagraph": 3, "clause": 4, "item": 5}
_ABOVE = {"title", "article", "part", "chapter"}
_UNIT_RE = r"(items?|clauses?|subparagraphs?|paragraphs?|subdivisions?|sections?|titles?|articles?|parts?|chapters?)"
_FROM_RE = re.compile(r"^(?P<law>.+?) §(?P<sec>[^()\s]+)(?P<rest>(?:\([^()]*\))*)$")


def _ancestry(from_cite: str) -> tuple[str, list[str]] | None:
    m = _FROM_RE.match((from_cite or "").strip())
    if not m:
        return None
    law_raw = m.group("law").strip()
    norm_law = normalize_law_code(law_raw)
    law = canonical_law_prefix(norm_law) if norm_law else law_raw
    return law, [m.group("sec")] + re.findall(r"\(([^()]*)\)", m.group("rest"))


def _fmt(law: str, path: list[str]) -> str:
    return f"{law} §{path[0]}" + "".join(f"({p})" for p in path[1:])


def _unit(word: str) -> str:
    w = word.lower()
    return w[:-1] if w.endswith("s") and w[:-1] in (_LEVEL.keys() | _ABOVE) else w


def _designators(text: str) -> list[list[str]] | None:
    text = re.sub(r"\b" + _UNIT_RE + r"\s+", "", text, flags=re.I)
    out: list[list[str]] = []
    for piece in re.split(r"\s*,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+", text.strip()):
        if not piece:
            continue
        rng = re.fullmatch(r"(.+?)\s+through\s+(.+)", piece)
        if rng:
            a, b = _designator(rng.group(1)), _designator(rng.group(2))
            if a and b and a.isdigit() and b.isdigit() and int(a) <= int(b):
                out.extend([[str(i)] for i in range(int(a), int(b) + 1)])
                continue
            if a and b:
                out.extend([[a], [b]])
                continue
            return None
        compound = re.fullmatch(r"(\w[\w-]*)((?:\([^()]+\))+)", piece)
        if compound:
            head = _designator(compound.group(1))
            if head is None:
                return None
            out.append([head] + re.findall(r"\(([^()]+)\)", compound.group(2)))
            continue
        d = _designator(piece)
        if d is None:
            return None
        out.append([d])
    return out or None


def _chain(text: str) -> list[tuple[str, list[list[str]]]] | None:
    out: list[tuple[str, list[list[str]]]] = []
    for seg in re.split(r"\s+of\s+", text.strip()):
        m = re.fullmatch(_UNIT_RE + r"\s+(.+)", seg, re.I)
        if not m:
            return None
        ds = _designators(m.group(2))
        if ds is None:
            return None
        out.append((_unit(m.group(1)), ds))
    return out


# ---- external laws

_WORD = r"(?:(?!of\b)[\w,.'-]+\s+)"
_EXTERNAL_TAIL = re.compile(
    r"(?:^|\s+of\s+)(?:the\s+)?(?P<law>"
    r"laws of the united states"
    r"|internal revenue code(?: of [\w\s-]+)?"
    r"|administrative code of the city of new york"
    r"|laws of [\w\s-]+?(?:,\s*as amended)?(?:\s+that added this \w+)?"
    r"|constitution"
    r"|" + _WORD + r"*?(?:law and rules|law(?: of [a-z\s-]+)?|acts?(?: of [\w\s-]+)?|zoning resolution)"
    r")$"
)


def _external(t: str) -> tuple[str, str] | None:
    if (
        re.search(
            r"\bthis (?:section|subdivision|paragraph|subparagraph|clause|article|title|part|chapter)\b",
            t,
        )
        and "laws of" not in t
    ):
        return None
    if re.fullmatch(r"(?:any|other)\b.*\blaw", t):
        return t, ""
    m = _EXTERNAL_TAIL.search(t)
    if not m:
        return None
    law = m.group("law").strip()
    if law in ("act", "acts") or law.startswith("this "):
        return None
    return law, t[: m.start()].strip()


def _ext_section(head: str) -> str:
    if not head:
        return ""
    chain = _chain(head)
    if not chain:
        return ""
    secs = [c for c in chain if c[0] == "section"]
    if not secs:
        ch = [c for c in chain if c[0] == "chapter"]
        return f"chapter {ch[0][1][0][0]}" if ch else ""
    sec = secs[0][1][0][0]
    deeper = [c for c in chain if c[0] in _LEVEL and _LEVEL[c[0]] > 0]
    return sec + "".join(f"({c[1][0][0]})" for c in reversed(deeper))


def _locate(law: str, path: list[str], known: Container[str] | None) -> tuple[str | None, str]:
    if known is None:
        return None, "unresolved"
    for depth in range(len(path), 0, -1):
        c = _fmt(law, path[:depth])
        if c in known:
            return c, "exact" if depth == len(path) else "section"
    return None, "unresolved"


def _expand(base: list[str], chain: list[tuple[str, list[list[str]]]]) -> list[list[str]]:
    levels = [ds for _, ds in reversed(chain)]
    return [base + [p for frag in combo for p in frag] for combo in itertools.product(*levels)]


def _pick(law: str, paths: list[list[str]], known: Container[str] | None, resolution: str | None = None) -> Resolved:
    cands = [_fmt(law, p) for p in paths]
    located = [_locate(law, p, known) for p in paths]
    for want in ("exact", "section"):
        for cand, (cite, res) in zip(cands, located):
            if res == want:
                extra = [c for c in cands if c != cite] if (len(cands) > 1 or res == "section") else []
                return Resolved(cite, resolution or res, extra)
    if resolution:
        return Resolved(cands[0], resolution, cands if len(cands) > 1 else [])
    return Resolved(None, "unresolved", cands)


def resolve(
    from_cite: str,
    to_cite_text: str,
    law_default: str = "NYS-RPTL",
    known: Container[str] | None = None,
) -> Resolved:
    """Resolve a statutory cross-reference target relative to ``from_cite``."""
    t = re.sub(
        r"\([^()]*\)|[^()]+",
        lambda m: m.group(0) if m.group(0).startswith("(") else m.group(0).lower(),
        re.sub(r"\s+", " ", (to_cite_text or "").strip()),
    ).rstrip(".;")
    t = re.sub(r"^(?:the|former)\s+", "", t)
    anc = _ancestry(from_cite)
    law = anc[0] if anc else canonical_law_prefix(law_default)

    if re.search(r"\bsuch law$", t):
        return Resolved(None, "unresolved", [])

    ext = _external(t)
    if ext:
        name, head = ext
        ext_norm = normalize_law_code(name)
        ext_prefix = canonical_law_prefix(ext_norm) if ext_norm else None
        if ext_prefix == law:
            t = head
        else:
            return Resolved(f"EXT:{name}:{_ext_section(head)}", "external", [])

    anchor, body = None, t
    m = re.search(r"(?:^|\s+of\s+|\s+(?:to|pursuant to|that added)\s+)this (\w+)$", t)
    if m:
        anchor, body = _unit(m.group(1)), t[: m.start()].strip()

    chain = _chain(body) if body else []
    if chain is None:
        if anchor in _LEVEL and anc and len(anc[1]) > _LEVEL[anchor]:
            return _pick(law, [anc[1][: _LEVEL[anchor] + 1]], known, "relative")
        if anchor:
            return Resolved(None, "relative", [])
        return Resolved(None, "unresolved", [])

    has_section = any(u == "section" for u, _ in chain)
    if has_section:
        if anchor in _LEVEL:
            return Resolved(None, "unresolved", [])
        inner = [c for c in chain if c[0] in _LEVEL]
        if any(c[0] in _ABOVE for c in chain[: chain.index(next(c for c in chain if c[0] == "section"))]):
            return Resolved(None, "unresolved", [])
        return _pick(law, _expand([], inner), known)

    if any(u in _ABOVE for u, _ in chain) or anchor in _ABOVE or anchor in ("act",):
        levels = [[f"{u} {d[0].upper()}" for d in ds] for u, ds in reversed(chain)]
        cands = [f"{law} " + " ".join(combo) for combo in itertools.product(*levels)] if chain else []
        return Resolved(None, "relative" if anchor else "unresolved", cands)

    if not anc:
        return Resolved(None, "unresolved", [])
    if anchor is None:
        if not chain:
            return Resolved(None, "unresolved", [])
        anchor = "section"
    depth = _LEVEL[anchor] + 1
    if len(anc[1]) < depth:
        return Resolved(None, "unresolved", [])
    base = anc[1][:depth]
    if not chain:
        return _pick(law, [base], known, "relative")
    return _pick(law, _expand(base, chain), known, "relative")


# ---- direct / symbol citation parsing wrapper

_DIRECT_SYM_RE = re.compile(
    r"^(?:(?P<law>[A-Za-z][A-Za-z0-9.\-\s]*?)\s+)?"
    r"(?:§§?|sec\.?|sections?)\s*"
    r"(?P<sec>\d[\w.\-]*(?:-[\w.]+)*|[A-Za-z]+(?:[\s-][A-Za-z]+)*)"
    r"(?P<subs>(?:\([^()]+\))*)$",
    re.I,
)

_BARE_LAW_SEC_RE = re.compile(
    r"^(?P<law>[A-Za-z][A-Za-z0-9.\-\s]*?)\s+"
    r"(?P<sec>\d[\w.\-]*(?:-[\w.]+)*)"
    r"(?P<subs>(?:\([^()]+\))*)$",
    re.I,
)


def _split_canonical_cite(cite: str) -> tuple[str | None, str | None, list[str]]:
    """Decompose ``"NYS-RPTL §421-a(2)(b)"`` into ``("RPTL", "421-a", ["2", "b"])``."""
    m = _FROM_RE.match(cite)
    if not m:
        return None, None, []
    law_raw = m.group("law")
    law = normalize_law_code(law_raw) or law_raw.removeprefix("NYS-")
    sec = m.group("sec")
    subs = re.findall(r"\(([^()]*)\)", m.group("rest"))
    return law, sec, subs


def parse_ny_citation(
    text: str,
    from_cite: str = "",
    law_default: str = "NYS-RPTL",
    known: Container[str] | None = None,
) -> ParsedCitation:
    """Parse a New York statutory citation or prose cross-reference into a ``ParsedCitation``.

    Handles both compact symbol citations (``"RPTL § 421-a(16)(a)"``, ``"PHFL § 33"``,
    ``"PVH § 33"``, ``"GML § 696"``, ``"GMU § 696"``, ``"NYS-RPTL §425(2)"``) and
    spelled-out statutory prose (``"section four hundred eighty-five-b"``,
    ``"paragraph (a) of subdivision two of section 425"``,
    ``"section 42 of the private housing finance law"``).
    """
    cleaned = re.sub(r"\s+", " ", (text or "").strip()).rstrip(".;,")
    if not cleaned:
        return ParsedCitation(cite=None, law=None, section=None, resolution="unresolved")

    default_code = normalize_law_code(law_default) or law_default.removeprefix("NYS-")
    anc = _ancestry(from_cite)
    base_prefix = anc[0] if anc else canonical_law_prefix(default_code)

    # 1. Compact symbol or "<LAW> § <section>(<sub>)..." form
    m = _DIRECT_SYM_RE.match(cleaned)
    if m:
        raw_law = (m.group("law") or "").strip()
        law_code: str | None
        if raw_law:
            law_code = normalize_law_code(raw_law)
            if law_code is None:
                law_code = None  # fall through to prose parser if law prefix wasn't an alias
        else:
            law_code = normalize_law_code(base_prefix) or default_code

        if law_code is not None:
            sec_des = _designator(m.group("sec").strip())
            if sec_des is not None:
                subs = re.findall(r"\(([^()]+)\)", m.group("subs") or "")
                prefix = canonical_law_prefix(law_code)
                full_cite = _fmt(prefix, [sec_des] + subs)
                if known is not None:
                    loc_cite, loc_res = _locate(prefix, [sec_des] + subs, known)
                    cands = [full_cite] if loc_cite != full_cite else []
                    _, loc_sec, loc_subs = _split_canonical_cite(loc_cite) if loc_cite else (None, None, [])
                    return ParsedCitation(
                        cite=loc_cite,
                        law=law_code if loc_cite else None,
                        section=loc_sec,
                        subdivisions=loc_subs,
                        resolution=loc_res,
                        candidates=cands,
                    )
                return ParsedCitation(
                    cite=full_cite,
                    law=law_code,
                    section=sec_des,
                    subdivisions=subs,
                    resolution="exact",
                )

    # 2. Bare "<KNOWN_LAW_ALIAS> <number>(<sub>)..." without § symbol (e.g. "PHFL 33", "GML 696", "RPTL 421-a")
    m_bare = _BARE_LAW_SEC_RE.match(cleaned)
    if m_bare:
        law_code = normalize_law_code(m_bare.group("law"))
        if law_code is not None:
            sec_des = _designator(m_bare.group("sec"))
            if sec_des is not None:
                subs = re.findall(r"\(([^()]+)\)", m_bare.group("subs") or "")
                prefix = canonical_law_prefix(law_code)
                full_cite = _fmt(prefix, [sec_des] + subs)
                if known is not None:
                    loc_cite, loc_res = _locate(prefix, [sec_des] + subs, known)
                    cands = [full_cite] if loc_cite != full_cite else []
                    _, loc_sec, loc_subs = _split_canonical_cite(loc_cite) if loc_cite else (None, None, [])
                    return ParsedCitation(
                        cite=loc_cite,
                        law=law_code if loc_cite else None,
                        section=loc_sec,
                        subdivisions=loc_subs,
                        resolution=loc_res,
                        candidates=cands,
                    )
                return ParsedCitation(
                    cite=full_cite,
                    law=law_code,
                    section=sec_des,
                    subdivisions=subs,
                    resolution="exact",
                )

    # 3. Spelled statutory prose & relative / external cross-references
    res = resolve(from_cite=from_cite, to_cite_text=cleaned, law_default=base_prefix, known=known)

    # Upgrade aliased NY laws (such as PHFL/PVH and GML/GMU) from EXT:<law>:<sec> to canonical NYS-<LAW> §<sec>
    if res.resolution == "external" and res.to_cite and res.to_cite.startswith("EXT:"):
        _, ext_law, ext_target = res.to_cite.split(":", 2)
        aliased = normalize_law_code(ext_law)
        if aliased is not None:
            prefix = canonical_law_prefix(aliased)
            if ext_target and not ext_target.startswith("chapter "):
                sec_m = re.match(r"^([^()]+)((?:\([^()]+\))*)$", ext_target)
                if sec_m:
                    sec = sec_m.group(1)
                    subs = re.findall(r"\(([^()]+)\)", sec_m.group(2))
                    full_cite = _fmt(prefix, [sec] + subs)
                    return ParsedCitation(
                        cite=full_cite,
                        law=aliased,
                        section=sec,
                        subdivisions=subs,
                        resolution="external" if (from_cite and prefix != base_prefix) else "exact",
                    )
            return ParsedCitation(
                cite=prefix,
                law=aliased,
                section=None,
                subdivisions=[],
                resolution="external",
            )
        sec_val = ext_target or None
        subs_val: list[str] = []
        if ext_target and not ext_target.startswith("chapter "):
            sec_m = re.match(r"^([^()]+)((?:\([^()]+\))*)$", ext_target)
            if sec_m:
                sec_val = sec_m.group(1)
                subs_val = re.findall(r"\(([^()]+)\)", sec_m.group(2))
        return ParsedCitation(
            cite=res.to_cite,
            law=ext_law,
            section=sec_val,
            subdivisions=subs_val,
            resolution="external",
            candidates=list(res.candidates),
        )

    # Standalone parse (known is None): promote unambiguous parsed candidate to canonical cite
    if res.to_cite is None and known is None and res.candidates:
        first_cand = res.candidates[0]
        c_law, c_sec, c_subs = _split_canonical_cite(first_cand)
        if c_law and c_sec:
            return ParsedCitation(
                cite=first_cand,
                law=c_law,
                section=c_sec,
                subdivisions=c_subs,
                resolution="exact",
                candidates=res.candidates[1:],
            )

    if res.to_cite:
        c_law, c_sec, c_subs = _split_canonical_cite(res.to_cite)
        return ParsedCitation(
            cite=res.to_cite,
            law=c_law,
            section=c_sec,
            subdivisions=c_subs,
            resolution=res.resolution,
            candidates=list(res.candidates),
        )

    return ParsedCitation(
        cite=None,
        law=None,
        section=None,
        subdivisions=[],
        resolution=res.resolution,
        candidates=list(res.candidates),
    )
