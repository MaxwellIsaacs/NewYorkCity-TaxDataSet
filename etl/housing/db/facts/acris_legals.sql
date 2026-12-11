-- Fact projection: acris_legals (ACRIS Real Property Legals, 8h5j-fqxa).
--
-- The legals table is the BBL carrier for ACRIS: one row per (document,
-- property) tie. We project one app.fact per distinct (document_id, BBL),
-- BBL normalized through app.normalize_bbl (the single authority).
--
-- source_pk = "<document_id>:<bbl>" (a document has many legals rows, one per
-- BBL). Idempotent via ON CONFLICT (source_dataset, source_pk). Payload is
-- slim: the recorded property type code and the subject-property street
-- (the property's own address, never a named human's home address).

INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (app.normalize_bbl(l.bbl), l.documentid)
    app.normalize_bbl(l.bbl),
    'acris_legals',
    l.documentid || ':' || app.normalize_bbl(l.bbl),
    'https://data.cityofnewyork.us/resource/8h5j-fqxa.json?document_id=' || l.documentid,
    NULL::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'document_id',   l.documentid,
        'property_type', l.propertytype,
        'street_number', l.streetnumber,
        'street_name',   l.streetname
    ))
FROM public.real_property_legals l
WHERE app.normalize_bbl(l.bbl) IS NOT NULL
ON CONFLICT (source_dataset, source_pk) DO UPDATE
SET bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
