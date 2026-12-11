-- Fact projection: 311_housing (Socrata erm2-nwe9, custom partitioned loader
-- into public.raw_311_housing — month RANGE-partitioned, all-text columns +
-- typed created_date).
--
-- source_pk = unique_key (the upstream service-request id; globally unique).
-- bbl is the upstream-supplied value, run through app.normalize_bbl so it
-- conflicts/joins consistently with every other dataset (NULL when missing or
-- not a valid 10-digit/​hyphenated BBL).
--
-- 311 is reporter-driven and duplicates the same condition under multiple
-- complaint types and multiple calls — this projection deliberately keeps
-- every service request as its own fact (deduped only by unique_key); counts
-- are of requests, not distinct defects (see the dataset caveat). No human
-- name or named-person address is present upstream, so none is projected.
--
-- Slim payload: complaint type, status, created date (+ a few cheap routing
-- fields). Resolution free-text is NOT projected (large, free-form).
INSERT INTO app.fact
  (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT
  app.normalize_bbl(r.bbl),
  '311_housing',
  r.unique_key,
  'https://data.cityofnewyork.us/resource/erm2-nwe9.json?unique_key='
    || r.unique_key,
  r.created_date,
  jsonb_strip_nulls(jsonb_build_object(
    'complaint_type', r.complaint_type,
    'descriptor',     r.descriptor,
    'status',         r.status,
    'created_date',   to_char(r.created_date, 'YYYY-MM-DD'),
    'borough',        r.borough,
    'agency',         r.agency
  ))
FROM public.raw_311_housing r
WHERE r.unique_key IS NOT NULL
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
  bbl              = EXCLUDED.bbl,
  source_row_url   = EXCLUDED.source_row_url,
  source_timestamp = EXCLUDED.source_timestamp,
  payload          = EXCLUDED.payload,
  ingested_at      = now();
