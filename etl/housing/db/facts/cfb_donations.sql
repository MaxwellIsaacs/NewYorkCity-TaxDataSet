-- Fact projection: cfb_donations (CFB "Follow the Money" bulk contributions).
--
-- One app.fact row per contribution record in public.cfb_contributions.
--
-- bbl             = NULL — donations are not parcel-bound.
-- source_dataset  = 'cfb_donations'
-- source_pk       = cfb_contributions.contribution_pk ('<cycle>:<rownum>')
-- source_row_url  = the CFB bulk-data download page for that cycle's file
--                   (stored per row by the loader as source_row_url).
-- source_timestamp = contribution date received.
-- payload: slim — donor display name, amount, date, recipient, cycle. NO
--          address fields are present in cfb_contributions, so none can leak
--          into the payload here.
--
-- Idempotent: ON CONFLICT (source_dataset, source_pk) DO UPDATE. Runs
-- automatically post-load by ingest/run.py.
INSERT INTO app.fact (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT
    NULL::char(10),
    'cfb_donations',
    c.contribution_pk,
    c.source_row_url,
    c.contrib_date::timestamptz,
    jsonb_strip_nulls(jsonb_build_object(
        'donor',     c.donor_name,
        'amount',    c.amnt,
        'date',      c.contrib_date,
        'recipient', c.recipname,
        'committee', c.committee,
        'cycle',     c.cycle
    ))
FROM public.cfb_contributions AS c
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
    bbl              = EXCLUDED.bbl,
    source_row_url   = EXCLUDED.source_row_url,
    source_timestamp = EXCLUDED.source_timestamp,
    payload          = EXCLUDED.payload,
    ingested_at      = now();
