-- Fact projection: acris_parties (ACRIS Real Property Parties, 636b-3b5g).
--
-- Parties carry no BBL; it is joined from real_property_legals on document
-- id and normalized via app.normalize_bbl. We project one app.fact per
-- (document, BBL, party) tuple.
--
-- source_pk = "<document_id>:<bbl>:<party_seq>". ACRIS parties have no native
-- sequence column, so party_seq is a deterministic ordinal assigned per
-- document by (party_type, name, address_1, zip) — stable across reloads of
-- the same upstream rows. Idempotent via ON CONFLICT (source_dataset,
-- source_pk).
--
-- PRIVACY: payload carries only the party NAME (as recorded on the
-- instrument) and the party_type role. Party address fields (address_1/2,
-- city, state, zip) are deliberately NOT projected — name + role suffice for
-- v1 and we never surface a named human's address beyond what is strictly
-- the recorded instrument's subject. Party names are as-recorded, unverified.

INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT
    j.bbl,
    'acris_parties',
    p.documentid || ':' || j.bbl || ':' || p.party_seq,
    'https://data.cityofnewyork.us/resource/636b-3b5g.json?document_id=' || p.documentid,
    NULL::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'document_id', p.documentid,
        'party_type',  p.partytype,
        'name',        p.name
    ))
FROM (
    SELECT
        pp.documentid,
        pp.partytype,
        pp.name,
        row_number() OVER (
            PARTITION BY pp.documentid
            ORDER BY pp.partytype, pp.name, pp.address1, pp.zip
        ) AS party_seq
    FROM public.real_property_parties pp
) p
JOIN LATERAL (
    SELECT DISTINCT app.normalize_bbl(l.bbl) AS bbl
    FROM public.real_property_legals l
    WHERE l.documentid = p.documentid
      AND app.normalize_bbl(l.bbl) IS NOT NULL
) j ON true
ON CONFLICT (source_dataset, source_pk) DO UPDATE
SET bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
