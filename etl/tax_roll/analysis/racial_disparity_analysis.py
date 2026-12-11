"""Deep analysis of racial disparity in NYC property tax by neighborhood demographics.

Run from etl/tax_roll after the pipeline has produced data/intermediate/core_computed.parquet
(needs pandas and pyarrow, see requirements.txt):
    cd etl/tax_roll && python3 analysis/racial_disparity_analysis.py

Findings: Properties in majority-Black neighborhoods pay LOWER effective tax
rates than majority-white neighborhoods across every metric tested. This is
counterintuitive but is a direct consequence of NYC's tax class system -- the
building types common in Black neighborhoods (1-3 family homes, Class 1)
receive the lowest statutory rate.

See analysis/RACIAL_DISPARITY_FINDINGS.md for the full writeup.
"""
import pandas as pd
import numpy as np

core = pd.read_parquet("data/intermediate/core_computed.parquet")
total = len(core)

print("=" * 70)
print("RACIAL DISPARITY STAT: DEEP ANALYSIS")
print("=" * 70)

# --- Current stat (what's published) ---
print("\n" + "=" * 70)
print("CURRENT STAT (Class 1 only, effective_rate)")
print("=" * 70)

class1 = core[core["rate_key"] == "1"].copy()
black_tracts_c1 = class1[class1["pct_black_nh"] > 0.5]
white_tracts_c1 = class1[class1["pct_white_nh"] > 0.5]

print(f"\nClass 1 properties: {len(class1):,}")
print(f"  In majority-Black tracts: {len(black_tracts_c1):,}")
print(f"  In majority-white tracts: {len(white_tracts_c1):,}")
print(f"  Black tract median effective_rate: {black_tracts_c1['effective_rate'].median():.4f} ({black_tracts_c1['effective_rate'].median()*100:.2f}%)")
print(f"  White tract median effective_rate: {white_tracts_c1['effective_rate'].median():.4f} ({white_tracts_c1['effective_rate'].median()*100:.2f}%)")

ratio_c1 = black_tracts_c1['effective_rate'].median() / white_tracts_c1['effective_rate'].median()
print(f"  Ratio: {ratio_c1:.2f}x")
print(f"\n  WHY NEAR 1x: All Class 1 uses the same statutory rate (19.843%).")
print(f"  The only variation is assessment-ratio and abatements,")
print(f"  which are broadly uniform within Class 1.")

# --- Option A: All classes ---
print("\n" + "=" * 70)
print("OPTION A: All classes, effective_rate")
print("=" * 70)

has_census = core["pct_black_nh"].notna()
all_with_census = core[has_census].copy()
black_tracts_all = all_with_census[all_with_census["pct_black_nh"] > 0.5]
white_tracts_all = all_with_census[all_with_census["pct_white_nh"] > 0.5]

print(f"\nAll properties with census data: {len(all_with_census):,}")
print(f"  In majority-Black tracts: {len(black_tracts_all):,}")
print(f"  In majority-white tracts: {len(white_tracts_all):,}")

b_med = black_tracts_all['effective_rate'].dropna().median()
w_med = white_tracts_all['effective_rate'].dropna().median()
print(f"  Black tract median effective_rate: {b_med:.4f} ({b_med*100:.2f}%)")
print(f"  White tract median effective_rate: {w_med:.4f} ({w_med*100:.2f}%)")
if w_med > 0:
    print(f"  Ratio: {b_med/w_med:.2f}x")

# Break down by property type in each group
print(f"\n  Property type mix in majority-Black tracts:")
bt = black_tracts_all["property_type"].value_counts(normalize=True)
for pt, pct in bt.items():
    med = black_tracts_all[black_tracts_all["property_type"] == pt]["effective_rate"].median()
    print(f"    {pt}: {pct*100:.1f}% of properties, median rate {med*100:.2f}%")

print(f"\n  Property type mix in majority-white tracts:")
wt = white_tracts_all["property_type"].value_counts(normalize=True)
for pt, pct in wt.items():
    med = white_tracts_all[white_tracts_all["property_type"] == pt]["effective_rate"].median()
    print(f"    {pt}: {pct*100:.1f}% of properties, median rate {med*100:.2f}%")

# Tax class distribution
print(f"\n  Tax class mix in majority-Black tracts:")
btc = black_tracts_all["rate_key"].value_counts(normalize=True)
for tc, pct in btc.items():
    print(f"    Class {tc}: {pct*100:.1f}%")

print(f"\n  Tax class mix in majority-white tracts:")
wtc = white_tracts_all["rate_key"].value_counts(normalize=True)
for tc, pct in wtc.items():
    print(f"    Class {tc}: {pct*100:.1f}%")

# --- Option A2: Within Class 2 only ---
print("\n" + "=" * 70)
print("OPTION A2: Class 2 only (rental buildings), effective_rate")
print("=" * 70)

class2 = core[core["rate_key"] == "2"].copy()
black_c2 = class2[class2["pct_black_nh"] > 0.5]
white_c2 = class2[class2["pct_white_nh"] > 0.5]

print(f"\nClass 2 properties: {len(class2):,}")
print(f"  In majority-Black tracts: {len(black_c2):,}")
print(f"  In majority-white tracts: {len(white_c2):,}")
if len(black_c2) > 0 and len(white_c2) > 0:
    b2_med = black_c2['effective_rate'].dropna().median()
    w2_med = white_c2['effective_rate'].dropna().median()
    print(f"  Black tract median effective_rate: {b2_med:.4f} ({b2_med*100:.2f}%)")
    print(f"  White tract median effective_rate: {w2_med:.4f} ({w2_med*100:.2f}%)")
    if w2_med > 0:
        print(f"  Ratio: {b2_med/w2_med:.2f}x")

