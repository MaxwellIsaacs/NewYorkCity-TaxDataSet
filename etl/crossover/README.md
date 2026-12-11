# etl/crossover

Builds every committed CSV in `datasets/` from the joined tax and housing SQLite database, and the catalog.

```bash
make subsets     # python3 etl/crossover/build_subsets.py [--sqlite PATH]
make catalog     # python3 etl/crossover/build_catalog.py  -> site/catalog.json
make test        # includes a check that the catalog hashes match the files
```

`build_subsets.py` reads a database with `properties`, `wml` and `census_tracts` tables. It uses `$NYC_COMBINED_SQLITE` (default `./combined.sqlite`), else `module3.sqlite` after `git lfs pull` (the LFS file lacks the `wml` housing table, so housing and crossover outputs need the combined database).

Rules the script enforces:
- Owner strings are never written. Building tables carry `is_corporate_owner` only.
- 1 to 3 family parcels and non-corporate buildings with 4 or fewer units are dropped from building-level files, so no likely owner-occupied home address is published.
- Abatements use `total_abatement_amount > 0`. `has_421a` in the source is unreliable.
- `ct2020_neighborhood_crosswalk.csv` maps census tracts to NTA names.

Known gap: `wml.heat_complaints` is zero on every row of the combined database (the 311 join behind it matched nothing), so heat complaint columns are not produced. Add them back once that join is fixed.

Reproducibility gap: the `wml` table in the combined database is built by the wpt-wml-maps join of the tax roll and the housing store. That join script is not in this repo yet, so crossover outputs are reproducible from the combined database but not end to end from raw sources.
