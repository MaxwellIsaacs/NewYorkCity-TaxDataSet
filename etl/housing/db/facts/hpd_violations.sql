-- Fact projection: hpd_violations (Socrata wvxf-dwi5).
--
-- source_pk       = violationid (upstream stable key; unique-indexed by nycdb)
-- source_row_url  = https://data.cityofnewyork.us/resource/wvxf-dwi5.json?violationid=<pk>
-- source_timestamp = currentstatusdate (last status change), falling back to
--                    novissueddate then inspectiondate
-- bbl: upstream bbl column, falling back to boroid-block-lot.
INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT
    COALESCE(
        app.normalize_bbl(v.bbl),
        app.normalize_bbl(v.boroid::text || '-' || v.block::text || '-' || v.lot::text)
    ),
    'hpd_violations',
    v.violationid::text,
    'https://data.cityofnewyork.us/resource/wvxf-dwi5.json?violationid=' || v.violationid::text,
    COALESCE(v.currentstatusdate, v.novissueddate, v.inspectiondate)::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'violationid',           v.violationid,
        'class',                 v.class,
        'novtype',               v.novtype,
        'novdescription',        v.novdescription,
        'ordernumber',           v.ordernumber,
        'violationstatus',       v.violationstatus,
        'currentstatus',         v.currentstatus,
        'currentstatusdate',     v.currentstatusdate,
        'inspectiondate',        v.inspectiondate,
        'approveddate',          v.approveddate,
        'novissueddate',         v.novissueddate,
        'certifieddate',         v.certifieddate,
        'originalcorrectbydate', v.originalcorrectbydate,
        'newcorrectbydate',      v.newcorrectbydate,
        'apartment',             v.apartment,
        'story',                 v.story,
        'rentimpairing',         v.rentimpairing
    ))
FROM public.hpd_violations AS v
WHERE v.violationid IS NOT NULL
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
    bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
