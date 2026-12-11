"""Deterministic cross-reference resolution: turn an xref's raw `to_cite` text into a canonical cite.

No model calls. Canonical internal cites look like `NYS-RPTL §425(2)(b)`; external ones like
`EXT:private housing finance law:42`. `resolve()` classifies each reference as one of
exact | section | external | relative | unresolved (the vocabulary of `xref.resolution`).

Existence checks need the set of known provision cites (`known_cites(con)`); without it, section
references cannot be confirmed and come back `unresolved` with the wanted cite in `candidates`.
"""
from __future__ import annotations

import itertools
import re
import sqlite3
from collections.abc import Container
from dataclasses import dataclass, field


@dataclass
class Resolved:
    to_cite: str | None      # canonical, e.g. "NYS-RPTL §490", "NYS-RPTL §425(2)", or "EXT:private housing finance law:42"
    resolution: str          # exact | section | external | relative | unresolved
    candidates: list[str] = field(default_factory=list)   # every target of a disjunction / the deeper cite wanted


_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
          "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_NUMBER_WORDS = set(_UNITS) | set(_TENS) | {"hundred", "thousand", "and"}


def words_to_int(s: str) -> int | None:
    """Spelled-out cardinal -> int. "four hundred ninety" -> 490, "sixty-five hundred nine" -> 6509,
    "one thousand eight hundred two" -> 1802. Plain digits pass through. Anything else -> None."""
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
            if prev in _UNITS:          # "two three" is not a number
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
        else:                           # thousand
            if current == 0:
                return None
            total += current * 1000
            current = 0
        prev = w
    return total + current


def _designator(tok: str) -> str | None:
    """One designator -> canonical text. "four hundred eighty-five-b" -> "485-b", "two-a" -> "2-a",
    "421-a" -> "421-a", "(iv)" -> "iv", "(b-1)" -> "b-1", "h" -> "h". None when unparseable."""
    tok = tok.strip().strip(",")
    m = re.fullmatch(r"\(([^()]+)\)", tok)
    if m:
        return m.group(1)
    if re.fullmatch(r"\d[\w.*]*(?:-[\w.]+)*", tok):
        return tok.lower()
    parts = tok.split("-")
    suffix = []
    while parts and parts[-1].isalpha() and parts[-1].lower() not in _NUMBER_WORDS:
        suffix.insert(0, parts.pop().lower())
    if not parts:                       # a bare letter like "h" in "subdivision h"
        return tok.lower() if len(suffix) == 1 and len(suffix[0]) <= 2 else None
    n = words_to_int("-".join(parts))
    if n is None:
        return None
    return "-".join([str(n)] + suffix)


def parse_section_ref(s: str) -> tuple[str | None, str | None]:
    """("490", None) for "section four hundred ninety [of this chapter]"; ("485", "b") for
    "section four hundred eighty-five-b"; ("421", "a") for "section 421-a". (None, None) when absent."""
    m = re.search(r"\bsections?\s+(.+?)(?:\s+of\b|,|\s+(?:and|or)\b|$)", s.strip(), re.I)
    if not m:
        return None, None
    d = _designator(m.group(1))
    if d is None:
        return None, None
    num, _, suffix = d.partition("-")
    return num, (suffix or None)


# ---- structure

_LEVEL = {"section": 0, "subdivision": 1, "paragraph": 2, "subparagraph": 3, "clause": 4, "item": 5}
_ABOVE = {"title", "article", "part", "chapter"}
_UNIT_RE = r"(items?|clauses?|subparagraphs?|paragraphs?|subdivisions?|sections?|titles?|articles?|parts?|chapters?)"
_FROM_RE = re.compile(r"^(?P<law>.+?) §(?P<sec>[^()]+)(?P<rest>(?:\([^()]*\))*)$")


def _ancestry(from_cite: str) -> tuple[str, list[str]] | None:
    """"NYS-RPTL §421-a(2)(b)" -> ("NYS-RPTL", ["421-a", "2", "b"])."""
    m = _FROM_RE.match((from_cite or "").strip())
    if not m:
        return None
    return m.group("law"), [m.group("sec")] + re.findall(r"\(([^()]*)\)", m.group("rest"))


