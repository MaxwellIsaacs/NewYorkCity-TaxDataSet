-- Fact projection: hpd_litigations (Socrata 59kj-x8nc).
--
-- source_pk       = litigationid (upstream stable key)
-- source_row_url  = https://data.cityofnewyork.us/resource/59kj-x8nc.json?litigationid=<pk>
-- source_timestamp = caseopendate
-- bbl: upstream bbl column, falling back to boro-block-lot (boro is the
--      borough digit in this dataset).
--
-- Respondent is the named defendant in an HPD-initiated case (typically the
-- owner or managing agent) — a public court record, not a tenant.
INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (l.litigationid)
    COALESCE(
        app.normalize_bbl(l.bbl),
        app.normalize_bbl(l.boro::text || '-' || l.block::text || '-' || l.lot::text)
    ),
    'hpd_litigations',
    l.litigationid::text,
    'https://data.cityofnewyork.us/resource/59kj-x8nc.json?litigationid=' || l.litigationid::text,
    l.caseopendate::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'litigationid',        l.litigationid,
        'buildingid',          l.buildingid,
        'casetype',            l.casetype,
        'caseopendate',        l.caseopendate,
        'casestatus',          l.casestatus,
        'openjudgement',       l.openjudgement,
        'findingofharassment', l.findingofharassment,
        'findingdate',         l.findingdate,
        'penalty',             l.penalty,
        'respondent',          l.respondent,
        'housenumber',         l.housenumber,
        'streetname',          l.streetname
    ))
FROM public.hpd_litigations AS l
WHERE l.litigationid IS NOT NULL
ORDER BY l.litigationid
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
    bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
