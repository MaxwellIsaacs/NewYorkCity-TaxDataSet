-- Fact projection: acris_master (ACRIS Real Property Master, bnx9-e6tj).
--
-- One app.fact row per (document, BBL) pair the document touches. The BBL
-- comes from real_property_legals (master has no BBL), normalized through
-- the single BBL authority app.normalize_bbl. Document-level attributes
-- (doc type / date / recorded date / amount) come from master.
--
-- source_pk = "<document_id>:<bbl>": a document can be recorded against many
-- BBLs (one legals row each) and app.fact.bbl is scalar with a UNIQUE
-- (source_dataset, source_pk), so the BBL is part of the key. Idempotent via
-- ON CONFLICT (source_dataset, source_pk).
--
-- source_row_url resolves the underlying Socrata row(s) by document id.
-- Payload is intentionally slim: doc type, doc date, recorded date, amount.
-- Richmond County (borough 5) is absent from ACRIS by construction.

INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT
    j.bbl,
    'acris_master',
    m.documentid || ':' || j.bbl,
    'https://data.cityofnewyork.us/resource/bnx9-e6tj.json?document_id=' || m.documentid,
    m.recordedfiled::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'document_id', m.documentid,
        'doc_type',    m.doctype,
        'doc_date',    m.docdate,
        'recorded_filed', m.recordedfiled,
        'doc_amount',  m.docamount,
        'crfn',        m.crfn
    ))
FROM (
    -- ACRIS master can carry duplicate documentid rows; collapse to one
    -- document so (documentid, bbl) -> source_pk stays unique per INSERT.
    SELECT DISTINCT ON (documentid)
        documentid, doctype, docdate, recordedfiled, docamount, crfn
    FROM public.real_property_master
    ORDER BY documentid, recordedfiled DESC NULLS LAST, docdate DESC NULLS LAST
) m
JOIN LATERAL (
    SELECT DISTINCT app.normalize_bbl(l.bbl) AS bbl
    FROM public.real_property_legals l
    WHERE l.documentid = m.documentid
      AND app.normalize_bbl(l.bbl) IS NOT NULL
) j ON true
ON CONFLICT (source_dataset, source_pk) DO UPDATE
SET bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
