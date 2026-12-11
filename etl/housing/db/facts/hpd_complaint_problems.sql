-- Fact projection: hpd_complaint_problems, from the combined raw table
-- public.hpd_complaints_and_problems (Socrata ygpa-z7cr; the spec-era
-- problem dataset a2nx-4u46 is retired upstream). One fact per problem row.
--
-- source_pk       = problemid
-- source_row_url  = https://data.cityofnewyork.us/resource/ygpa-z7cr.json?problemid=<pk>
-- source_timestamp = problemstatusdate, falling back to receiveddate
-- bbl: upstream bbl column, falling back to borough-name + block + lot.
INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (p.problemid)
    COALESCE(
        app.normalize_bbl(p.bbl),
        app.normalize_bbl(
            CASE upper(p.borough)
                WHEN 'MANHATTAN' THEN '1'
                WHEN 'BRONX' THEN '2'
                WHEN 'BROOKLYN' THEN '3'
                WHEN 'QUEENS' THEN '4'
                WHEN 'STATEN ISLAND' THEN '5'
            END || '-' || p.block::text || '-' || p.lot::text
        )
    ),
    'hpd_complaint_problems',
    p.problemid::text,
    'https://data.cityofnewyork.us/resource/ygpa-z7cr.json?problemid=' || p.problemid::text,
    COALESCE(p.problemstatusdate, p.receiveddate)::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'problemid',            p.problemid,
        'complaintid',          p.complaintid,
        'receiveddate',         p.receiveddate,
        'type',                 p.type,
        'unittype',             p.unittype,
        'spacetype',            p.spacetype,
        'majorcategory',        p.majorcategory,
        'minorcategory',        p.minorcategory,
        'problemcode',          p.problemcode,
        'problemstatus',        p.problemstatus,
        'problemstatusdate',    p.problemstatusdate,
        'statusdescription',    p.statusdescription,
        'problemduplicateflag', p.problemduplicateflag,
        'apartment',            p.apartment
    ))
FROM public.hpd_complaints_and_problems AS p
WHERE p.problemid IS NOT NULL
ORDER BY p.problemid
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
    bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