def _fmt(law: str, path: list[str]) -> str:
    return f"{law} §{path[0]}" + "".join(f"({p})" for p in path[1:])


def _unit(word: str) -> str:
    w = word.lower()
    return w[:-1] if w.endswith("s") and w[:-1] in _LEVEL.keys() | _ABOVE else w


def _designators(text: str) -> list[list[str]] | None:
    """"one, two-a and three" -> [["1"], ["2-a"], ["3"]]; "2(a)" -> [["2", "a"]];
    "two through four" -> [["2"], ["3"], ["4"]]. Each entry is a path fragment."""
    text = re.sub(r"\b" + _UNIT_RE + r"\s+", "", text, flags=re.I)   # "section 406 or section 408"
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
        compound = re.fullmatch(r"(\w[\w-]*)((?:\([^()]+\))+)", piece)      # "2(a)"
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
    """"paragraph (a) of subdivision two of section 425" -> [("paragraph", [["a"]]), ("subdivision", [["2"]]),
    ("section", [["425"]])], innermost first. None when any segment is not "<unit> <designators>"."""
    out = []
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

_WORD = r"(?:(?!of\b)[\w,.'-]+\s+)"            # a law-name word: anything but "of"
_EXTERNAL_TAIL = re.compile(
    r"(?:^|\s+of\s+)(?:the\s+)?(?P<law>"
    r"laws of the united states"
    r"|internal revenue code(?: of [\w\s-]+)?"
    r"|administrative code of the city of new york"
    r"|laws of [\w\s-]+?(?:,\s*as amended)?(?:\s+that added this \w+)?"
    r"|constitution"
    r"|" + _WORD + r"*?(?:law and rules|law(?: of [a-z\s-]+)?|acts?(?: of [\w\s-]+)?|zoning resolution)"
    r")$")


def _external(t: str) -> tuple[str, str] | None:
    """(law name, the reference text before it) when the reference names a law outside this chapter."""
    if re.search(r"\bthis (?:section|subdivision|paragraph|subparagraph|clause|article|title|part|chapter)\b", t) \
            and "laws of" not in t:
        return None
    if re.fullmatch(r"(?:any|other)\b.*\blaw", t):        # generic: "any other provision of law"
        return t, ""
    m = _EXTERNAL_TAIL.search(t)
    if not m:
        return None
    law = m.group("law").strip()
    if law in ("act", "acts") or law.startswith("this "):
        return None
    return law, t[:m.start()].strip()


def _ext_section(head: str) -> str:
    if not head:
        return ""
    chain = _chain(head)
    if not chain:
        return ""
    secs = [c for c in chain if c[0] == "section"]
    if not secs:
        ch = [c for c in chain if c[0] == "chapter"]          # session laws: "chapter 892 of the laws of 1941"
        return f"chapter {ch[0][1][0][0]}" if ch else ""
    sec = secs[0][1][0][0]
    deeper = [c for c in chain if c[0] in _LEVEL and _LEVEL[c[0]] > 0]
    return sec + "".join(f"({c[1][0][0]})" for c in reversed(deeper))


# ---- resolution

def known_cites(con: sqlite3.Connection) -> set[str]:
    """Every provision.cite, for resolve(known=...)."""
    return {r[0] for r in con.execute("SELECT cite FROM provision")}


def _locate(law: str, path: list[str], known: Container[str] | None) -> tuple[str | None, str]:
    """(cite of deepest existing ancestor-or-self, exact|section|unresolved)."""
    if known is None:
        return None, "unresolved"
    for depth in range(len(path), 0, -1):
        c = _fmt(law, path[:depth])
        if c in known:
            return c, "exact" if depth == len(path) else "section"
    return None, "unresolved"