# --- Option B: Assessment-to-sale ratio (ACRIS) ---
print("\n" + "=" * 70)
print("OPTION B: Assessment-to-sale ratio (ACRIS sale prices)")
print("=" * 70)

has_sale = core["sale_price"].notna() & (core["sale_price"] > 10000)  # arm's length filter
has_sale_census = has_sale & core["pct_black_nh"].notna()
sales = core[has_sale_census].copy()
sales["assess_to_sale"] = sales["cur_actual_assessed"] / sales["sale_price"]

print(f"\nProperties with recent sales + census data: {len(sales):,}")
black_sales = sales[sales["pct_black_nh"] > 0.5]
white_sales = sales[sales["pct_white_nh"] > 0.5]
print(f"  In majority-Black tracts: {len(black_sales):,}")
print(f"  In majority-white tracts: {len(white_sales):,}")

if len(black_sales) > 50 and len(white_sales) > 50:
    bs_med = black_sales["assess_to_sale"].median()
    ws_med = white_sales["assess_to_sale"].median()
    print(f"  Black tract median assess/sale ratio: {bs_med:.4f}")
    print(f"  White tract median assess/sale ratio: {ws_med:.4f}")
    if ws_med > 0:
        print(f"  Ratio: {bs_med/ws_med:.2f}x")
        print(f"  (>1 means Black neighborhoods are assessed higher relative to market)")
else:
    print(f"  Too few sales for statistical comparison")

# Break down by class
for cls in ["1", "2", "4"]:
    cls_sales = sales[sales["rate_key"] == cls]
    b = cls_sales[cls_sales["pct_black_nh"] > 0.5]
    w = cls_sales[cls_sales["pct_white_nh"] > 0.5]
    if len(b) > 20 and len(w) > 20:
        bm = b["assess_to_sale"].median()
        wm = w["assess_to_sale"].median()
        print(f"  Class {cls}: Black {bm:.4f}, White {wm:.4f}, ratio {bm/wm:.2f}x (n={len(b)}/{len(w)})")

# --- Option C: Tax burden as % of income ---
print("\n" + "=" * 70)
print("OPTION C: Tax burden as % of tract median income")
print("=" * 70)

has_income = core["median_household_income"].notna() & (core["median_household_income"] > 0)
with_income = core[has_income].copy()

# Per-property: net_tax / tract median income
with_income["tax_to_income"] = with_income["net_tax"] / with_income["median_household_income"]

black_inc = with_income[with_income["pct_black_nh"] > 0.5]
white_inc = with_income[with_income["pct_white_nh"] > 0.5]

print(f"\nProperties with income data: {len(with_income):,}")
print(f"  In majority-Black tracts: {len(black_inc):,}")
print(f"  In majority-white tracts: {len(white_inc):,}")

bi_med = black_inc["tax_to_income"].median()
wi_med = white_inc["tax_to_income"].median()
print(f"  Black tract median tax/income: {bi_med:.4f} ({bi_med*100:.2f}%)")
print(f"  White tract median tax/income: {wi_med:.4f} ({wi_med*100:.2f}%)")
if wi_med > 0:
    print(f"  Ratio: {bi_med/wi_med:.2f}x")

# By class
for cls in ["1", "2", "4"]:
    cls_data = with_income[with_income["rate_key"] == cls]
    b = cls_data[cls_data["pct_black_nh"] > 0.5]
    w = cls_data[cls_data["pct_white_nh"] > 0.5]
    if len(b) > 100 and len(w) > 100:
        bm = b["tax_to_income"].median()
        wm = w["tax_to_income"].median()
        print(f"  Class {cls}: Black {bm:.4f}, White {wm:.4f}, ratio {bm/wm:.2f}x")

# Also: median income in each group
print(f"\n  Median household income in majority-Black tracts: ${black_inc['median_household_income'].median():,.0f}")
print(f"  Median household income in majority-white tracts: ${white_inc['median_household_income'].median():,.0f}")
print(f"  Income ratio: {white_inc['median_household_income'].median() / black_inc['median_household_income'].median():.2f}x (white/Black)")

# Median net_tax
print(f"  Median net_tax in majority-Black tracts: ${black_inc['net_tax'].median():,.0f}")
print(f"  Median net_tax in majority-white tracts: ${white_inc['net_tax'].median():,.0f}")

# --- Option D: Just show the class disparity framed through race ---
print("\n" + "=" * 70)
print("CONTEXT: The structural picture")
print("=" * 70)
print(f"\n  The disparity in NYC property tax is fundamentally about TAX CLASS,")
print(f"  not race directly. But race correlates with class assignment:")

# What % of properties in Black tracts are Class 2 vs Class 1?
total_black = len(black_tracts_all)
total_white = len(white_tracts_all)
for cls in ["1", "2", "4"]:
    b_pct = (black_tracts_all["rate_key"] == cls).mean() * 100
    w_pct = (white_tracts_all["rate_key"] == cls).mean() * 100
    print(f"  Class {cls}: {b_pct:.1f}% of Black-tract properties, {w_pct:.1f}% of white-tract properties")

# Average effective rate by tract type
print(f"\n  Mean effective rate, all properties:")
print(f"    Majority-Black tracts: {black_tracts_all['effective_rate'].mean()*100:.2f}%")
print(f"    Majority-white tracts: {white_tracts_all['effective_rate'].mean()*100:.2f}%")
print(f"    Ratio: {black_tracts_all['effective_rate'].mean() / white_tracts_all['effective_rate'].mean():.2f}x")

print(f"\n{'=' * 70}")
print("ANALYSIS COMPLETE")
print(f"{'=' * 70}")
