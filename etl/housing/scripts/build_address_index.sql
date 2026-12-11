-- Search v2 P1: app.address_index — all addressed NYC BBLs (ACRIS + HPD), condos per-unit.
-- Replaces app.rml_addr_search (P0, HPD-only). Rebuild when HPD/ACRIS refresh.
-- NORMALIZATION CONTRACT: the `norm` expression below MUST equal
-- src/lib/address.ts::normSqlExpr()/normalizeAddress(). Change one -> rebuild.
-- Run stepwise (each statement its own transaction) — disk on the box is tight.

\set ON_ERROR_STOP on
\timing on

-- Step 1: latest ACRIS address per BBL (unlogged interim; ~1.14M rows).
DROP TABLE IF EXISTS app.p1_acris_addr;
CREATE UNLOGGED TABLE app.p1_acris_addr AS
SELECT DISTINCT ON (borough, block, lot)
       borough, block, lot,
       (borough::text || lpad(block::text,5,'0') || lpad(lot::text,4,'0'))::char(10) AS bbl,
       nullif(btrim(streetnumber),'') AS streetnumber,
       btrim(streetname) AS streetname,
       nullif(btrim(unit),'') AS unit
FROM public.real_property_legals
WHERE streetname IS NOT NULL AND btrim(streetname) <> ''
  AND borough BETWEEN 1 AND 5 AND block > 0 AND lot > 0
ORDER BY borough, block, lot, goodthroughdate DESC NULLS LAST, documentid DESC;

CREATE INDEX p1_acris_addr_bbl ON app.p1_acris_addr (bbl);

-- Step 2: latest DEED per condo-unit BBL (unlogged interim).
DROP TABLE IF EXISTS app.p1_unit_deed;
CREATE UNLOGGED TABLE app.p1_unit_deed AS
SELECT DISTINCT ON (l.borough, l.block, l.lot)
       (l.borough::text || lpad(l.block::text,5,'0') || lpad(l.lot::text,4,'0'))::char(10) AS bbl,
       m.documentid, m.docdate
FROM public.real_property_legals l
JOIN public.real_property_master m USING (documentid)
WHERE m.doctype = 'DEED' AND l.lot >= 1001
  AND l.borough BETWEEN 1 AND 5 AND l.block > 0
ORDER BY l.borough, l.block, l.lot, m.docdate DESC NULLS LAST, m.documentid DESC;

-- Step 3: grantee (party type 2) names for those deeds.
DROP TABLE IF EXISTS app.p1_unit_owner;
CREATE UNLOGGED TABLE app.p1_unit_owner AS
SELECT d.bbl,
       string_agg(DISTINCT btrim(p.name), '; ') AS owner_name,
       max(d.docdate) AS owner_deed_date
FROM app.p1_unit_deed d
JOIN public.real_property_parties p ON p.documentid = d.documentid AND p.partytype = 2
WHERE p.name IS NOT NULL AND btrim(p.name) <> ''
GROUP BY d.bbl;

CREATE INDEX p1_unit_owner_bbl ON app.p1_unit_owner (bbl);

-- Step 4+: merged index (one row per bbl+address for rentals), condo owners,
-- building_bbl, indexes, cleanup.
DROP TABLE IF EXISTS app.address_index;
CREATE TABLE app.address_index AS
WITH boro_name(code, name) AS (
  VALUES (1,'MANHATTAN'),(2,'BRONX'),(3,'BROOKLYN'),(4,'QUEENS'),(5,'STATEN ISLAND')
),
merged AS (
  -- Registered rentals: one row per distinct (bbl, address) — a complex can
  -- register several house numbers on one BBL; all must stay searchable (P0 parity).
  SELECT DISTINCT h.bbl::char(10) AS bbl,
         nullif(btrim(h.housenumber),'') AS housenumber,
         nullif(btrim(h.streetname),'') AS streetname,
         nullif(btrim(h.boro),'') AS boro,
         'rental'::text AS kind, NULL::text AS unit
  FROM public.hpd_registrations_grouped_by_bbl h
  UNION ALL
  -- Everything else ACRIS knows an address for.
  SELECT a.bbl, a.streetnumber, a.streetname, bn.name,
         CASE WHEN a.lot >= 1001 THEN 'condo_unit' ELSE 'building' END, a.unit
  FROM app.p1_acris_addr a
  JOIN boro_name bn ON bn.code = a.borough
  WHERE NOT EXISTS (SELECT 1 FROM public.hpd_registrations_grouped_by_bbl h WHERE h.bbl = a.bbl)
)
SELECT m.bbl, m.housenumber, m.streetname, m.boro, m.kind, m.unit,
       NULL::char(10) AS building_bbl,
       o.owner_name, o.owner_deed_date,
       btrim(regexp_replace(regexp_replace(array_to_string(ARRAY(SELECT coalesce('{"STREET":"ST","AVENUE":"AVE","AV":"AVE","BOULEVARD":"BLVD","PLACE":"PL","ROAD":"RD","DRIVE":"DR","LANE":"LN","COURT":"CT","PARKWAY":"PKWY","TERRACE":"TER","HIGHWAY":"HWY","EAST":"E","WEST":"W","NORTH":"N","SOUTH":"S","SAINT":"ST","FIRST":"1","SECOND":"2","THIRD":"3","FOURTH":"4","FIFTH":"5","SIXTH":"6","SEVENTH":"7","EIGHTH":"8","NINTH":"9","TENTH":"10","ELEVENTH":"11","TWELFTH":"12","THIRTEENTH":"13","FOURTEENTH":"14","FIFTEENTH":"15","SIXTEENTH":"16","SEVENTEENTH":"17","EIGHTEENTH":"18","NINETEENTH":"19","TWENTIETH":"20"}'::jsonb->>w, w) FROM unnest(string_to_array(regexp_replace(regexp_replace(regexp_replace(upper(coalesce(m.housenumber,'')||' '||coalesce(m.streetname,'')||' '||coalesce(m.boro,'')),'[^A-Z0-9]+',' ','g'),'\s+',' ','g'),'\y([0-9]+)(ST|ND|RD|TH)\y','\1','g'),' ')) WITH ORDINALITY AS t(w, i) ORDER BY i),' '),'\yMC ([A-Z])','MC\1','g'),'\s+',' ','g')) AS norm
