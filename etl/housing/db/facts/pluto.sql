-- Fact projection: pluto (DCP PLUTO, custom loader ingest/pluto.py, table
-- public.pluto).
--
-- One fact per (BBL, release version). The loaded release token (e.g.
-- '26v1') is read from app.dataset_freshness.socrata_id for the 'pluto' slug
-- (ingest/pluto.py records it there), falling back to the per-row pluto
-- 'version' column. source_pk = "<bbl>:<release>". source_row_url points at
-- the DCP PLUTO release/archive page (PLUTO is not a Socrata row feed).
--
-- Payload is the slim land-use slice the app uses: residential unit count,
-- year built, building class, lot area, plus assessed/exempt totals carried
-- by PLUTO for cross-checking RPAD.
WITH rel AS (
  SELECT COALESCE(
           (SELECT socrata_id FROM app.dataset_freshness
            WHERE dataset_slug = 'pluto'),
           'unknown'
         ) AS version
)
INSERT INTO app.fact
  (bbl, source_dataset, source_pk, source_row_url, source_timestamp, payload)
SELECT
  p.bbl,
  'pluto',
  p.bbl || ':' || COALESCE(NULLIF(p.version, ''), rel.version),
  'https://www.nyc.gov/content/planning/pages/resources/datasets/'
    || 'mappluto-pluto-change',
  NULL::timestamptz,
  jsonb_strip_nulls(jsonb_build_object(
    'release',        rel.version,
    'unitsres',       p.unitsres,
    'unitstotal',     p.unitstotal,
    'yearbuilt',      NULLIF(p.yearbuilt, 0),
    'bldgclass',      p.bldgclass,
    'landuse',        p.landuse,
    'lotarea',        p.lotarea,
    'bldgarea',       p.bldgarea,
    'numbldgs',       p.numbldgs,
    'assessland',     p.assessland,
    'assesstot',      p.assesstot,
    'exempttot',      p.exempttot
  ))
FROM public.pluto p
CROSS JOIN rel
WHERE p.bbl IS NOT NULL
  AND app.normalize_bbl(p.bbl) IS NOT NULL
ON CONFLICT (source_dataset, source_pk) DO UPDATE SET
  bbl              = EXCLUDED.bbl,
  source_row_url   = EXCLUDED.source_row_url,
  source_timestamp = EXCLUDED.source_timestamp,
  payload          = EXCLUDED.payload,
  ingested_at      = now();
