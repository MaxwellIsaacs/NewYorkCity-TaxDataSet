"""SQL building blocks for ACRIS signatory enrichment (task 5.a).

Single source of truth for the queries the enrichment run executes. Kept
separate from ``run.py`` so the BBL-set, signatory-collection and fact-linkage
SQL can be read and tested in isolation.

The chain:

  1. ``PORTFOLIO_BBL_SQL`` — the (portfolio_id, bbl) pairs HPD's task-4.a graph
     produced. Identical BBL derivation to ``etl.portfolio.rebuild`` (the
     distinct parent-registration BBLs of each portfolio's owner-role contact
     rows, normalized via ``app.normalize_bbl``). A BBL can appear under more
     than one portfolio_id; that is exactly the signal we mine.

  2. ``SIGNATORIES_SQL`` — for every such BBL, the deed grantees
     (``app.latest_deed`` Party_2) and mortgage borrowers
     (``app.latest_mortgage`` Party_1), each carried with the supporting
     ``app.fact`` (``acris_parties``) ``fact_id`` so every downstream candidate
     is provenance-backed. Staten-Island sentinel rows
     (``excluded_richmond_county``) and NULL party names are dropped here.
"""

from __future__ import annotations

# Owner-role contact types whose registration BBLs define a portfolio's
# footprint — byte-identical to ``etl.portfolio.sql.OWNER_TYPES`` (4.a contract).
OWNER_TYPES = ("HeadOfficer", "IndividualOwner", "CorporateOwner", "JointOwner")


# (portfolio_id, bbl): the distinct parent-registration BBLs of each
# portfolio's owner-role contact rows. Mirrors etl.portfolio.rebuild's
# app_portfolio_bbl derivation so 5.a and 4.a agree on a portfolio's footprint.
PORTFOLIO_BBL_SQL = """
SELECT DISTINCT c.portfolio_id, r.bbl
FROM public.hpd_contacts c
JOIN (
    SELECT DISTINCT ON (registrationid) registrationid, bbl, boroid, block, lot
    FROM public.hpd_registrations
    ORDER BY registrationid, lastregistrationdate DESC NULLS LAST
) raw ON raw.registrationid = c.registrationid
CROSS JOIN LATERAL (
    SELECT app.normalize_bbl(
        COALESCE(raw.bbl,
            raw.boroid::text || '-' || raw.block::text || '-' || raw.lot::text)
    ) AS bbl
) r
WHERE c.portfolio_id IS NOT NULL
  AND c.type = ANY(%(owner_types)s)
  AND r.bbl IS NOT NULL
"""


# Per BBL: deed grantees + mortgage borrowers, each linked to the supporting
# acris_parties fact. The ACRIS latest_* functions return one row per party
# (party fields NULL when the document has no recorded parties) plus the
# Staten-Island sentinel for borough-5 BBLs — both filtered out here.
#
# fact_id linkage: the latest_* functions assign their OWN per-party ordinal
# (party_seq) that counts only one party_type and orders differently from the
# acris_parties fact's party_seq, so the two seqs are NOT interchangeable. The
# stable join key is instead (document_id, bbl, name): an acris_parties fact's
# payload carries document_id + name, and the fact.bbl is the same normalized
# BBL the function was called with. We pick the matching fact of the right
# party_type (2=grantee for deeds, 1=borrower for mortgages). A LEFT JOIN keeps
# the signatory even if its fact row is absent (the projection may lag ingest);
# rows with a NULL fact_id are reported and excluded from candidate evidence so
# every recorded candidate stays fact-backed.
SIGNATORIES_SQL = """
WITH bbls AS (
    SELECT DISTINCT bbl FROM app_enrich_portfolio_bbl
),
deed AS (
    SELECT b.bbl, 'deed_grantee' AS party_role, '2' AS party_type,
           d.document_id, d.doc_type, d.party_name
    FROM bbls b
    CROSS JOIN LATERAL app.latest_deed(b.bbl) d
    WHERE d.excluded_richmond_county = false
      AND d.party_name IS NOT NULL
),
mtge AS (
    SELECT b.bbl, 'mortgage_borrower' AS party_role, '1' AS party_type,
           m.document_id, m.doc_type, m.party_name
    FROM bbls b
    CROSS JOIN LATERAL app.latest_mortgage(b.bbl) m
    WHERE m.excluded_richmond_county = false
      AND m.party_name IS NOT NULL
),
sig AS (
    SELECT * FROM deed
    UNION ALL
    SELECT * FROM mtge
)
SELECT
    s.bbl,
    s.party_role,
    s.document_id,
    s.doc_type,
    s.party_name,
    f.fact_id
FROM sig s
LEFT JOIN LATERAL (
    SELECT f.fact_id
    FROM app.fact f
    WHERE f.source_dataset = 'acris_parties'
      AND f.bbl = s.bbl
      AND f.payload->>'document_id' = s.document_id
      AND f.payload->>'name' = s.party_name
      AND f.payload->>'party_type' = s.party_type
    ORDER BY f.fact_id
    LIMIT 1
) f ON true
"""


# Resolve a normalized name to an existing app.person via trigram similarity.
# The ONE sanctioned fuzzy step. Picks the single best match at or above the
# threshold (ties broken by lowest person_id for determinism).
BEST_PERSON_MATCH_SQL = """
SELECT person_id, normalized_name, similarity(normalized_name, %(name)s) AS sim
FROM app.person
WHERE normalized_name %% %(name)s
  AND similarity(normalized_name, %(name)s) >= %(threshold)s
ORDER BY sim DESC, person_id ASC
LIMIT 1
"""


# Idempotent insert of a new ACRIS-sourced person. source_pk is the normalized
# name (a stable signatory reference derived from the instrument). Returns the
# person_id whether the row was just inserted or already existed.
INSERT_PERSON_SQL = """
INSERT INTO app.person (normalized_name, display_name, source_dataset, source_pk)
VALUES (%(norm)s, %(display)s, 'acris', %(norm)s)
ON CONFLICT (normalized_name, source_dataset, source_pk) DO UPDATE
    SET normalized_name = EXCLUDED.normalized_name
RETURNING person_id
"""


# Resolve an entity name to app.entity (route obvious entities here instead of
# app.person). Match on the designator-stripped normalized entity name.
ENTITY_MATCH_SQL = """
SELECT entity_id
FROM app.entity
WHERE normalized_name = %(norm_entity)s
ORDER BY entity_id ASC
LIMIT 1
"""


# Idempotent insert of an ACRIS-sourced entity (LLC/corp signatory whose name
# carried a legal designator). Mirrors INSERT_PERSON_SQL: source_pk is the
# designator-stripped normalized name. Returns entity_id either way.
INSERT_ENTITY_SQL = """
INSERT INTO app.entity (normalized_name, source_dataset, source_pk)
VALUES (%(norm)s, 'acris', %(norm)s)
ON CONFLICT (normalized_name, source_dataset, source_pk) DO UPDATE
    SET normalized_name = EXCLUDED.normalized_name
RETURNING entity_id
"""


# Idempotent upsert of a discovered merge candidate. The UNIQUE
# (person_id, portfolio_ids) key makes reruns a no-op-or-refresh; evidence is
# replaced so a rerun reflects current facts.
UPSERT_CANDIDATE_SQL = """
INSERT INTO app.portfolio_merge_candidate (person_id, portfolio_ids, evidence)
VALUES (%(person_id)s, %(portfolio_ids)s, %(evidence)s::jsonb)
ON CONFLICT (person_id, portfolio_ids) DO UPDATE
    SET evidence = EXCLUDED.evidence
RETURNING id, (xmax = 0) AS inserted
"""