def _expand(base: list[str], chain: list[tuple[str, list[list[str]]]]) -> list[list[str]]:
    """All paths: base + chain (outermost first), cartesian over disjunctions."""
    levels = [ds for _, ds in reversed(chain)]
    return [base + [p for frag in combo for p in frag] for combo in itertools.product(*levels)]


def _pick(law: str, paths: list[list[str]], known, resolution: str | None = None) -> Resolved:
    """Choose the first exact target, else the first with a section-level fallback, else unresolved.
    `resolution` overrides the computed label (relative references stay 'relative')."""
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


def resolve(from_cite: str, to_cite_text: str, law_default: str = "NYS-RPTL",
            known: Container[str] | None = None) -> Resolved:
    """Resolve one xref target. `known` is the set of existing provision cites (see known_cites); it decides
    exact vs section vs unresolved, and for relative refs picks the deepest existing ancestor as to_cite."""
    # lowercase everything except parenthesized designators: clause "(A)" and paragraph "(a)" are distinct
    t = re.sub(r"\([^()]*\)|[^()]+", lambda m: m.group(0) if m.group(0).startswith("(") else m.group(0).lower(),
               re.sub(r"\s+", " ", (to_cite_text or "").strip())).rstrip(".;")
    t = re.sub(r"^(?:the|former)\s+", "", t)
    anc = _ancestry(from_cite)
    law = anc[0] if anc else law_default

    if re.search(r"\bsuch law$", t):                   # the antecedent law is not in the reference text
        return Resolved(None, "unresolved", [])

    # rule 1: named external law (the real property tax law is this chapter, not external)
    ext = _external(t)
    if ext:
        name, head = ext
        if name in ("real property tax law",):
            t = head
        else:
            return Resolved(f"EXT:{name}:{_ext_section(head)}", "external", [])

    # split off the anchor: "... of this subdivision", "this section", "... of such law"
    anchor, body = None, t
    m = re.search(r"(?:^|\s+of\s+|\s+(?:to|pursuant to|that added)\s+)this (\w+)$", t)
    if m:
        anchor, body = _unit(m.group(1)), t[:m.start()].strip()

    chain = _chain(body) if body else []
    if chain is None:
        # unparseable lead text with a "this <unit>" anchor ("any other provisions of this section")
        if anchor in _LEVEL and anc and len(anc[1]) > _LEVEL[anchor]:
            return _pick(law, [anc[1][:_LEVEL[anchor] + 1]], known, "relative")
        if anchor:
            return Resolved(None, "relative", [])
        return Resolved(None, "unresolved", [])

    has_section = any(u == "section" for u, _ in chain)
    if has_section:
        # rule 3 (+4): "of this chapter/article/title" or no anchor with a section number -> same law
        if anchor in _LEVEL:                       # "section 5 of this subdivision" is nonsense
            return Resolved(None, "unresolved", [])
        inner = [c for c in chain if c[0] in _LEVEL]
        if any(c[0] in _ABOVE for c in chain[:chain.index(next(c for c in chain if c[0] == "section"))]):
            return Resolved(None, "unresolved", [])
        return _pick(law, _expand([], inner), known)

    if any(u in _ABOVE for u, _ in chain) or anchor in _ABOVE or anchor in ("act",):
        # structural units above section (articles, titles) have no provision rows: name every target, link none
        levels = [[f"{u} {d[0].upper()}" for d in ds] for u, ds in reversed(chain)]
        cands = [f"{law} " + " ".join(combo) for combo in itertools.product(*levels)] if chain else []
        return Resolved(None, "relative" if anchor else "unresolved", cands)

    # rule 2: relative to the from-provision's ancestry
    if not anc:
        return Resolved(None, "unresolved", [])
    if anchor is None:
        if not chain:
            return Resolved(None, "unresolved", [])
        anchor = "section"                          # bare "subdivision two" means of this section
    depth = _LEVEL[anchor] + 1
    if len(anc[1]) < depth:
        return Resolved(None, "unresolved", [])
    base = anc[1][:depth]
    if not chain:
        return _pick(law, [base], known, "relative")
    return _pick(law, _expand(base, chain), known, "relative")
