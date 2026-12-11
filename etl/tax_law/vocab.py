"""Controlled vocabulary: map the reader's free-text claim kinds onto CLAIM_KINDS and merge term variants."""
from __future__ import annotations

import re
import sqlite3
import unicodedata

CLAIM_KINDS: tuple[str, ...] = (
    "definition", "scope", "eligibility", "exemption_grant", "exemption_scope", "condition", "limitation",
    "cap", "threshold", "schedule", "duration", "deadline", "procedure", "filing", "authority", "rulemaking",
    "obligation", "prohibition", "penalty", "interest", "lien", "override", "exception", "effective_date",
    "repeal", "termination", "valuation", "assessment", "summary", "other")

# Exact synonyms (after lowercase + separator normalisation), taken from the raw kinds seen in the live DB.
_SYNONYMS: dict[str, str] = {
    "exemption": "exemption_grant", "exemption_entitlement": "exemption_grant", "exemption_recognition": "exemption_grant",
    "exemption_effect": "exemption_grant", "civil_defense_exemption": "exemption_grant", "benefit": "exemption_grant",
    "exemption_scope": "exemption_scope", "exemption_extent": "exemption_scope", "partial_exemption_scope": "exemption_scope",
    "exemption_limit": "limitation", "exemption_cap": "cap", "exemption_schedule": "schedule",
    "exemption_period": "duration", "exemption_extension": "duration", "benefit_period": "duration",
    "tax_benefit_period": "duration", "requirement": "obligation", "duty": "obligation", "liability": "obligation",
    "personal_liability": "obligation", "prorata_liability": "obligation", "grant_of_authority": "authority",
    "authority_grant": "authority", "authorization": "authority", "power": "authority", "delegation": "authority",
    "enforcement_power": "authority", "enforcement_authority": "authority", "function_grant": "authority",
    "notwithstanding": "override", "scope_override": "override", "precedence": "override",
    "termination_condition": "termination", "cessation_condition": "termination", "revocation": "termination",
    "cancellation": "termination", "eligibility_loss": "termination", "eligibility_cessation": "termination",
    "effect_of_revocation": "termination", "repeal": "repeal", "amendment": "repeal",
    "eligibility_condition": "eligibility", "eligibility_conditions": "eligibility", "eligibility_requirement": "eligibility",
    "eligibility_test": "eligibility", "ineligibility": "eligibility", "eligibility_exclusion": "eligibility",
    "eligibility_limitation": "eligibility", "eligibility_limit": "eligibility", "eligibility_election": "eligibility",
    "eligibility_alternative": "eligibility", "eligibility_procedure": "procedure", "conditions": "condition",
    "condition_precedent": "condition", "precondition": "condition", "use_condition": "condition",
    "scope_limitation": "scope", "scope_limit": "scope", "scope_of_authority": "authority", "applicability": "scope",
    "applicability_limit": "scope", "definition_scope": "scope", "definition_exclusion": "definition",
    "definitions": "definition", "definition_by_reference": "definition", "exclusion": "exception", "carve_out": "exception",
    "exclusion_of_improvements": "exception", "exclusion_from_test": "exception", "restriction": "limitation",
    "limit": "limitation", "restricted_use": "limitation", "limit_cap": "cap", "floor": "threshold",
    "income_limit": "threshold", "income_condition": "condition", "population_range": "threshold",
    "timing": "deadline", "timing_rule": "deadline", "timing_requirement": "deadline", "date_limit": "deadline",
    "date_condition": "condition", "valuation_date": "effective_date", "effect_timing": "effective_date",
    "benefit_timing": "effective_date", "taxation_timing": "effective_date", "calculation": "valuation",
    "computation": "valuation", "computation_method": "valuation", "recomputation": "valuation", "method": "valuation",
    "basis": "valuation", "base_determination": "valuation", "default_value": "valuation", "valuation_method": "valuation",
    "valuation_rule": "valuation", "valuation_basis": "valuation", "value_schedule": "schedule", "tax_rate": "valuation",
    "special_rate": "valuation", "rate_selection": "valuation", "rate_application": "valuation", "fee": "obligation",
    "fee_authority": "authority", "interest_rate": "interest", "interest_calculation": "interest", "interest_start": "interest",
    "interest_accrual": "interest", "recording": "filing", "recordkeeping": "filing", "recording_requirement": "filing",
    "filing_requirement": "filing", "filing_method": "filing", "filing_form": "filing", "form_requirement": "filing",
    "subsequent_year_filing": "filing", "reporting": "filing", "reporting_content": "filing", "reporting_duty": "filing",
    "reporting_requirement": "filing", "assessment_roll": "assessment", "assessment_roll_recording": "assessment",
    "assessment_rule": "assessment", "assessment_method": "assessment", "assessment_basis": "assessment",
    "determination": "assessment", "determination_rule": "assessment", "procedural": "procedure",
    "procedural_requirement": "procedure", "procedural_delegation": "procedure", "application": "procedure",
    "application_procedure": "procedure", "application_requirement": "procedure", "application_content": "procedure",
    "approval": "procedure", "approval_procedure": "procedure", "approval_condition": "condition", "approval_authority": "authority",
    "notice": "procedure", "notice_requirement": "procedure", "notice_contents": "procedure", "notice_content": "procedure",
    "notification": "procedure", "certification": "procedure", "certification_requirement": "procedure",
    "inspection": "procedure", "inspection_power": "authority", "service_method": "procedure", "publication": "procedure",
    "posting": "procedure", "processing": "procedure", "referral": "procedure", "rulemaking_authority": "rulemaking",
    "rulemaking_power": "rulemaking", "rule": "rulemaking", "payment_obligation": "obligation", "payment_terms": "obligation",
    "payment_mechanism": "obligation", "payment_authority": "authority", "repayment": "obligation",
    "repayment_obligation": "obligation", "sanction": "penalty", "disqualification": "penalty", "enforcement": "authority",
    "remedy": "authority", "refund": "obligation", "duration_limit": "duration", "period": "duration", "benefit_reduction": "limitation",
    "phase_down": "schedule", "phase_down_schedule": "schedule", "phase_in_schedule": "schedule", "extended_schedule": "schedule",
    "alternative_schedule": "schedule", "alternative_table": "schedule", "extension": "duration", "renewal": "duration",
    "continuation": "duration", "continuation_condition": "condition", "status": "summary", "effect": "summary",
    "expected_effect": "summary", "consequence": "summary", "purpose": "summary", "policy": "summary",
    "policy_statement": "summary", "legislative_declaration": "summary", "contents": "summary", "content": "summary",
    "finding": "summary", "review": "summary", "interaction": "summary", "cross_reference": "summary",
    "text_structure": "other", "editorial_note": "other", "structure": "other", "statistics": "other", "severability": "other",
}

