# Changelog

Dataset vintage and code share one version. Versions follow PEP 440 (`0.1.0rc1` is the v0.1.0 release candidate).

## 0.1.0rc1 (2026-12-11, release candidate)

First tagged release. Nothing is pushed or tagged yet; see `RELEASE_CHECKLIST.md`.

### Data
- `module3.sqlite` rebuilt from the FY2026 final assessment roll (`8y4t-faws`, year 2026, period 3): 1,145,314 parcels (was 1,085,019). Billable assessed value ties to DOF's FY2026 Annual Report Table 4 by class; net levy within 0.35% of DOF net billed. sha256 `e2e2450e...646c`.
- Taxed at FY2026 class rates, net of partial exemptions, per tax subclass (1A-1D and 4A are back), co-ops classified by DOF building class, rentals no longer labelled `coop`.
- Housing and crossover extracts rebuilt from the FY2026 parcels joined to the Aug 2026 housing snapshot (`etl/crossover/build_combined.py`). Tax columns in those files now come from the same database as everything else.
- Rollups, sales benchmarks, condo index and stage 5 JSON regenerated from the rebuild.
- **Harassment correction.** The housing source counted "No Harassment" outcomes as findings (7,620 vs 330 real). Counts now come from `etl/crossover/harassment_findings.csv`; `harassment_abated_buildings.csv` dropped from 402 to 12 rows.
- Heat complaint columns removed (source was all zeros). Street View images removed from the CC0 dataset.

### Known gaps
- SCRIE/DRIE abatements ($181.2M in DOF Table 5) are not in the source data; abatements total $1,555.3M against DOF's $1,692.9M.
- 56,447 housing records have no parcel in the FY2026 roll; 254,398 parcels have no housing record.
- `has_421a` is 0 on every row; STAR credits are not applied per parcel.

### Docs and tooling
- Added `docs/DATA_DICTIONARY.md`, `RELEASE_CHECKLIST.md`, `make combined`.
- Racial disparity findings rewritten from the FY2026 run; conclusion unchanged.
- Housing docs list the missing `tests/db`, `vendor/nycdb` as known gaps.
