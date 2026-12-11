-- Fact projection: hpd_registrations (Socrata tesw-yqqr).
--
-- source_pk       = registrationid (upstream stable key, unique per row)
-- source_row_url  = https://data.cityofnewyork.us/resource/tesw-yqqr.json?registrationid=<pk>
-- source_timestamp = lastregistrationdate (date the registration was filed)
-- bbl: nycdb-derived bbl column, falling back to boroid-block-lot.
INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT
    COALESCE(
        app.normalize_bbl(r.bbl),
        app.normalize_bbl(r.boroid::text || '-' || r.block::text || '-' || r.lot::text)
    ),
    'hpd_registrations',
    r.registrationid::text,
    'https://data.cityofnewyork.us/resource/tesw-yqqr.json?registrationid=' || r.registrationid::text,
    r.lastregistrationdate::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'registrationid',       r.registrationid,
        'buildingid',           r.buildingid,
        'boro',                 r.boro,
        'housenumber',          r.housenumber,
        'lowhousenumber',       r.lowhousenumber,
        'highhousenumber',      r.highhousenumber,
        'streetname',           r.streetname,
        'zip',                  r.zip,
        'bin',                  r.bin,
        'communityboard',       r.communityboard,
        'lastregistrationdate', r.lastregistrationdate,
        'registrationenddate',  r.registrationenddate
    ))
FROM (
    -- defensive de-dup: registrationid is upstream-unique, but a duplicate
    -- would abort the whole upsert (ON CONFLICT row affected twice)
    SELECT DISTINCT ON (registrationid) *
    FROM public.hpd_registrations
    ORDER BY registrationid, lastregistrationdate DESC NULLS LAST
) AS r
WHERE r.registrationid IS NOT NULL
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
    bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