# Fallback: token -> kind. Tried on the last token (the head of an English compound), then the first, then any.
_TOKENS: dict[str, str] = {
    "definition": "definition", "scope": "scope", "eligibility": "eligibility", "exemption": "exemption_grant",
    "condition": "condition", "limitation": "limitation", "limit": "limitation", "restriction": "limitation",
    "cap": "cap", "ceiling": "cap", "threshold": "threshold", "schedule": "schedule", "duration": "duration",
    "period": "duration", "deadline": "deadline", "procedure": "procedure", "application": "procedure",
    "filing": "filing", "recording": "filing", "reporting": "filing", "authority": "authority", "power": "authority",
    "rulemaking": "rulemaking", "obligation": "obligation", "requirement": "obligation", "duty": "obligation",
    "prohibition": "prohibition", "bar": "prohibition", "penalty": "penalty", "sanction": "penalty",
    "interest": "interest", "lien": "lien", "override": "override", "notwithstanding": "override",
    "exception": "exception", "exclusion": "exception", "effective": "effective_date", "repeal": "repeal",
    "termination": "termination", "cessation": "termination", "revocation": "termination", "valuation": "valuation",
    "value": "valuation", "rate": "valuation", "assessment": "assessment", "summary": "summary",
}


def map_claim_kind(raw: str) -> str:
    """Deterministically map any raw kind string onto CLAIM_KINDS; unknown shapes become 'other'."""
    k = re.sub(r"[\s\-]+", "_", (raw or "").strip().lower()).strip("_")
    if k in CLAIM_KINDS:
        return k
    if "deadline" in k:
        return "deadline"
    if k in _SYNONYMS:
        return _SYNONYMS[k]
    toks = [t for t in k.split("_") if t]
    for t in ([toks[-1], toks[0]] if toks else []) + toks:
        for cand in (t, t[:-1] if t.endswith("s") else t):
            if cand in _TOKENS:
                return _TOKENS[cand]
    return "other"


