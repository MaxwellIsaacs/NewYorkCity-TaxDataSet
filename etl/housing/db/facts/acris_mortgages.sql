-- Fact projection: acris_mortgages (ACRIS Mortgages, qjp4-ri2f).
--
-- acris_mortgages is the upstream filtered master view limited to mortgage
-- document classes; loaded via the generic socrata_direct path into the
-- all-text public.acris_mortgages table (columns: document_id, doc_type,
-- document_amt, document_date, recorded_datetime, crfn, ...). It has no BBL,
-- so BBL is joined from real_property_legals on document id and normalized
-- via app.normalize_bbl. One app.fact per (mortgage document, BBL).
--
-- source_pk = "<document_id>:<bbl>". Idempotent via ON CONFLICT
-- (source_dataset, source_pk). Payload is slim: doc type, doc date, recorded
-- date, mortgage amount. Borrower (Party_1) names live in acris_parties /
-- app.latest_mortgage, not here.

-- Self-healing additive index for the document_id join below. The 3c01
-- migration also declares this index but skips it when acris_mortgages does
-- not yet exist at migrate time (raw tables are loader-owned); creating it
-- here (idempotently) guarantees it after the very first mortgages load.
CREATE INDEX IF NOT EXISTS acris_mortgages_document_id_idx
    ON public.acris_mortgages (document_id);

INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT
    j.bbl,
    'acris_mortgages',
    am.document_id || ':' || j.bbl,
    'https://data.cityofnewyork.us/resource/qjp4-ri2f.json?document_id=' || am.document_id,
    NULLIF(am.recorded_datetime, '')::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'document_id',   am.document_id,
        'doc_type',      am.doc_type,
        'doc_date',      NULLIF(am.document_date, ''),
        'recorded_filed', NULLIF(am.recorded_datetime, ''),
        'doc_amount',    NULLIF(am.document_amt, ''),
        'crfn',          NULLIF(am.crfn, '')
    ))
FROM (
    -- Collapse any duplicate document_id rows to one document so
    -- (document_id, bbl) -> source_pk stays unique per INSERT.
    SELECT DISTINCT ON (document_id)
        document_id, doc_type, document_date, recorded_datetime,
        document_amt, crfn
    FROM public.acris_mortgages
    ORDER BY document_id, recorded_datetime DESC NULLS LAST
) am
JOIN LATERAL (
    SELECT DISTINCT app.normalize_bbl(l.bbl) AS bbl
    FROM public.real_property_legals l
    WHERE l.documentid = am.document_id
      AND app.normalize_bbl(l.bbl) IS NOT NULL
) j ON true
ON CONFLICT (source_dataset, source_pk) DO UPDATE
SET bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
