#!/usr/bin/env python3
"""Match a taxpayer profile (from IRS Form 13614-C intake) to free NYC resources.

Python port of the letspaytaxes.nyc TypeScript matcher. Pure functions, no network,
no storage. Intake data is only ever held in memory.

Hard filters (a resource is dropped, not just down-ranked):
  * undocumented taxpayers only see resources with eligibility.serves_undocumented
  * taxpayer age outside the resource's min/max
  * English proficiency not accepted by the resource
Soft signals add to a base score of 5. A resource scoring only the base is not a match.

Usage:
  python3 resource_matcher.py --demo
  python3 resource_matcher.py --form form.json [--resources path]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

DEFAULT_RESOURCES = Path(__file__).resolve().parents[2] / "datasets/tax_prep_and_aid/resources.json"
LANG_ISO = {"en": ["en"], "es": ["es"], "zh": ["zh-cmn", "zh-yue", "zh-taishan", "zh-fuzhou"]}
ETHNICITY = {
    "americanIndian": "american_indian_alaska_native", "asian": "asian",
    "blackAfricanAmerican": "black_african_american", "hispanicLatino": "hispanic_latino",
    "middleEasternNorthAfrican": "middle_eastern_north_african",
    "nativeHawaiianPacificIslander": "native_hawaiian_pacific_islander", "white": "white",
}
MARITAL = {"neverMarried": "never_married", "married": "married", "divorced": "divorced",
           "legallySeparated": "legally_separated", "widowed": "widowed"}
ENG_PROF = {"veryWell": "very_well", "well": "well", "notWell": "not_well", "notAtAll": "not_at_all"}
CRISIS_IDS = {"nyc-988", "nyc-mobile-crisis"}


def zip_to_borough(zip_code: str) -> str | None:
    try:
        n = int(str(zip_code)[:5])
    except ValueError:
        return None
    if 10001 <= n <= 10282: return "manhattan"
    if 10301 <= n <= 10314: return "staten_island"
    if 10451 <= n <= 10475: return "bronx"
    if 11201 <= n <= 11256: return "brooklyn"
    if 11004 <= n <= 11109 or 11351 <= n <= 11697: return "queens"
    return None


def age_from_dob(dob: str | None, today: date | None = None) -> int | None:
    """DOB as MM/DD/YYYY."""
    try:
        m, d, y = (int(x) for x in (dob or "").split("/"))
    except ValueError:
        return None
    t = today or date.today()
    return t.year - y - ((t.month, t.day) < (m, d))


def age_range(age: int) -> str:
    return "0-5" if age <= 5 else "6-12" if age <= 12 else "13-18" if age <= 18 else "18-64" if age <= 64 else "65+"


def extract_profile(form: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    g = lambda *ks, default=None: _dig(form, ks, default)
    lang = g("_meta", "language", default="en")
    checks = g("statusChecks", default={}) or {}
    if checks.get("usCitizen") in ("you", "both"):
        citizenship = "us_citizen"
    elif checks.get("onVisa") in ("you", "both"):
        citizenship = "visa"
    else:
        citizenship = "undocumented"
    deps = form.get("dependents") or []
    dep_ranges, parent_dep = set(), False
    for d in deps:
        a = age_from_dob(d.get("dateOfBirth"), today)
        if a is not None:
            dep_ranges.add(age_range(a))
        if str(d.get("relationship", "")).lower() == "parent":
            parent_dep = True
    eng = g("demographics", "englishConversation")
    marital = g("maritalInfo", "status", default="")
    return {
        "language": lang,
        "language_iso": LANG_ISO.get(lang, [lang]),
        "english_proficiency": ENG_PROF.get(eng) if eng else None,
        "borough": zip_to_borough(g("address", "zipCode", default="")),
        "age": age_from_dob(g("taxpayer", "dateOfBirth"), today),
        "citizenship": citizenship,
        "race_ethnicity": [ETHNICITY[r] for r in (g("demographics", "raceEthnicity", default=[]) or []) if r in ETHNICITY],
        "marital_status": MARITAL.get(marital, marital),
        "has_dependents": bool(deps),
        "dependent_age_ranges": dep_ranges,
        "has_parent_dependent": parent_dep,
        "has_disability": (g("demographics", "householdDisability") == "yes"
                           or checks.get("totallyDisabled", "no") != "no"
                           or g("income", "disabilityBenefits") == "yes"
                           or any(d.get("totallyDisabled") == "yes" for d in deps)),
        "is_veteran": g("demographics", "veteranStatus") == "yes",
    }


def _dig(d: Any, keys: tuple, default: Any) -> Any:
    for k in keys:
        if not isinstance(d, dict) or k not in d:
            return default
        d = d[k]
    return d


def score_resource(r: dict[str, Any], p: dict[str, Any]) -> tuple[int, list[str]] | None:
    m = r.get("13614c_match", {})
    # Hard filters
    if p["citizenship"] == "undocumented" and not r["eligibility"].get("serves_undocumented"):
        return None
    if p["age"] is not None:
        if m.get("taxpayer_age_min") is not None and p["age"] < m["taxpayer_age_min"]: return None
        if m.get("taxpayer_age_max") is not None and p["age"] > m["taxpayer_age_max"]: return None
    if p["english_proficiency"] and m.get("english_proficiency"):
        if p["english_proficiency"] not in m["english_proficiency"]: return None

    score, reasons = 5, []
    limited = p["english_proficiency"] in ("not_well", "not_at_all")
    if any(l == c or l.startswith(c + "-") for l in r.get("languages", []) for c in p["language_iso"]):
        score += 60 if limited else 30
        reasons.append("language")
    boroughs = r.get("borough", [])
    if p["borough"] and p["borough"] in boroughs:
        score += 20
        if len(boroughs) <= 2:
            score += 5
            reasons.append("borough")
    if len(boroughs) >= 5:
        score += 3
    if m.get("race_ethnicity") and p["race_ethnicity"] and set(m["race_ethnicity"]) & set(p["race_ethnicity"]):
        score += 15
        reasons.append("ethnicity")
    if m.get("has_dependents") and p["has_dependents"]:
        score += 15
        if m.get("dependent_age_range"):
            overlap = [a for a in m["dependent_age_range"] if a in p["dependent_age_ranges"]]
            score += 10 * len(overlap)
            if overlap: reasons.append("dependents")
        else:
            reasons.append("dependents")
    if m.get("has_parent_dependent") and p["has_parent_dependent"]:
        score += 15
        reasons.append("elder_care")
    if p["age"] is not None and p["age"] >= 60 and (m.get("taxpayer_age_min") or 0) >= 60:
        score += 10
        reasons.append("senior")
    if m.get("veteran_relevant") and p["is_veteran"]:
        score += 20
        reasons.append("veteran")
    if m.get("disability_relevant") and p["has_disability"]:
        score += 15
        reasons.append("disability")
    if m.get("marital_status") and p["marital_status"] in m["marital_status"]:
        score += 10  # no badge, too sensitive
    if p["citizenship"] == "undocumented" and r["eligibility"].get("serves_undocumented"):
        score += 5  # no badge, safety
    if r.get("cost") == "free":
        score += 3
    return score, reasons


def match_resources(profile: dict[str, Any], resources_path: str | Path = DEFAULT_RESOURCES) -> dict[str, list[dict]]:
    allr = json.loads(Path(resources_path).read_text())["resources"]
    crisis, mh, com = [], [], []
    for r in allr:
        if r["id"] in CRISIS_IDS:
            crisis.append({**_brief(r), "score": 100, "reasons": []})
            continue
        res = score_resource(r, profile)
        if res is None or res[0] <= 5:
            continue
        (mh if r["type"] == "mental_health" else com).append({**_brief(r), "score": res[0], "reasons": res[1]})
    key = lambda x: -x["score"]
    mh.sort(key=key); com.sort(key=key)
    return {"crisis": crisis, "mental_health": mh[:4], "community": com[:4]}


def _brief(r: dict[str, Any]) -> dict[str, Any]:
    return {k: r.get(k) for k in ("id", "name", "type", "address", "borough", "phone", "website", "languages", "cost", "hours")}


DEMO_FORM = {
    "_meta": {"language": "es"}, "address": {"zipCode": "11373"},
    "taxpayer": {"dateOfBirth": "03/14/1985"},
    "statusChecks": {"usCitizen": "no", "onVisa": "you", "totallyDisabled": "no"},
    "demographics": {"englishConversation": "notWell", "raceEthnicity": ["hispanicLatino"], "veteranStatus": "no"},
    "maritalInfo": {"status": "married"}, "income": {},
    "dependents": [{"dateOfBirth": "06/01/2019", "relationship": "child"}],
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--form", help="13614-C intake JSON (camelCase, see DEMO_FORM)")
    ap.add_argument("--resources", default=str(DEFAULT_RESOURCES))
    ap.add_argument("--demo", action="store_true", help="run against a built-in synthetic profile")
    a = ap.parse_args()
    if not (a.form or a.demo):
        ap.error("pass --form FILE or --demo")
    form = DEMO_FORM if a.demo else json.loads(Path(a.form).read_text())
    out = match_resources(extract_profile(form), a.resources)
    json.dump(out, sys.stdout, indent=2, ensure_ascii=False, default=list)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
