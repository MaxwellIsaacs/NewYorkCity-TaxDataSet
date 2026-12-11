# Racial Disparity in NYC Property Tax: Analysis & Findings

**Date:** 2026-03-24
**Dataset:** FY2026, 1,085,019 properties, 2,327 census tracts
**Verdict:** The racial disparity stat was removed from replay_stats.json.
The system is not broken along racial lines — it's broken along class lines.

---

## Summary

We tested whether NYC's property tax system produces racially disparate
outcomes by comparing effective tax rates, assessment ratios, and tax burdens
between majority-Black and majority-white census tracts. **Every metric shows
that properties in majority-Black neighborhoods pay equal or lower effective
rates than those in majority-white neighborhoods.**

This is not because the system is fair — it is deeply unfair — but the
unfairness runs along tax class lines, not racial lines. And it happens that
the building types common in Black neighborhoods (1-3 family homes) are the
ones that benefit most from the class system.

---

## The numbers

### Effective tax rate by neighborhood demographics

| Scope | Black tract median | White tract median | Ratio |
|-------|-------------------:|-------------------:|------:|
| Class 1 only (current stat) | 0.81% | 0.83% | 0.98x |
| All classes | 0.85% | 0.99% | 0.85x |
| Class 2 only | 3.76% | 4.63% | 0.81x |

Every ratio is at or below 1.0. Black neighborhoods are not paying more.

### Assessment-to-sale ratio (ACRIS data, 35,503 recent sales)

| Scope | Black tracts | White tracts | Ratio |
|-------|-------------:|-------------:|------:|
| All classes | 0.0569 | 0.0767 | 0.74x |
| Class 1 | 0.0535 | 0.0552 | 0.97x |
| Class 2 | 0.1499 | 0.1329 | 1.13x |
| Class 4 | 0.1164 | 0.0279 | 4.17x |

Class 4 commercial is the one area where Black tracts appear over-assessed
relative to sale prices (4.17x), but this is only 278 properties — too small
a sample for a headline stat.

### Tax burden as % of tract median income

| Scope | Black tracts | White tracts | Ratio |
|-------|-------------:|-------------:|------:|
| All classes | 6.26% | 7.61% | 0.82x |
| Class 1 | 6.00% | 7.04% | 0.85x |
| Class 2 | 9.68% | 9.58% | 1.01x |

Even as a share of income, Black neighborhoods pay less. The income gap
(white median $121K vs Black median $85K, 1.42x) is real, but it doesn't
translate into higher tax burden because Black neighborhoods have lower-taxed
building types.

---

## Why this happens: the tax class structure

The explanation is entirely structural. NYC assigns properties to tax classes
that determine statutory rates. The building stock in Black vs white
neighborhoods is very different:

| Tax Class | Black tract mix | White tract mix | Statutory rate |
|-----------|----------------:|----------------:|---------------:|
| Class 1 (1-3 family) | **80.3%** | 51.7% | 19.963% of assessed (lowest effective) |
| Class 2 (condos/coops/rentals) | 12.7% | **38.3%** | 12.267% of assessed (highest effective) |
| Class 4 (commercial) | 7.0% | 10.0% | 10.646% of assessed |

Majority-Black neighborhoods in NYC — Southeast Queens, East New York,
Canarsie, parts of the Bronx — are dominated by single-family homeowner
housing (Class 1). These get the lowest effective tax rates in the city
(~0.8% of market value).

Majority-white neighborhoods — Manhattan below 96th, Park Slope, Williamsburg —
have dense condo/coop/rental stock (Class 2). These pay 4-5x higher effective
rates (~4.6% of market value).

The class system's unfairness is between renters and homeowners, between
dense urban housing and detached houses. Race correlates with building type
in a way that, in this one dimension, actually works in favor of Black
neighborhoods.

---

## What this means for the website

This finding is genuinely interesting but doesn't fit the site's narrative
frame. The site's story is about the tax class system's unfairness — the 5.7x
gap between Class 1 and Class 2 effective rates. That story is clean, real,
and doesn't require racial framing to land.

A "Black neighborhoods pay less" stat would be:
- Confusing without extensive context
- Easily weaponized out of context
- A distraction from the actual structural argument

**Decision:** Remove the racial disparity stat from replay_stats.json. Replace
with something that reinforces the core class-disparity message, or drop to
4 stats.

The analysis script (`racial_disparity_analysis.py`) is preserved here for
anyone who wants to reproduce or extend this work.

---

## Reproduction

```bash
cd whopaystaxes-etl
nix develop --command bash -c 'source .venv/bin/activate && python analysis/racial_disparity_analysis.py'
```
