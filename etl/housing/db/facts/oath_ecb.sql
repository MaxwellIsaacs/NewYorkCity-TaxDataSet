-- Fact projection: oath_ecb (a3tu-zh2h, socrata_direct table
-- public.oath_ecb_hearings — all-text columns).
-- source_pk = ticket_number. Upstream has NO violation_location_bbl and NO
-- respondent_first_name (full names live in respondent_last_name); the BBL
-- is derived here from the borough NAME + block + lot columns through
-- app.normalize_bbl (NULL whenever any part is missing/invalid, which is
-- common for DEP street tickets). Numeric fields are cast defensively
-- (the raw table is all text). Respondent ADDRESS columns are deliberately
-- not projected (may be a named human's home address).
--
-- The socrata_direct loader DROPs and recreates oath_ecb_hearings on every
-- load, losing migration 3b01's index; the DO block at the end re-creates
-- it after each successful load (this file runs as the post-load hook).
INSERT INTO app.fact
  (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (h.ticket_number)
  app.normalize_bbl(
    CASE upper(trim(h.violation_location_borough))
      WHEN 'MANHATTAN'     THEN '1'
      WHEN 'BRONX'         THEN '2'
      WHEN 'THE BRONX'     THEN '2'
      WHEN 'BROOKLYN'      THEN '3'
      WHEN 'QUEENS'        THEN '4'
      WHEN 'STATEN ISLAND' THEN '5'
    END
    || '-' || trim(h.violation_location_block_no)
    || '-' || trim(h.violation_location_lot_no)
  ),
  'oath_ecb',
  h.ticket_number,
  'https://data.cityofnewyork.us/resource/a3tu-zh2h.json?ticket_number='
    || h.ticket_number,
  -- violation_date is free text in the all-text raw table; cast only when it
  -- parses as a timestamp, else NULL (some rows carry blanks / junk).
  CASE WHEN h.violation_date ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'
       THEN h.violation_date::timestamptz END,
  jsonb_strip_nulls(jsonb_build_object(
    'issuing_agency',         h.issuing_agency,
    'violation_date',         h.violation_date,
    'hearing_date',           h.hearing_date,
    'hearing_status',         h.hearing_status,
    'hearing_result',         h.hearing_result,
    'compliance_status',      h.compliance_status,
    'decision_date',          h.decision_date,
    'penalty_imposed',
      CASE WHEN h.penalty_imposed ~ '^-?[0-9]+(\.[0-9]+)?$'
           THEN h.penalty_imposed::numeric END,
    'total_violation_amount',
      CASE WHEN h.total_violation_amount ~ '^-?[0-9]+(\.[0-9]+)?$'
           THEN h.total_violation_amount::numeric END,
    'paid_amount',
      CASE WHEN h.paid_amount ~ '^-?[0-9]+(\.[0-9]+)?$'
           THEN h.paid_amount::numeric END,
    'additional_penalties_or_late_fees',
      CASE WHEN h.additional_penalties_or_late_fees ~ '^-?[0-9]+(\.[0-9]+)?$'
           THEN h.additional_penalties_or_late_fees::numeric END,
    'balance_due',
      CASE WHEN h.balance_due ~ '^-?[0-9]+(\.[0-9]+)?$'
           THEN h.balance_due::numeric END,
    'respondent_last_name',   h.respondent_last_name,
    'violation_description',  h.violation_description,
    'charge_1_code',          h.charge_1_code,
    'charge_1_code_description', h.charge_1_code_description
  ))
FROM public.oath_ecb_hearings h
WHERE h.ticket_number IS NOT NULL
ORDER BY h.ticket_number, h.hearing_date DESC NULLS LAST
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
  bbl              = EXCLUDED.bbl,
  source_row_url   = EXCLUDED.source_row_url,
  source_timestamp = EXCLUDED.source_timestamp,
  payload          = EXCLUDED.payload,
  ingested_at      = now();

-- Re-create the 3b01 OATH index lost when the loader recreated the table
-- (guarded: only when the column actually exists).
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'oath_ecb_hearings'
      AND column_name = 'respondent_last_name'
  ) THEN
    CREATE INDEX IF NOT EXISTS oath_ecb_hearings_respondent_last_name_idx
      ON public.oath_ecb_hearings (respondent_last_name);
  END IF;
END
$$;
