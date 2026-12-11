"""Address -> BBL + BIN via DCP Geosupport (function 1B).

Pure wrapper around ``python-geosupport``. No HTTP, no database — the
FastAPI layer in :mod:`geocoder.app` builds on this module.

Input normalization rules (see tests/geocoder/test_normalize.py):

- Queens hyphenated house numbers (``34-12 31st Ave``) pass through
  intact — the hyphen is never stripped.
- Borough may arrive as a name (``Manhattan``, ``Bklyn``, ``Staten
  Island``), an alias (``BK``, ``SI``), or a code (1-5), either embedded
  in the query string (comma-separated or trailing) or as a separate
  hint; it is normalized to the DCP borough code.
- A trailing ZIP code is used for disambiguation when no borough is
  given (Geosupport accepts ZIP in lieu of borough).
- Unit designators (``Apt 4B``, ``Suite 200``, ``#3``, ``2nd Fl``) are
  stripped before the call.

Confidence mapping:

- ``high`` — Geosupport return code 00 on the first attempt.
- ``medium`` — Geosupport applied corrections: return code 01
  (warning), or success after substituting a street name from
  Geosupport's own similar-names list.
- ``low`` — fallback heuristics: no borough/ZIP given and the address
  resolved in exactly one borough via a borough scan.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

BOROUGH_NAMES = {
    "1": "Manhattan",
    "2": "Bronx",
    "3": "Brooklyn",
    "4": "Queens",
    "5": "Staten Island",
}

# Alias (lowercase, normalized whitespace) -> borough code.
BOROUGH_ALIASES = {
    "manhattan": "1",
    "new york": "1",
    "new york city": "1",
    "mn": "1",
    "nyc": "1",
    "bronx": "2",
    "the bronx": "2",
    "bx": "2",
    "brooklyn": "3",
    "bklyn": "3",
    "brookln": "3",
    "bk": "3",
    "kings": "3",
    "kings county": "3",
    "queens": "4",
    "qns": "4",
    "qn": "4",
    "queens county": "4",
    "staten island": "5",
    "staten is": "5",
    "si": "5",
    "richmond": "5",
    "richmond county": "5",
    "1": "1",
    "2": "2",
    "3": "3",
    "4": "4",
    "5": "5",
}

# Tokens that are noise between the address and a trailing ZIP
# ("..., New York, NY 10118"): a bare state abbreviation / state name.
_STATE_TOKENS = {"ny", "n.y.", "new york state"}

_ZIP_RE = re.compile(r"^(\d{5})(?:-\d{4})?$")

# House number: digits, optional Queens hyphen segment, optional
# letter suffix and optional "1/2" (e.g. "34-12", "102A", "85 1/2").
_HOUSE_NUMBER_RE = re.compile(
    r"^(?P<hn>\d+(?:-\d+)?[A-Za-z]?(?:\s+1/2)?)\s+(?P<rest>\S.*)$"
)

# Unit designators stripped from the street tail.
_UNIT_RE = re.compile(
    r"\s+(?:#\s*\S+|apt\.?\s+\S+|apartment\s+\S+|unit\s+\S+|ste\.?\s+\S+"
    r"|suite\s+\S+|rm\.?\s+\S+|room\s+\S+|(?:\d+(?:st|nd|rd|th)?\s+)?"
    r"fl(?:oor)?\.?(?:\s+\d+\w*)?|bsmt|basement|ph\s*\d*\w*)\s*$",
    re.IGNORECASE,
)

_WS_RE = re.compile(r"\s+")

# GRC codes Geosupport uses for "street not recognized, here are
# similar names" (reason code A accompanies the list).
_SIMILAR_NAMES_GRC = {"EE", "11"}


class GeocodeError(Exception):
    """Geocoding failed; carries Geosupport return/reason codes."""

    def __init__(
        self,
        message: str,
        *,
        return_code: str | None = None,
        reason_code: str | None = None,
        input_address: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.return_code = return_code
        self.reason_code = reason_code
        self.input_address = input_address

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        parts = [self.message]
        if self.return_code:
            parts.append(f"[GRC {self.return_code}"
                         + (f"/{self.reason_code}]" if self.reason_code else "]"))
        return " ".join(parts)


@dataclass(frozen=True)
class GeocodeResult:
    """A successful geocode. ``bbl`` is the 10-char normalized form."""

    bbl: str
    bin: str
    normalized_address: str
    borough: str
    confidence: str  # "high" | "medium" | "low"


@dataclass(frozen=True)
class ParsedAddress:
    """Normalized pieces handed to Geosupport function 1B."""

    house_number: str
    street_name: str
    borough_code: str | None
    zip_code: str | None


def normalize_borough(value: str | int | None) -> str | None:
    """Borough name/alias/code -> DCP code ('1'-'5'), or None."""
    if value is None:
        return None
    key = _WS_RE.sub(" ", str(value).strip().lower()).rstrip(".,")
    return BOROUGH_ALIASES.get(key)


def parse_address(address: str, borough: str | int | None = None) -> ParsedAddress:
    """Split a free-form NYC address into Geosupport 1B inputs.

    ``borough`` is an optional out-of-band hint; an explicit hint wins
    over anything embedded in the string.
    """
    text = _WS_RE.sub(" ", (address or "").strip())
    if not text:
        raise GeocodeError("empty address", input_address=address)

    borough_code = normalize_borough(borough)
    zip_code: str | None = None

    # Peel trailing comma-separated parts: borough names, state noise,
    # ZIP codes ("34-12 31st Ave, Queens", "350 5th Ave, New York, NY 10118").
    parts = [p.strip() for p in text.split(",") if p.strip()]
    while len(parts) > 1:
        tail = parts[-1]
        tail_zip, tail_rest = _split_trailing_zip(tail)
        if tail_zip:
            zip_code = zip_code or tail_zip
            tail = tail_rest
            if not tail:
                parts.pop()
                continue
        code = normalize_borough(tail)
        if code is not None:
            borough_code = borough_code or code
            parts.pop()
            continue
        if tail.lower() in _STATE_TOKENS:
            parts.pop()
            continue
        if tail_zip:  # ZIP consumed but an unknown tail remains
            parts[-1] = tail
        break
    street_part = parts[0]

    # Trailing ZIP without a comma ("100 Gold St 10038").
    tail_zip, rest = _split_trailing_zip(street_part)
    if tail_zip and rest:
        zip_code = zip_code or tail_zip
        street_part = rest

    # Borough embedded without a comma ("34-12 31st Ave Queens").
    if borough_code is None:
        street_part, borough_code = _strip_trailing_borough(street_part)

    m = _HOUSE_NUMBER_RE.match(street_part)
    if not m:
        raise GeocodeError(
            "could not find a house number", input_address=address
        )
    house_number = m.group("hn")
    street_name = m.group("rest").strip(" ,")

    # Strip unit designators from the street tail (repeat to consume
    # "Apt 4B Fl 2"-style stacks).
    while True:
        stripped = _UNIT_RE.sub("", street_name)
        if stripped == street_name:
            break
        street_name = stripped
    street_name = street_name.strip(" ,")
    if not street_name:
        raise GeocodeError("no street name", input_address=address)

    return ParsedAddress(
        house_number=house_number,
        street_name=street_name,
        borough_code=borough_code,
        zip_code=zip_code,
    )


def _split_trailing_zip(text: str) -> tuple[str | None, str]:
    """Return (zip, rest) if ``text`` ends in a ZIP token, else (None, text)."""
    tokens = text.rsplit(" ", 1)
    m = _ZIP_RE.match(tokens[-1])
    if m:
        rest = tokens[0].strip(" ,") if len(tokens) == 2 else ""
        return m.group(1), rest
    return None, text


def _strip_trailing_borough(street_part: str) -> tuple[str, str | None]:
    """Strip a trailing borough alias ("... Ave Staten Island")."""
    tokens = street_part.split(" ")
    # Try two-word then one-word trailing aliases; require that a house
    # number AND at least one street token remain.
    for n in (3, 2, 1):
        if len(tokens) >= n + 2:
            candidate = " ".join(tokens[-n:])
            code = normalize_borough(candidate)
            # A bare trailing digit is a house/street artifact, not a borough.
            if code is not None and not candidate.isdigit():
                return " ".join(tokens[:-n]), code
    return street_part, None


def _extract_bbl(result: dict) -> str:
    raw = result.get("BOROUGH BLOCK LOT (BBL)") or {}
    if isinstance(raw, dict):
        raw = raw.get("BOROUGH BLOCK LOT (BBL)", "")
    bbl = str(raw).strip()
    if not (len(bbl) == 10 and bbl.isdigit() and bbl[0] in "12345"):
        raise GeocodeError(
            f"Geosupport returned malformed BBL {bbl!r}",
            return_code=str(result.get("Geosupport Return Code (GRC)") or ""),
        )
    return bbl


def _extract_bin(result: dict) -> str:
    raw = result.get(
        "Building Identification Number (BIN) of Input Address or NAP", ""
    )
    return str(raw).strip()


def _normalized_address(result: dict, parsed: ParsedAddress) -> tuple[str, str]:
    """Return (normalized_address, borough_name) from a 1B result."""
    house = str(
        result.get("House Number - Display Format") or parsed.house_number
    ).strip()
    street = str(
        result.get("First Street Name Normalized") or parsed.street_name
    ).strip()
    borough_name = str(result.get("First Borough Name") or "").strip().title()
    if not borough_name and parsed.borough_code:
        borough_name = BOROUGH_NAMES[parsed.borough_code]
    zip_code = str(result.get("ZIP Code") or "").strip()
    normalized = f"{house} {street}, {borough_name}".strip(", ")
    if zip_code:
        normalized = f"{normalized} {zip_code}"
    return normalized, borough_name


class Geocoder:
    """Address -> :class:`GeocodeResult` via Geosupport function 1B.

    ``client`` is injectable for tests; by default the DCP Geosupport
    library is loaded lazily on first use (requires the operator-provided
    GEOFILES / LD_LIBRARY_PATH environment).
    """

    def __init__(self, client=None) -> None:
        self._client = client

    @property
    def client(self):
        if self._client is None:
            from geosupport import Geosupport

            self._client = Geosupport()
        return self._client

    def loaded(self) -> bool:
        """True if the Geosupport library is (or can be) loaded."""
        try:
            return self.client is not None
        except Exception:
            return False

    def geocode(self, address: str, borough: str | int | None = None) -> GeocodeResult:
        parsed = parse_address(address, borough)

        if parsed.borough_code is not None or parsed.zip_code is not None:
            result, confidence = self._call_with_corrections(parsed, address)
        else:
            result, confidence = self._borough_scan(parsed, address)

        bbl = _extract_bbl(result)
        bin_ = _extract_bin(result)
        normalized, borough_name = _normalized_address(result, parsed)
        return GeocodeResult(
            bbl=bbl,
            bin=bin_,
            normalized_address=normalized,
            borough=borough_name,
            confidence=confidence,
        )

    # -- internals ----------------------------------------------------

    def _call_1b(self, parsed: ParsedAddress) -> dict:
        kwargs: dict[str, str] = {
            "house_number": parsed.house_number,
            "street_name": parsed.street_name,
        }
        if parsed.borough_code is not None:
            kwargs["borough_code"] = parsed.borough_code
        if parsed.zip_code is not None:
            kwargs["zip_code"] = parsed.zip_code
        return self.client["1B"](**kwargs)

    def _call_with_corrections(
        self, parsed: ParsedAddress, input_address: str
    ) -> tuple[dict, str]:
        """Call 1B; on a similar-names miss retry with Geosupport's own
        suggestion. Returns (result, confidence)."""
        from geosupport.error import GeosupportError

        try:
            result = self._call_1b(parsed)
        except GeosupportError as exc:
            retry = self._similar_name_retry(parsed, exc)
            if retry is not None:
                _raise_unless_ok(retry, input_address)
                return retry, "medium"
            raise _to_geocode_error(exc, input_address) from exc
        _raise_unless_ok(result, input_address)
        grc = str(result.get("Geosupport Return Code (GRC)") or "00")
        grc2 = str(result.get("Geosupport Return Code 2 (GRC 2)") or "00")
        return result, ("high" if grc == "00" and grc2 == "00" else "medium")

    def _similar_name_retry(self, parsed: ParsedAddress, exc) -> dict | None:
        """If Geosupport offered a similar-names list, retry once with
        the closest candidate."""
        from geosupport.error import GeosupportError

        result = getattr(exc, "result", None) or {}
        grc = str(result.get("Geosupport Return Code (GRC)") or "")
        names = result.get("List of Street Names") or []
        if grc not in _SIMILAR_NAMES_GRC or not names:
            return None
        match = difflib.get_close_matches(
            parsed.street_name.upper(), [n.upper() for n in names], n=1, cutoff=0.7
        )
        if not match:
            return None
        retry_parsed = ParsedAddress(
            house_number=parsed.house_number,
            street_name=match[0],
            borough_code=parsed.borough_code,
            zip_code=parsed.zip_code,
        )
        try:
            return self._call_1b(retry_parsed)
        except GeosupportError:
            return None

    def _borough_scan(
        self, parsed: ParsedAddress, input_address: str
    ) -> tuple[dict, str]:
        """No borough, no ZIP: try all five boroughs; unique hit -> low."""
        from geosupport.error import GeosupportError

        hits: list[tuple[str, dict]] = []
        first_error: GeosupportError | None = None
        for code in "12345":
            candidate = ParsedAddress(
                house_number=parsed.house_number,
                street_name=parsed.street_name,
                borough_code=code,
                zip_code=None,
            )
            try:
                result = self._call_1b(candidate)
                _raise_unless_ok(result, input_address)
                hits.append((code, result))
            except (GeosupportError, GeocodeError) as exc:
                if first_error is None:
                    first_error = exc
        if len(hits) == 1:
            return hits[0][1], "low"
        if len(hits) > 1:
            boroughs = ", ".join(BOROUGH_NAMES[c] for c, _ in hits)
            raise GeocodeError(
                f"ambiguous address: matches in {boroughs}; "
                "provide a borough or ZIP code",
                return_code="EE",
                input_address=input_address,
            )
        if isinstance(first_error, GeocodeError):
            raise first_error
        if first_error is not None:
            raise _to_geocode_error(first_error, input_address) from first_error
        raise GeocodeError("address not found", input_address=input_address)


def _raise_unless_ok(result: dict, input_address: str) -> None:
    """Function 1B reports the property-level (PAD) outcome in GRC 2;
    e.g. GRC 00 + GRC2 42 means the street exists but the address
    number is out of range. Treat any non-00/01 GRC as a failure."""
    for grc_key, reason_key, msg_key in (
        ("Geosupport Return Code (GRC)", "Reason Code", "Message"),
        ("Geosupport Return Code 2 (GRC 2)", "Reason Code 2", "Message 2"),
    ):
        grc = str(result.get(grc_key) or "00")
        if grc not in ("00", "01"):
            raise GeocodeError(
                str(result.get(msg_key) or "geocoding failed").strip()
                or "geocoding failed",
                return_code=grc,
                reason_code=str(result.get(reason_key) or "") or None,
                input_address=input_address,
            )


def _to_geocode_error(exc, input_address: str) -> GeocodeError:
    result = getattr(exc, "result", None) or {}
    message = str(
        result.get("Message") or (exc.args[0] if exc.args else "geocoding failed")
    ).strip()
    return GeocodeError(
        message,
        return_code=str(result.get("Geosupport Return Code (GRC)") or "") or None,
        reason_code=str(result.get("Reason Code") or "") or None,
        input_address=input_address,
    )