FROM merged m
LEFT JOIN app.p1_unit_owner o ON o.bbl = m.bbl AND m.kind = 'condo_unit';

UPDATE app.address_index u
SET building_bbl = b.bbl
FROM (
  SELECT substr(bbl,1,6) AS bb,
         btrim(regexp_replace(regexp_replace(array_to_string(ARRAY(SELECT coalesce('{"STREET":"ST","AVENUE":"AVE","AV":"AVE","BOULEVARD":"BLVD","PLACE":"PL","ROAD":"RD","DRIVE":"DR","LANE":"LN","COURT":"CT","PARKWAY":"PKWY","TERRACE":"TER","HIGHWAY":"HWY","EAST":"E","WEST":"W","NORTH":"N","SOUTH":"S","SAINT":"ST","FIRST":"1","SECOND":"2","THIRD":"3","FOURTH":"4","FIFTH":"5","SIXTH":"6","SEVENTH":"7","EIGHTH":"8","NINTH":"9","TENTH":"10","ELEVENTH":"11","TWELFTH":"12","THIRTEENTH":"13","FOURTEENTH":"14","FIFTEENTH":"15","SIXTEENTH":"16","SEVENTEENTH":"17","EIGHTEENTH":"18","NINETEENTH":"19","TWENTIETH":"20"}'::jsonb->>w, w) FROM unnest(string_to_array(regexp_replace(regexp_replace(regexp_replace(upper(coalesce(streetname,'')),'[^A-Z0-9]+',' ','g'),'\s+',' ','g'),'\y([0-9]+)(ST|ND|RD|TH)\y','\1','g'),' ')) WITH ORDINALITY AS t(w, i) ORDER BY i),' '),'\yMC ([A-Z])','MC\1','g'),'\s+',' ','g')) AS stnorm,
         min(bbl) AS bbl
  FROM app.address_index
  WHERE substr(bbl,7,4)::int < 1001
  GROUP BY 1, 2
) b
WHERE u.kind = 'condo_unit'
  AND substr(u.bbl,1,6) = b.bb
  AND b.stnorm = btrim(regexp_replace(regexp_replace(array_to_string(ARRAY(SELECT coalesce('{"STREET":"ST","AVENUE":"AVE","AV":"AVE","BOULEVARD":"BLVD","PLACE":"PL","ROAD":"RD","DRIVE":"DR","LANE":"LN","COURT":"CT","PARKWAY":"PKWY","TERRACE":"TER","HIGHWAY":"HWY","EAST":"E","WEST":"W","NORTH":"N","SOUTH":"S","SAINT":"ST","FIRST":"1","SECOND":"2","THIRD":"3","FOURTH":"4","FIFTH":"5","SIXTH":"6","SEVENTH":"7","EIGHTH":"8","NINTH":"9","TENTH":"10","ELEVENTH":"11","TWELFTH":"12","THIRTEENTH":"13","FOURTEENTH":"14","FIFTEENTH":"15","SIXTEENTH":"16","SEVENTEENTH":"17","EIGHTEENTH":"18","NINETEENTH":"19","TWENTIETH":"20"}'::jsonb->>w, w) FROM unnest(string_to_array(regexp_replace(regexp_replace(regexp_replace(upper(coalesce(u.streetname,'')),'[^A-Z0-9]+',' ','g'),'\s+',' ','g'),'\y([0-9]+)(ST|ND|RD|TH)\y','\1','g'),' ')) WITH ORDINALITY AS t(w, i) ORDER BY i),' '),'\yMC ([A-Z])','MC\1','g'),'\s+',' ','g'));

CREATE INDEX address_index_norm_trgm ON app.address_index USING gin (norm gin_trgm_ops);
CREATE INDEX address_index_bbl ON app.address_index (bbl);
CREATE INDEX address_index_building ON app.address_index (building_bbl) WHERE building_bbl IS NOT NULL;
ANALYZE app.address_index;
DROP TABLE app.p1_acris_addr;
DROP TABLE app.p1_unit_deed;
DROP TABLE app.p1_unit_owner;
SELECT kind, count(*) FROM app.address_index GROUP BY 1 ORDER BY 2 DESC;
SELECT count(*) AS units_with_owner FROM app.address_index WHERE kind='condo_unit' AND owner_name IS NOT NULL;
