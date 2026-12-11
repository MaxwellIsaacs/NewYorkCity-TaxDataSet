-- Fact projection: dof_rpad (DOF RPAD valuations, Socrata 8y4t-faws, nycdb
-- table public.dof_property_valuation_and_assessments).
--
-- One fact per (BBL, assessment year). source_pk = "<bbl>:<year>".
-- source_row_url resolves the underlying Socrata row(s) by parid + year.
-- Payload is the slim current-roll valuation: tax class, assessed (actual)
-- total, market total, and the TOTAL exempt value (program breakdown lives
-- in app.bbl_tax, sourced from the exemption-detail companion load).
--
-- The 8y4t-faws dataset is the LIVE tax-classes-1-4 valuation file; the old
-- frozen RPAD id (see ingest/datasets.yml) is never referenced here.
INSERT INTO app.fact
  (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT DISTINCT ON (app.normalize_bbl(r.bbl), r.year)
  app.normalize_bbl(r.bbl),
  'dof_rpad',
  app.normalize_bbl(r.bbl) || ':' || r.year::text,
  'https://data.cityofnewyork.us/resource/8y4t-faws.json?parid='
    || r.parid || '&year=' || r.year::text,
  make_timestamptz(r.year::int, 1, 1, 0, 0, 0, 'UTC'),
  jsonb_strip_nulls(jsonb_build_object(
    'year',            r.year,
    'tax_class',       left(NULLIF(r.curtaxclass, ''), 1),
    'assessed_total',  r.curacttot,
    'assessed_land',   r.curactland,
    'market_total',    r.curmkttot,
    'exempt_total',    r.curactextot,
    'taxable_total',   r.curtxbtot,
    'bldg_class',      r.bldg_class,
    'owner',           r.owner,
    'units',           r.units,
    'year_built',      r.yrbuilt
  ))
FROM public.dof_property_valuation_and_assessments r
WHERE app.normalize_bbl(r.bbl) IS NOT NULL
  AND r.year IS NOT NULL
ORDER BY app.normalize_bbl(r.bbl), r.year, r.parid
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
  bbl              = EXCLUDED.bbl,
  source_row_url   = EXCLUDED.source_row_url,
  source_timestamp = EXCLUDED.source_timestamp,
  payload          = EXCLUDED.payload,
  ingested_at      = now();
