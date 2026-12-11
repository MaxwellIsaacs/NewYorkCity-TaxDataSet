-- Fact projection: hpd_contacts (Socrata feu5-w2e2; the LLC-piercing table).
--
-- source_pk       = registrationcontactid (upstream key)
-- source_row_url  = https://data.cityofnewyork.us/resource/feu5-w2e2.json?registrationcontactid=<pk>
-- source_timestamp = the parent registration's lastregistrationdate (the
--                    contact row itself carries no timestamp)
-- bbl: via the parent registration (join on registrationid).
--
-- NOTE: registrationcontactid is NOT actually unique upstream — ~49k rows
-- share an id with one or more others (some ids recur >1000 times, a known
-- HPD export defect). DISTINCT ON (registrationcontactid) collapses each id
-- to a single deterministic representative (highest registrationid wins, then
-- ctid) so the ON CONFLICT upsert never touches the same target row twice.
--
-- Legal posture: the payload exposes BUSINESS address fields only — the
-- upstream table carries no residential address, and none may ever be added
-- here.
INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (c.registrationcontactid)
    COALESCE(
        app.normalize_bbl(r.bbl),
        app.normalize_bbl(r.boroid::text || '-' || r.block::text || '-' || r.lot::text)
    ),
    'hpd_contacts',
    c.registrationcontactid::text,
    'https://data.cityofnewyork.us/resource/feu5-w2e2.json?registrationcontactid=' || c.registrationcontactid::text,
    r.lastregistrationdate::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'registrationcontactid', c.registrationcontactid,
        'registrationid',        c.registrationid,
        'type',                  c.type,
        'contactdescription',    c.contactdescription,
        'corporationname',       c.corporationname,
        'title',                 c.title,
        'firstname',             c.firstname,
        'middleinitial',         c.middleinitial,
        'lastname',              c.lastname,
        'businesshousenumber',   c.businesshousenumber,
        'businessstreetname',    c.businessstreetname,
        'businessapartment',     c.businessapartment,
        'businesscity',          c.businesscity,
        'businessstate',         c.businessstate,
        'businesszip',           c.businesszip
    ))
FROM public.hpd_contacts AS c
LEFT JOIN (
    -- defensive de-dup: registrationid is upstream-unique, but a fan-out
    -- here would abort the whole upsert (ON CONFLICT row affected twice)
    SELECT DISTINCT ON (registrationid) *
    FROM public.hpd_registrations
    ORDER BY registrationid, lastregistrationdate DESC NULLS LAST
) AS r ON r.registrationid = c.registrationid
WHERE c.registrationcontactid IS NOT NULL
ORDER BY c.registrationcontactid, c.registrationid DESC NULLS LAST, c.ctid
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
    bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
