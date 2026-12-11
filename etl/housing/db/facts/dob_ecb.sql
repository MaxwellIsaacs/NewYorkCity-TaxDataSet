-- Fact projection: dob_ecb (6bgk-3dad, nycdb table public.ecb_violations).
-- Idempotent upsert into app.fact; source_pk = ISN_DOB_BIS_EXTRACT (the
-- dataset's stable internal sequence number; the human-facing ticket key
-- ecb_violation_number rides in the payload). penalty_imposed maps the
-- upstream-misspelled column 'penalityimposed'. Respondent NAME is
-- respondent-of-record and is surfaced; respondent ADDRESS columns are
-- deliberately not projected (may be a named human's home address).
INSERT INTO app.fact
  (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (e.isndobbisextract)
  app.normalize_bbl(e.bbl),
  'dob_ecb',
  e.isndobbisextract,
  'https://data.cityofnewyork.us/resource/6bgk-3dad.json?isn_dob_bis_extract='
    || e.isndobbisextract,
  e.issuedate::timestamptz,
  jsonb_strip_nulls(jsonb_build_object(
    'ecb_violation_number',    e.ecbviolationnumber,
    'ecb_violation_status',    e.ecbviolationstatus,
    'dob_violation_number',    e.dobviolationnumber,
    'violation_type',          e.violationtype,
    'violation_description',   e.violationdescription,
    'severity',                e.severity,
    'aggravated_level',        e.aggravatedlevel,
    'issue_date',              e.issuedate,
    'served_date',             e.serveddate,
    'hearing_date',            e.hearingdate,
    'hearing_status',          e.hearingstatus,
    'certification_status',    e.certificationstatus,
    'respondent_name',         e.respondentname,
    'penalty_imposed',         e.penalityimposed,
    'amount_paid',             e.amountpaid,
    'balance_due',             e.balancedue,
    'infraction_code1',        e.infractioncode1,
    'section_law_description1', e.sectionlawdescription1,
    'bin',                     e.bin
  ))
FROM public.ecb_violations e
WHERE e.isndobbisextract IS NOT NULL
ORDER BY e.isndobbisextract, e.issuedate DESC NULLS LAST
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
  bbl              = EXCLUDED.bbl,
  source_row_url   = EXCLUDED.source_row_url,
  source_timestamp = EXCLUDED.source_timestamp,
  payload          = EXCLUDED.payload,
  ingested_at      = now();
