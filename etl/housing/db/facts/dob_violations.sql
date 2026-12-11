-- Fact projection: dob_violations (3h2n-5cm9, nycdb table public.dob_violations).
-- Idempotent upsert into app.fact; source_pk = ISN_DOB_BIS_VIOL (the dataset's
-- stable internal sequence number). bbl comes from nycdb's derived bbl column
-- (boro+block+lot), re-validated through app.normalize_bbl. DISTINCT ON guards
-- against upstream pk duplication (keeps the most recently issued row).
INSERT INTO app.fact
  (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (v.isndobbisviol)
  app.normalize_bbl(v.bbl),
  'dob_violations',
  v.isndobbisviol,
  'https://data.cityofnewyork.us/resource/3h2n-5cm9.json?isn_dob_bis_viol='
    || v.isndobbisviol,
  v.issuedate::timestamptz,
  jsonb_strip_nulls(jsonb_build_object(
    'violation_number',     v.violationnumber,
    'violation_type',       v.violationtype,
    'violation_type_code',  v.violationtypecode,
    'violation_category',   v.violationcategory,
    'issue_date',           v.issuedate,
    'disposition_date',     v.dispositiondate,
    'disposition_comments', v.dispositioncomments,
    'description',          v.description,
    'ecb_number',           v.ecbnumber,
    'device_number',        v.devicenumber,
    'bin',                  v.bin,
    'house_number',         v.housenumber,
    'street',               v.street
  ))
FROM public.dob_violations v
WHERE v.isndobbisviol IS NOT NULL
ORDER BY v.isndobbisviol, v.issuedate DESC NULLS LAST
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
  bbl              = EXCLUDED.bbl,
  source_row_url   = EXCLUDED.source_row_url,
  source_timestamp = EXCLUDED.source_timestamp,
  payload          = EXCLUDED.payload,
  ingested_at      = now();
