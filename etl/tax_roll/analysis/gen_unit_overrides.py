"""Generate data/manual/unit_count_overrides_todo.csv — buildings whose unit
counts are likely wrong, for manual curation."""
import json

import pandas as pd

core = pd.read_parquet("data/intermediate/core_computed.parquet")
rows = []

# 1. Published condo-index buildings with implausible units:
#    > $5M market value per unit, or in the top 200 with < 30 units.
ci = json.load(open("output/condo_index.json"))["buildings"]
for b in ci:
    mvpu = b["total_market_value"] / max(b["total_units"], 1)
    if mvpu > 5_000_000 or b["total_units"] < 30:
        rows.append({
            "key": f"condo_no={b['condo_no']}",
            "address": b["address"],
            "borough": b["borough"],
            "current_units": b["total_units"],
            "market_value": b["total_market_value"],
            "mv_per_unit": int(mvpu),
            "where_shown": f"condo_index rank {b['rank']}",
            "reason": "suspicious unit count in published top-200",
        })

# 2. Class 2 properties whose per-unit tax was nulled as implausible in stage 4.
mask = (
    (core["rate_key"] == "2")
    & core["units_resolved"].notna() & (core["units_resolved"] > 0)
    & core["net_tax"].notna()
)
c2 = core[mask].copy()
c2["raw_monthly"] = c2["net_tax"] / c2["units_resolved"] / 12
cap = c2["median_gross_rent"].fillna(2500) * 2
bad = c2[c2["raw_monthly"] > cap].nlargest(150, "net_tax")
for _, r in bad.iterrows():
    rows.append({
        "key": f"bbl={r['bbl']}",
        "address": r["full_address"],
        "borough": r["borough"],
        "current_units": int(r["units_resolved"]),
        "market_value": int(r["cur_market_total"]),
        "mv_per_unit": int(r["cur_market_total"] / r["units_resolved"]),
        "where_shown": "lookup (per-unit fields currently NULL)",
        "reason": f"implied ${r['raw_monthly']:,.0f}/unit/mo tax",
    })

# 3. Class 2 where HPD legal units >= 3x PLUTO units — one source is wrong;
#    HPD's figure is suggested in source_note but needs human confirmation.
conf = core[
    (core["rate_key"] == "2")
    & core["units_res"].fillna(0).gt(0)
    & core["hpd_units"].fillna(0).ge(3 * core["units_res"].fillna(0))
].nlargest(150, "net_tax")
for _, r in conf.iterrows():
    rows.append({
        "key": f"bbl={r['bbl']}",
        "address": r["full_address"],
        "borough": r["borough"],
        "current_units": int(r["units_res"]),
        "market_value": int(r["cur_market_total"]),
        "mv_per_unit": int(r["cur_market_total"] / r["units_res"]),
        "where_shown": "lookup (PLUTO/HPD conflict)",
        "reason": f"PLUTO says {int(r['units_res'])}, HPD legal units say {int(r['hpd_units'])}",
    })

df = pd.DataFrame(rows).drop_duplicates(subset=["key"])
df["correct_units"] = ""
df["source_note"] = ""
df = df.sort_values(["where_shown", "mv_per_unit"], ascending=[True, False])
df.to_csv("data/manual/unit_count_overrides_todo.csv", index=False)
print(len(df), "buildings written")
print(df.head(8).to_string())
