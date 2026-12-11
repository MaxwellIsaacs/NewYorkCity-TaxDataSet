# Racial Disparity in NYC Property Tax: Analysis & Findings

**Date:** 2026-12-11 (rerun on the FY2026 rebuild; the first version, 2026-03-24, used the old database)
**Dataset:** FY2026 final roll, 1,145,314 properties, 2,327 census tracts (ACS 2019-2023). 414 tracts are majority-Black and 649 majority-white (more than 50% non-Hispanic Black or white).
**Source:** `racial_disparity_analysis.py` run against `data/intermediate/core_computed.parquet` from the FY2026 build.
**Verdict:** Unchanged. The racial disparity stat stays out of `replay_stats.json`.
The system is not broken along racial lines on these measures. It is broken along class lines.

---

## Summary

We compared effective tax rates, assessment-to-sale ratios and tax burdens between majority-Black and majority-white census tracts. **On every effective-rate and income-burden measure, properties in majority-Black tracts pay equal or lower rates than those in majority-white tracts.** Only the assessment-to-sale ratio for Class 4 points the other way.

This does not mean the system is fair. The unfairness runs along tax class lines, and the building types common in Black neighborhoods (1-3 family homes) are the ones the class system taxes least.

All figures are medians over parcels unless stated. They use `effective_rate` as computed in the FY2026 database, which has the known gaps listed in the top-level README (SCRIE/DRIE abatements missing, roughly 1.3% high for class 2).

---

## The numbers

### Effective tax rate by neighborhood demographics

| Scope | Black tract median | White tract median | Ratio |
|-------|-------------------:|-------------------:|------:|
| Class 1 only | 0.76% | 0.80% | 0.95x |
| All classes | 0.79% | 0.99% | 0.80x |
| Class 2 only | 2.46% | 4.45% | 0.55x |

Every ratio is below 1.0. Mean effective rate over all properties is 1.11% in majority-Black tracts and 2.16% in majority-white tracts (0.51x).

By property type (all classes, median rate), majority-Black vs majority-white tracts: 1-3 family 0.78% vs 0.83%, rental 0.84% vs 0.91%, commercial 0.81% vs 0.90%, condo 2.49% vs 4.43%, coop 1.86% vs 4.07%. The script does not decompose the large Class 2 gap beyond this table.

### Assessment-to-sale ratio (ACRIS sales, 39,299 recent sales with census data)

Assessment is the `cur_actual_assessed` column; sales are ACRIS prices above $10,000.

| Scope | Black tracts | White tracts | Ratio | Sales (Black / white) |
|-------|-------------:|-------------:|------:|----------------------:|
| All classes | 0.0613 | 0.0804 | 0.76x | 4,884 / 18,330 |
| Class 1 | 0.0581 | 0.0559 | 1.04x | 3,826 / 7,380 |
| Class 2 | 0.1374 | 0.1334 | 1.03x | 795 / 9,554 |
| Class 4 | 0.1454 | 0.0860 | 1.69x | 263 / 1,396 |

Class 4 commercial is the one place where Black tracts appear more heavily assessed relative to sale prices (1.69x). It rests on 263 sales in majority-Black tracts, and commercial sale prices are noisy, so it is not strong enough for a headline stat. Classes 1 and 2 are within 4% of parity.

### Tax burden as % of tract median income

Per parcel `net_tax` divided by the tract's median household income.

| Scope | Black tracts | White tracts | Ratio |
|-------|-------------:|-------------:|------:|
| All classes | 6.36% | 7.72% | 0.82x |
| Class 1 | 6.23% | 7.07% | 0.88x |
| Class 2 | 9.03% | 9.99% | 0.90x |
| Class 4 | 13.66% | 3.06% | 4.47x |

Median household income is $85,254 in majority-Black tracts and $120,038 in majority-white tracts (1.41x). Median net tax per parcel is $5,778 vs $8,876. Class 4 is the exception: a per-parcel tax divided by tract income is dominated by commercial property values and is not a household burden, so treat the 4.47x as a descriptive number only.

---

## Why this happens: the tax class structure

NYC assigns properties to tax classes that set statutory rates (FY2026 rates in this pipeline: Class 1 19.843%, Class 2 12.439%, Class 4 10.848% of assessed value). Because assessment ratios differ by class, effective rates on market value differ far more than the statutory rates do. The building stock in Black and white neighborhoods differs sharply:

| Tax Class | Black tract mix | White tract mix | Typical effective rate |
|-----------|----------------:|----------------:|-----------------------:|
| Class 1 (1-3 family) | **80.5%** | 53.0% | about 0.8% of market value |
| Class 2 (condos, coops, rentals) | 12.8% | **37.4%** | 4.1-4.5% for condos and coops in white tracts |
| Class 4 (commercial) | 6.7% | 9.6% | not summarised here |

Class 1 is the lowest effective rate in the city. Majority-white tracts have far more Class 2 condo and coop stock, which carries much higher effective rates. Race correlates with building type in a way that, on this one dimension, works in favor of majority-Black neighborhoods.

The class system's unfairness is between renters and homeowners of dense housing on one side and owners of detached houses on the other. Citywide, on lots with billable value, Class 2 pays about 5.3 times the Class 1 effective rate (3.56% vs 0.68%; DOF's own figures are 3.51% vs 0.68%).

---

## What this means for the website

This finding is real but does not fit the site's narrative frame. The story is about the class system, the roughly 5.3x gap between Class 1 and Class 2 effective rates, which stands without racial framing. A "Black neighborhoods pay less" stat would be:
- Confusing without extensive context
- Easily taken out of context
- A distraction from the structural argument

**Decision (unchanged):** the racial disparity stat stays out of `replay_stats.json`.

What changed with the FY2026 rebuild: the old run (old database, FY2021-23 rates, no partial exemptions) reported 0.98x / 0.85x / 0.81x for the three effective-rate scopes and a Class 2 assessment-to-sale ratio of 1.13x; the corrected data give 0.95x / 0.80x / 0.55x and 1.03x. The direction and the conclusion did not change.

---

## Limitations

- Tract demographics are ACS 2019-2023 and tracts are labelled by majority group at a 50% threshold; mixed tracts are excluded from both groups.
- Effective rate here is net tax over market value of each parcel, including fully exempt parcels as zero-rate parcels. See the README caveats.
- The analysis does not control for building age, size or borough.
- The sale subset is recent sales only and may not represent unsold stock.

---

## Reproduction

```bash
cd etl/tax_roll
python3 run_pipeline.py --fiscal-year fy2026 --stages all    # produces data/intermediate/core_computed.parquet
python3 analysis/racial_disparity_analysis.py
```
