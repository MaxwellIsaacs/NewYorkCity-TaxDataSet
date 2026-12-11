# Data dictionary

Covers every committed data file. Column lists come from `site/catalog.json` (regenerate with `make catalog`) and meanings from the code that writes each file. Where a meaning is not documented in code, the entry says so instead of guessing.

Conventions used in every file:

- **BBL**: 10-digit borough-block-lot key as text (borough 1-5, 5-digit block, 4-digit lot). `pkg/nyc_civic/bbl.py` normalizes it.
- **borough**: 1 Manhattan, 2 Bronx, 3 Brooklyn, 4 Queens, 5 Staten Island. `borough_name` is the matching name.
- **Dollar amounts** are whole US dollars. **Rates** are fractions (0.0356 is 3.56%).
- **effective_rate** = `net_tax / market_value`, blank when market value is 0. It is *per parcel* and includes fully exempt parcels (rate 0) in rollups unless stated.
- **nta2020**: 2020 Neighborhood Tabulation Area name. Filled from the parcel's tract via `etl/crossover/ct2020_neighborhood_crosswalk.csv` when the parcel has none.
- **Vintage**: tax figures are the FY2026 final roll (`8y4t-faws`, year 2026, period 3), taxed at FY2026 class rates (`etl/tax_roll/data/manual/tax_rates.json`: class 1 19.843%, 2 12.439%, 3 11.108%, 4 10.848%) net of exemptions and the TAXYR 2026 4Q abatement snapshot (`rgyu-ii48`). Housing counts are an **Aug 2026** snapshot. Tract demographics are ACS 2019-2023. Rolling sales are the DOF files current at build time (sale dates 2025-12-01 to 2026-11-30 in this build).
- **Known tax caveats** (README, "Known data caveats"): SCRIE/DRIE abatements ($181.2M citywide, $153.0M on class 2 rentals) are not in the source, so net tax for those rentals is overstated; STAR is not credited per parcel; lots with records in two tax classes take the class of their largest record.
- CSV files are UTF-8, `\n` line endings, written deterministically by `etl/crossover/build_subsets.py`.

---

## module3.sqlite (Git LFS, 1,145,314 parcels)

Not in `datasets/`, listed in `site/catalog.json` under `lfs`. sha256 `e2e2450eb88e7d99c158f565d23961f4409ea7536d333c8573ff34670b61646c`. Written by `etl/tax_roll` stage 5. Contains DOF's public `owner` column (maintainer decision, see README, Privacy).

### Table `properties` (one row per BBL)

