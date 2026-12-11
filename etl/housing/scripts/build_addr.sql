DROP TABLE IF EXISTS app.rml_addr_search;
CREATE TABLE app.rml_addr_search AS
SELECT bbl, housenumber, streetname, boro, btrim(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(upper(coalesce(housenumber,'')||' '||coalesce(streetname,'')||' '||coalesce(boro,'')),'[^A-Z0-9]+',' ','g'),'\s+',' ','g'),'\y([0-9]+)(ST|ND|RD|TH)\y','\1','g'),'\ySTREET\y','ST','g'),'\yAVENUE\y','AVE','g'),'\yAV\y','AVE','g'),'\yBOULEVARD\y','BLVD','g'),'\yPLACE\y','PL','g'),'\yROAD\y','RD','g'),'\yDRIVE\y','DR','g'),'\yLANE\y','LN','g'),'\yCOURT\y','CT','g'),'\yPARKWAY\y','PKWY','g'),'\yTERRACE\y','TER','g'),'\yHIGHWAY\y','HWY','g'),'\yEAST\y','E','g'),'\yWEST\y','W','g'),'\yNORTH\y','N','g'),'\ySOUTH\y','S','g'),'\ySAINT\y','ST','g'),'\yMC ([A-Z])','MC\1','g'),'\s+',' ','g')) AS norm
FROM public.hpd_registrations_grouped_by_bbl;
CREATE INDEX rml_addr_norm_trgm ON app.rml_addr_search USING gin (norm gin_trgm_ops);
CREATE INDEX rml_addr_bbl ON app.rml_addr_search (bbl);
ANALYZE app.rml_addr_search;
