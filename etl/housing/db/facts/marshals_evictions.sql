-- Fact projection: marshals_evictions (Socrata 6z8x-wfk4, custom loader into
-- public.marshals_evictions — all-text raw mirror + geocoded bbl char(10) /
-- geocode_confidence text).
--
-- source_pk = court index number + docket number (the docket is the stable
-- per-eviction key; some court_index_number values repeat across boroughs/
-- years, so we key on the pair to stay unique). bbl is the GEOCODED value
-- attached at ingest (NULL when geocoding failed — that is expected and
-- documented; the fact still lands).
--
-- LEGAL POSTURE: the source is tenant/respondent-redacted and this projection
-- keeps it that way — NO tenant name, NO respondent name, NO unit number is
-- surfaced. The eviction address is tied to a court DOCKET, not to a named
-- human, which is the point of the dataset; the marshal is an officer of the
-- court and is fine to surface. Slim payload only.
--
-- The custom loader DROPs+recreates marshals_evictions on every load, losing
-- migration 3e02's indexes; the DO block at the end re-creates them after the
-- load (this file runs as the post-load hook).
INSERT INTO app.fact
  (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (e.court_index_number, e.docket_number)
  e.bbl,
  'marshals_evictions',
  e.court_index_number || '/' || e.docket_number,
  'https://data.cityofnewyork.us/resource/6z8x-wfk4.json?docket_number='
    || e.docket_number,
  CASE WHEN e.executed_date ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'
       THEN e.executed_date::timestamptz END,
  jsonb_strip_nulls(jsonb_build_object(
    'executed_date',              left(e.executed_date, 10),
    'borough',                    e.borough,
    'residential_commercial_ind', e.residential_commercial_ind,
    'ejectment',                  e.ejectment,
    'eviction_possession',        e.eviction_possession,
    -- Marshal = officer of the court; OK to surface (NOT a tenant/respondent).
    'marshal_name',
      NULLIF(trim(coalesce(e.marshal_first_name, '') || ' '
                  || coalesce(e.marshal_last_name, '')), ''),
    'geocode_confidence',         e.geocode_confidence
  ))
FROM public.marshals_evictions e
WHERE e.docket_number IS NOT NULL
  AND e.court_index_number IS NOT NULL
ORDER BY e.court_index_number, e.docket_number, e.executed_date DESC NULLS LAST
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
  bbl              = EXCLUDED.bbl,
  source_row_url   = EXCLUDED.source_row_url,
  source_timestamp = EXCLUDED.source_timestamp,
  payload          = EXCLUDED.payload,
  ingested_at      = now();

-- Re-create the 3e02 indexes lost when the loader recreated the table.
DO $$
BEGIN
  IF to_regclass('public.marshals_evictions') IS NOT NULL THEN
    CREATE INDEX IF NOT EXISTS marshals_evictions_executed_date_idx
      ON public.marshals_evictions (executed_date);
    CREATE INDEX IF NOT EXISTS marshals_evictions_bbl_idx
      ON public.marshals_evictions (bbl);
  END IF;
END
$$;
