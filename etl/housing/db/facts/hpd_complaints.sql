-- Fact projection: hpd_complaints, from the combined raw table
-- public.hpd_complaints_and_problems (Socrata ygpa-z7cr; the spec-era
-- complaint dataset uwyv-629c is retired upstream).
--
-- The raw table has one row per PROBLEM; complaint-level facts are
-- de-duplicated here with DISTINCT ON (complaintid). Complaint-level
-- columns are constant across a complaint's problem rows; the newest
-- problemid is taken as the representative row, deterministically.
--
-- source_pk       = complaintid
-- source_row_url  = https://data.cityofnewyork.us/resource/ygpa-z7cr.json?complaintid=<pk>
--                   (resolves to the complaint's problem rows)
-- source_timestamp = complaintstatusdate, falling back to receiveddate
-- bbl: upstream bbl column, falling back to borough-name + block + lot.
INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (c.complaintid)
    COALESCE(
        app.normalize_bbl(c.bbl),
        app.normalize_bbl(
            CASE upper(c.borough)
                WHEN 'MANHATTAN' THEN '1'
                WHEN 'BRONX' THEN '2'
                WHEN 'BROOKLYN' THEN '3'
                WHEN 'QUEENS' THEN '4'
                WHEN 'STATEN ISLAND' THEN '5'
            END || '-' || c.block::text || '-' || c.lot::text
        )
    ),
    'hpd_complaints',
    c.complaintid::text,
    'https://data.cityofnewyork.us/resource/ygpa-z7cr.json?complaintid=' || c.complaintid::text,
    COALESCE(c.complaintstatusdate, c.receiveddate)::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'complaintid',            c.complaintid,
        'buildingid',             c.buildingid,
        'receiveddate',           c.receiveddate,
        'complaintstatus',        c.complaintstatus,
        'complaintstatusdate',    c.complaintstatusdate,
        'borough',                c.borough,
        'housenumber',            c.housenumber,
        'streetname',             c.streetname,
        'apartment',              c.apartment,
        'complaintanonymousflag', c.complaintanonymousflag,
        'problem_count',          count(*) OVER (PARTITION BY c.complaintid)
    ))
FROM public.hpd_complaints_and_problems AS c
WHERE c.complaintid IS NOT NULL
ORDER BY c.complaintid, c.problemid DESC NULLS LAST
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
    bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
