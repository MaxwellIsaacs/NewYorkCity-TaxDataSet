-- Fact projection: oath_hearings (nycdb table public.oath_hearings).
-- The registry slug carries socrata_id rjte-hkhv, but nycdb downloads the
-- full OATH case-status dataset jz4z-kudi (superset; same family), so row
-- URLs point at jz4z-kudi where every loaded row actually resolves.
-- source_pk = ticket_number. Respondent NAME is the respondent-of-record
-- (as-charged, see app.dataset_caveats) and is surfaced; respondent ADDRESS
-- columns are deliberately not projected (may be a named human's home
-- address). respondentfirstname is kept for completeness but is always NULL
-- since upstream dropped the column. penalty_imposed is the authoritative
-- penalty (matches app.oath_by_bbl).
INSERT INTO app.fact
  (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (o.ticketnumber)
  app.normalize_bbl(o.bbl),
  'oath_hearings',
  o.ticketnumber,
  'https://data.cityofnewyork.us/resource/jz4z-kudi.json?ticket_number='
    || o.ticketnumber,
  o.violationdate::timestamptz,
  jsonb_strip_nulls(jsonb_build_object(
    'issuing_agency',          o.issuingagency,
    'violation_date',          o.violationdate,
    'hearing_date',            o.hearingdate,
    'hearing_status',          o.hearingstatus,
    'hearing_result',          o.hearingresult,
    'compliance_status',       o.compliancestatus,
    'decision_date',           o.decisiondate,
    'penalty_imposed',         o.penaltyimposed,
    'total_violation_amount',  o.totalviolationamount,
    'paid_amount',             o.paidamount,
    'additional_penalties_or_late_fees', o.additionalpenaltiesorlatefees,
    'balance_due',             o.balancedue,
    'respondent_first_name',   o.respondentfirstname,
    'respondent_last_name',    o.respondentlastname,
    'violation_description',   o.violationdescription,
    'charge_1_code',           o.charge1code,
    'charge_1_code_description', o.charge1codedescription
  ))
FROM public.oath_hearings o
WHERE o.ticketnumber IS NOT NULL
ORDER BY o.ticketnumber, o.hearingdate DESC NULLS LAST
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
  bbl              = EXCLUDED.bbl,
  source_row_url   = EXCLUDED.source_row_url,
  source_timestamp = EXCLUDED.source_timestamp,
  payload          = EXCLUDED.payload,
  ingested_at      = now();