# Variants seen in the live term list that normalisation alone cannot merge. Keys are in norm_term form.
ALIASES: dict[str, str] = {
    "assessed valuation": "assessed value",                    # 14 vs 21 uses
    "municipal corporation": "municipality",
    "tax exemption": "exemption",
    "real property taxation": "real property tax",
    "commissioner of finance": "finance commissioner",
    "tax collecting officer": "collecting officer",
    "eligible real property": "eligible property",
    "affordable housing unit": "affordable unit",
    "affordable new york housing program unit": "affordable unit",
    "affordable new york housing program affordable unit": "affordable unit",
    "pro rata tax credit": "pro rata exemption credit",
    "pro rata tax exemption credit": "pro rata exemption credit",
    "emergency tenant protection act of 1974": "emergency tenant protection act of nineteen seventy-four",
    "city with a population of more than one million": "city having a population of one million or more",
    "commercial, community facility and accessory use space": "commercial, community facility or accessory use space",
    "construction commenced": "commenced construction",
    "commencement of construction": "commenced construction",
    "effective date of the local law": "effective date of the local law or resolution",
    "applicable rate or rates of interest": "applicable rate of interest",
    "local law or resolution": "local law",
}

_ARTICLES = ("the ", "a ", "an ")
_NO_SINGULAR = {"arrears", "series", "news", "basis", "status", "analysis", "gas", "bus", "alias", "express", "business"}


def _singular(w: str) -> str:
    if w in _NO_SINGULAR or len(w) <= 3:
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("sses", "xes", "ches", "shes")):
        return w[:-2]
    if w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def norm_term(label: str) -> str:
    """Canonical lookup key for a term label (lowercase, no quotes/articles/trailing punctuation, singular head)."""
    s = unicodedata.normalize("NFKC", label or "")
    s = s.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"\s+", " ", s).strip().lower().strip(" \"'")
    s = s.rstrip(" .,;:").strip(" \"'")
    for art in _ARTICLES:
        if s.startswith(art):
            s = s[len(art):]
            break
    words = s.split(" ")
    if words and words[-1]:
        last = _singular(words[-1].rstrip(",;:"))
        words[-1] = "value" if last == "valuation" else last
    s = " ".join(words).strip()
    return ALIASES.get(s, s)


def canonicalise_terms(con: sqlite3.Connection, dry_run: bool = False) -> int:
    """Point term.canonical_id at the lowest-id term with the same norm_term. Returns rows changed."""
    rows = con.execute("SELECT id, label, norm_label, canonical_id FROM term ORDER BY id").fetchall()
    first: dict[str, int] = {}
    changed = 0
    for r in rows:
        want = first.setdefault(norm_term(r["label"] or r["norm_label"] or ""), r["id"])
        if r["canonical_id"] != want:
            changed += 1
            if not dry_run:
                con.execute("UPDATE term SET canonical_id=? WHERE id=?", (want, r["id"]))
    if not dry_run:
        con.commit()
    return changed


def normalise_claims(con: sqlite3.Connection, dry_run: bool = False) -> int:
    """Remap claim.kind values outside CLAIM_KINDS, preserving the original in kind_raw. Returns rows changed."""
    rows = con.execute("SELECT id, kind, kind_raw FROM claim").fetchall()
    changed = 0
    for r in rows:
        if r["kind"] in CLAIM_KINDS:
            continue
        changed += 1
        if not dry_run:
            con.execute("UPDATE claim SET kind_raw=?, kind=? WHERE id=?",
                        (r["kind_raw"] if r["kind_raw"] is not None else r["kind"], map_claim_kind(r["kind"] or ""), r["id"]))
    if not dry_run:
        con.commit()
    return changed