| Column | Meaning |
| --- | --- |
| bbl | Primary key, see conventions |
| full_address | Address string from the roll, normalized by `nyc_civic` |
| borough, zip | Borough code, ZIP (text) |
| taxclass | DOF tax class including subclasses (1, 1a-1d, 2, 2a-2c, 3, 4, 4a). The class of the lot's largest assessment record |
| bldg_class | DOF building class code (two characters) |
| owner | Owner name as published by DOF. Never copied into `datasets/` |
| market_value | DOF current total market value, $ |
| assessed_value | DOF current actual assessed value (market value times the class assessment ratio), $ |
| taxable_assessed | Taxable billable assessed value, i.e. PVAD `TXBTOT - TXBEXTOT` summed over the lot's class records. Fully exempt lots are 0 |
| net_tax | Taxable billable AV times the FY2026 class rate, minus abatements, floored at 0, $ per year |
| effective_rate | `net_tax / market_value`, null when market value is 0 |
| units_resolved, units_source | Residential unit count and where it came from: `pluto`, `hpd` (HPD legal units), `manual` (override file) or `unknown` |
| avg_unit_sqft | `res_area / units_resolved` (square feet per unit) where both are above 0 |
| monthly_tax_per_unit | Class 2 only, with units: `net_tax / units / 12`. Nulled when above twice the tract median gross rent (or $5,000 when no tract rent) |
| counterfactual_monthly_at_class1 | Class 2 only: monthly per-unit tax if the building paid the citywide class 1 average effective rate on its market value |
| monthly_savings_at_class1 | `monthly_tax_per_unit - counterfactual_monthly_at_class1` |
| pct_of_median_rent | `monthly_tax_per_unit / tract median_gross_rent` |
| sale_price, sale_date | Sale price and date matched by BBL from the DOF rolling-sales files current at build time (the pipeline's `acris_sales` input). Which sale wins when a lot sold more than once is not documented here. Null when none |
| has_421a | Always 0. The source carries no 421-a abatement flag. Do not use |
| has_j51 | 1 when the abatement snapshot has a J-51 record for the lot |
| total_abatement_amount | Sum of `rgyu-ii48` applied abatements (ICAP, co-op/condo, J-51, solar, BBP, Con Ed and others) for the lot, $. Excludes SCRIE/DRIE |
| latitude, longitude | Coordinates from PLUTO. 3,273 parcels are null |
| year_built | PLUTO year built, 0 when unknown |
| res_area | PLUTO residential floor area (square feet, unit assumed) |
| condo_no | DOF condominium number, null for non-condos |
| property_type | Derived from `bldg_class` and `condo_no`: `1-3_family`, `rental` (other C and D apartment classes, plus RR), `coop` (C6, C8, CC, D0, D4, DC, R9), `condo`, `commercial`, `utility`, `unknown` |
| ct2020 | 11-digit census tract GEOID (matches `census_tracts.ct2020`) |
| nta2020 | Neighborhood Tabulation Area name, may be empty |

### Table `census_tracts` (2,327 rows)

`ct2020` (11-digit GEOID), `median_household_income` ($), `median_gross_rent` ($ per month), `pct_renter`, `pct_white_nh`, `pct_black_nh`, `pct_hispanic`, `pct_asian_nh` (fractions, 0 to 1), `nta2020`. ACS 2019-2023. Census sentinel values are stored as null.

### Table `reference_rates`

`rate_name`, `rate_value`: citywide and per-class net tax over market value across all parcels with market value (`citywide_avg`, `class1_avg` ... `class4_avg`). These include fully exempt parcels, so they are lower than DOF's rates.

---

## datasets/tax_and_budget/

Built from `properties`. Counts and sums cover every parcel.

### tax_class_summary.csv (12 rows, one per `taxclass`)
`taxclass`; `parcel_count`; `total_units` (sum of `units_resolved`); `total_market_value`; `total_assessed_value`; `total_taxable_assessed`; `total_net_tax`; `total_abatement_amount` (all $); `weighted_effective_rate` (total net tax over total market value, includes exempt parcels); `median_effective_rate` (median of parcel rates with market value above 0); `median_monthly_tax_per_unit` (blank where no class 2 per-unit figures).

### borough_property_summary.csv (30 rows, borough by `property_type`)
`borough`, `borough_name`, `property_type`, `parcel_count`, `total_units`, `total_market_value`, `total_assessed_value`, `total_net_tax`, `total_abatement_amount`, `weighted_effective_rate`, `median_effective_rate`. Same definitions as above.

### nta_tax_burden.csv (259 rows, one per NTA)
`nta2020`, `borough` (most common borough of its parcels), `borough_name`, `parcel_count`, `class1_median_eff_rate` and `class2_median_eff_rate` (median parcel rate over classes starting with 1 or 2 with market value above 0), `median_monthly_tax_per_unit`, `abated_parcels` (`total_abatement_amount > 0`), `total_abatement_usd`, `tract_median_household_income` and `tract_median_gross_rent` (median over the NTA's tracts), `pct_renter` (median tract renter share, fraction).

### condo_index.json
Top 200 condo buildings by estimated annual subsidy. Top-level: `generated_date`, `fiscal_year`, `citywide_avg_effective_rate`, `headline_total_subsidy` (sum over the listed buildings, $), `buildings`. Per building: `rank`, `condo_no`, `building_name` (from `condo_building_names.csv`, may be null), `address`, `borough` (name), `latitude`, `longitude`, `total_units`, `total_market_value`, `total_assessed_value`, `assessment_ratio` (assessed over market), `actual_annual_tax` (sum of `net_tax` over the condo's lots), `counterfactual_annual_tax` (market value times the citywide average effective rate), `annual_subsidy` (counterfactual minus actual), `per_unit_subsidy`, `has_j51`, `year_built`, `comparison_neighborhood` and `comparison_per_unit_tax` (always null in this build). Filters: positive subsidy, actual tax at least $1, at least 10 units. The "subsidy" is relative to the citywide average rate and is an analytic construct, not a figure DOF publishes.

### lottery_pairs.json (array of 51)
Hand-curated pairs from `etl/tax_roll/data/manual/curated_pairs.csv` of two properties of similar market value in different tax classes. Per pair: `pair_id`, `property_a` and `property_b` (`bbl`, `address`, `borough`, `neighborhood` (often empty), `building_type`, `taxclass`, `market_value`, `assessed_value`, `net_tax`, `effective_rate`), `rate_ratio` (higher rate over lower rate), `editorial_note`. Includes 1-3 family addresses, see RELEASE_CHECKLIST.

### replay_stats.json (array of 4)
Interstitial facts for the website: `stat` (text), `source`, `source_url`. Two are fixed text, two are computed at build time: total net tax in billions and the ratio of class 2 to class 1 **median parcel** effective rates (5.4x here). That is a different measure from the aggregate class 1 vs class 2 ratio in the README (about 5.3x on lots with billable value).

### albany_drain.json
Hand-entered from `etl/tax_roll/data/manual/albany_drain_numbers.json`, source CUNY ISLG fiscal flow report (SFY 2021-22, place-of-work attribution). `nyc_contribution_to_state`, `state_expenditure_in_nyc`, `net_transfer` in $; `equivalency_cards[]` with `label`, `value` (multiple), `comparison_amount`, `comparison_source`, `comparison_url`, `note`. Not derived from the roll.

### streetview/
Contains only a README and placeholder files. Street-level images were removed from the CC0 dataset.

---

## datasets/sales_benchmarks/

Parcels with `sale_price >= 100000`. Groups with fewer than 5 sales are dropped.

### borough_property_type_sales.csv (25 rows) and nta_recent_sales_summary.csv (759 rows)
`borough`, `borough_name`, (`nta2020` in the NTA file), `property_type`, `sale_count`, `min_sale_price`, `p25_sale_price`, `median_sale_price`, `p75_sale_price` (whole $, linear-interpolated quantiles), `median_year_built` (ignoring years before 1700 and unknown), `median_effective_rate` (median parcel rate of the group, market value above 0). Sale prices are not screened for arm's-length beyond the $100,000 floor.

---

## datasets/housing/ and datasets/crossover/

Built from the combined database (`etl/crossover/build_combined.py`): FY2026 `properties` joined by BBL to the Aug 2026 `wml` housing table. Only parcels with a housing record are included (890,916 of 1,145,314). Housing fields:

- `open_bc`: open HPD class B and C violations (count). `open_c`: open class C (immediately hazardous) violations. `all_viol`: all violations on record. `litigations`: HPD litigations. `harassment_findings`: HPD litigations whose finding of harassment is "After Inquest" or "After Trial" (actual findings of harassment). The Aug 2026 source column also counted "No Harassment" outcomes; it is replaced from `etl/crossover/harassment_findings.csv` (see README caveats). Counting window and exact HPD status filters are defined by the upstream wpt-wml-maps join, which is not in this repo.
- Heat complaint and 311 counts are not published (zero on every source row).

### housing/borough_housing_summary.csv (5 rows)
`borough`, `borough_name`, `matched_buildings` (parcels with a housing record), `buildings_with_open_bc`, `total_open_bc`, `total_open_c`, `total_all_violations`, `total_hpd_litigations`, `buildings_with_harassment_finding`, `total_harassment_findings`. Includes every parcel type, including 1-3 family.

### crossover/violation_load_vs_tax_rate.csv (6 rows)
Class 2 rental buildings (`taxclass = 2`, `property_type = rental`) with a housing record, binned by `open_bc_bin` (0, 1-4, 5-9, 10-19, 20-49, 50+). `building_count`, `total_units`, `avg_effective_rate` and `median_effective_rate` (mean and median of parcel rates; zero-tax parcels count as 0), `avg_monthly_tax_per_unit`, `abated_building_count`, `total_abatement_usd`. The mean is pulled down by the roughly 13% of buildings with zero net tax in each bin.

### crossover/nta_housing_and_tax.csv (249 rows)
Per NTA, over parcels with a housing record: `matched_buildings`, `class2_buildings`, `total_units`, `class2_median_eff_rate`, `class2_weighted_eff_rate` (class 2 net tax over class 2 market value), `abated_buildings`, `total_abatement_usd`, `total_open_bc`, `open_bc_per_100_units`, `total_open_c`, `total_hpd_litigations`, `total_harassment_findings`, plus tract median income, median rent and renter share as in `nta_tax_burden.csv`.

### crossover/abated_high_violation_buildings.csv (1,698 rows) and harassment_abated_buildings.csv (12 rows)
Building-level. Selection: first file is rental, coop or condo property with abatement above $0 and at least 20 open B/C violations; second is any parcel with an actual harassment finding and an abatement. **Privacy gate:** 1-3 family parcels and non-corporate owners with 4 or fewer units are dropped. Columns: `bbl`, `full_address`, `borough`, `zip`, `taxclass`, `bldg_class`, `property_type`, `is_corporate_owner` (1 when the DOF owner string matches the corporate/institutional entity pattern in `build_subsets.py`; the string itself is never written), `units_resolved`, `year_built`, `market_value`, `net_tax`, `effective_rate`, `has_j51`, `total_abatement_amount`, `open_bc`, `open_c`, `litigations`, `harassment_findings`, `nta2020`. Sorted by abatement, largest first. Abatements omit SCRIE/DRIE.

---

## datasets/tax_prep_and_aid/

### vita_sites.csv (184 rows) and vita_sites.json (same rows)
Free tax prep sites from NYC Open Data `5kqf-fg3n`, **last updated July 2019 (2019 filing season)**. Columns: `site_key`, `status`, `provider`, `site_name`, `address`, `borough`, `zip` (parsed from the mapped address), `phone`, `website`, `income_limit` (eligibility text), `languages`, `itin`, `self_employed`, `amended_return`, `prior_year`, `aarp` (service flags, Yes/No/None as upstream), `appointment_or_walk_in`, `open_date`, `close_date` (ISO timestamps), `bbl`, `nta` (upstream NTA code, a different coding than `nta2020` names), `latitude`, `longitude`.

### resources.json
Curated aid resources (58) tagged to IRS Form 13614-C intake fields. `meta` has `version`, `generated` (2026-04-04), `description`, `matching_logic`. Each resource has `id`, `name`, `type`, `sub_type`, `address`, `borough`, `neighborhood`, `phone`, `phone_alt`, `website`, `languages`, `language_notes`, `ages_served`, `cost`, `accepts_insurance`, `accepts_medicaid`, `eligibility` (flags), `hours`, `13614c_match` (matching hints). Hand-curated, not machine-verified; confirm details before relying on them.

---

## Other committed data

- `etl/crossover/harassment_findings.csv`: `bbl`, `harassment_findings` (count of HPD litigations with a harassment finding, 330 findings on 320 BBLs, exported from the rml database 2026-12-11). Public-record building facts, no names.
- `datasets/LICENSE`: CC0-1.0 text for the data.
- `site/catalog.json`: manifest of every file under `datasets/` with bytes, sha256, columns or top-level keys, plus the LFS entry for `module3.sqlite`.
- `etl/crossover/ct2020_neighborhood_crosswalk.csv`: `ct2020` (11-digit GEOID), `borough`, `borough_name`, `nta2020`. Maps 2020 tracts to NTA names.
- `etl/tax_roll/data/manual/`: hand-maintained inputs (`tax_rates.json`, `condo_building_names.csv`, `curated_pairs.csv`, `albany_drain_numbers.json`, `unit_count_overrides_todo.csv`). `lottery_picker.html` is a standalone editorial page embedding the 500 FY2026 candidate pairs from stage 5 (`lottery_candidates.csv`).
