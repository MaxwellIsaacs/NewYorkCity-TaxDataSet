-- Fact projection: dob_complaints (eabe-havv, nycdb table public.dob_complaints).
-- Idempotent upsert into app.fact; source_pk = complaint_number. Upstream has
-- NO BBL (house number/street/BIN only), so bbl is NULL and downstream joins
-- go through payload->>'bin' (see app.dataset_caveats). Complaint numbers can
-- recur across DOB runs; DISTINCT ON keeps the most recent row per number.
INSERT INTO app.fact
  (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (c.complaintnumber)
  NULL::char(10),
  'dob_complaints',
  c.complaintnumber::text,
  'https://data.cityofnewyork.us/resource/eabe-havv.json?complaint_number='
    || c.complaintnumber::text,
  c.dateentered::timestamptz,
  jsonb_strip_nulls(jsonb_build_object(
    'status',             c.status,
    'date_entered',       c.dateentered,
    'complaint_category', c.complaintcategory,
    'unit',               c.unit,
    'disposition_date',   c.dispositiondate,
    'disposition_code',   c.dispositioncode,
    'inspection_date',    c.inspectiondate,
    'dob_run_date',       c.dobrundate,
    'bin',                c.bin,
    'house_number',       c.housenumber,
    'house_street',       c.housestreet,
    'zip_code',           c.zipcode,
    'community_board',    c.communityboard
  ))
FROM public.dob_complaints c
WHERE c.complaintnumber IS NOT NULL
ORDER BY c.complaintnumber,
         c.dobrundate DESC NULLS LAST,
         c.inspectiondate DESC NULLS LAST
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
  bbl              = EXCLUDED.bbl,
  source_row_url   = EXCLUDED.source_row_url,
  source_timestamp = EXCLUDED.source_timestamp,
  payload          = EXCLUDED.payload,
  ingested_at      = now();
