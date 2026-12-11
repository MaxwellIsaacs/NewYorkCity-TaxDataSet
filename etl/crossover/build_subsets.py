#!/usr/bin/env python3
"""Deterministic generator for Paper Route NYC public CSV subsets.

Reads the joined NYC property-tax and housing-enforcement SQLite database
(properties, wml, census_tracts, reference_rates) and writes git-diffable
CSV tables across four dataset groups:
  - datasets/tax_and_budget/
  - datasets/housing/
  - datasets/crossover/
  - datasets/sales_benchmarks/

Privacy invariant:
  Raw owner strings are never written to any output file. BBL-level tables
  expose only an integer boolean flag (`is_corporate_owner`) inferred from
  corporate/institutional entity tokens on the public DOF RPAD roll.

Abatement note:
  In upstream combined.sqlite builds, `has_421a` is 0 on all rows while
  `total_abatement_amount` holds the actual dollar tax-bill abatement
  ($1.555B across 110,226 parcels) and `has_j51` flags J-51 parcels. All
  abatement counts and sums in this script therefore key off
  `total_abatement_amount > 0`.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_COMBINED_SQLITE = Path(os.environ.get("NYC_COMBINED_SQLITE", "combined.sqlite"))
DEFAULT_MODULE3_SQLITE = REPO_ROOT / "module3.sqlite"
CROSSWALK_PATH = Path(__file__).resolve().parent / "ct2020_neighborhood_crosswalk.csv"

BOROUGH_NAMES: dict[int, str] = {
    1: "Manhattan",
    2: "Bronx",
    3: "Brooklyn",
    4: "Queens",
    5: "Staten Island",
}

TAXCLASS_ORDER: dict[str, int] = {
    tc: i
    for i, tc in enumerate(
        ["1", "1a", "1b", "1c", "1d", "2", "2a", "2b", "2c", "3", "4", "4a"], start=1
    )
}

OPEN_BC_BIN_ORDER: list[str] = ["0", "1-4", "5-9", "10-19", "20-49", "50+"]

CORPORATE_ENTITY_RE = re.compile(
    r"\b("
    r"LLC|L\.L\.C|CORP|CORPORATION|INC|INCORPORATED|LP|L\.P|LLP|L\.L\.P|"
    r"HDFC|TRUST|TRUSTEE|TRUSTEES|ASSOCIATES|ASSOC|REALTY|RLTY|HOLDINGS|HOLDING|"
    r"PARTNERS|PARTNERSHIP|COMPANY|CO|ENTERPRISES|ENTERPRISE|PROPERTIES|PROP|"
    r"MANAGEMENT|MGMT|DEVELOPMENT|DEV|HOUSING|APARTMENTS|APTS|OWNERS|OWNER|"
    r"GROUP|VENTURES|CAPITAL|EQUITY|ESTATES|PLAZA|TOWERS|GARDENS|RESIDENCES|"
    r"CONDOMINIUM|CONDO|COOPERATIVE|COOP|"
    r"AUTHORITY|AUTHORY|CITY OF NEW YORK|NYCHA|STATE OF NEW YORK|"
    r"DEPT|DEPARTMENT|FOUNDATION|CHURCH|SYNAGOGUE|TEMPLE|MOSQUE|DIOCESE|"
    r"UNIVERSITY|COLLEGE|SCHOOL|INSTITUTE|HOSPITAL|MEDICAL|CENTER|BANK"
    r")\b"
    r"|(?:,\s*L$|\s+NY\s+L$|\s+L\.?L\.?$)",
    re.IGNORECASE,
)


def is_corporate_entity(owner: str | None) -> int:
    if not owner:
        return 0
    return 1 if CORPORATE_ENTITY_RE.search(owner.strip()) else 0


def quantile(sorted_vals: Sequence[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    n = len(sorted_vals)
    if n == 1:
        return float(sorted_vals[0])
    pos = (n - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo))


def median(vals: Iterable[float]) -> float | None:
    s = sorted(vals)
    return quantile(s, 0.5)


def fmt_float(val: float | None, digits: int = 6) -> str:
    if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return ""
    return f"{val:.{digits}f}"


def fmt_int(val: int | float | None) -> str:
    if val is None:
        return ""
    return str(int(round(val)))


def load_ct2020_crosswalk(path: Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    if not path.exists():
        return mapping
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ct = (row.get("ct2020") or "").strip()
            nta = (row.get("nta2020") or "").strip()
            if ct and nta and "Unpopulated Tract" not in nta:
                mapping[ct] = nta
    return mapping


def resolve_nta(raw_nta: str | None, ct2020: str | None, crosswalk: dict[str, str]) -> str:
    if raw_nta and raw_nta.strip():
        return raw_nta.strip()
    if ct2020 and ct2020.strip():
        return crosswalk.get(ct2020.strip(), "")
    return ""


def write_csv(path: Path, headers: Sequence[str], rows: Iterable[Sequence[object]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(headers)
        for row in rows:
            writer.writerow(row)
            count += 1
    return count


def default_sqlite_path() -> Path:
    if DEFAULT_COMBINED_SQLITE.exists() and DEFAULT_COMBINED_SQLITE.stat().st_size > 1024:
        return DEFAULT_COMBINED_SQLITE
    return DEFAULT_MODULE3_SQLITE


def load_nta_demographics(
    conn: sqlite3.Connection, crosswalk: dict[str, str]
) -> dict[str, tuple[int | None, int | None, float | None]]:
    cur = conn.cursor()
    nta_inc: dict[str, list[int]] = defaultdict(list)
    nta_rent: dict[str, list[int]] = defaultdict(list)
    nta_renter: dict[str, list[float]] = defaultdict(list)

    for ct2020, inc, rent, pct_renter, raw_nta in cur.execute(
        """
        SELECT ct2020, median_household_income, median_gross_rent, pct_renter, nta2020
        FROM census_tracts
        """
    ):
        nta = resolve_nta(raw_nta, ct2020, crosswalk)
        if not nta:
            continue
        if inc is not None and inc > 0:
            nta_inc[nta].append(int(inc))
        if rent is not None and rent > 0:
            nta_rent[nta].append(int(rent))
        if pct_renter is not None and pct_renter >= 0:
            nta_renter[nta].append(float(pct_renter))

    out: dict[str, tuple[int | None, int | None, float | None]] = {}
    all_ntas = set(nta_inc) | set(nta_rent) | set(nta_renter)
    for nta in all_ntas:
        m_inc = median(nta_inc[nta])
        m_rent = median(nta_rent[nta])
        m_renter = median(nta_renter[nta])
        out[nta] = (
            int(round(m_inc)) if m_inc is not None else None,
            int(round(m_rent)) if m_rent is not None else None,
            m_renter,
        )
    return out


def build_tax_and_sales_tables(
    conn: sqlite3.Connection,
    out_dir: Path,
    crosswalk: dict[str, str],
    nta_demo: dict[str, tuple[int | None, int | None, float | None]],
) -> dict[str, int]:
    cur = conn.cursor()

    # Accumulators for tax_class_summary
    tc_stats: dict[str, list] = {}
    tc_rates: dict[str, list[float]] = defaultdict(list)
    tc_mtpu: dict[str, list[float]] = defaultdict(list)

    # Accumulators for borough_property_summary
    bp_stats: dict[tuple[int, str], list] = {}
    bp_rates: dict[tuple[int, str], list[float]] = defaultdict(list)

    # Accumulators for nta_tax_burden
    nta_boro_counts: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    nta_stats: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])  # parcels, abated, abatement_usd
    nta_c1_rates: dict[str, list[float]] = defaultdict(list)
    nta_c2_rates: dict[str, list[float]] = defaultdict(list)
    nta_mtpu: dict[str, list[float]] = defaultdict(list)

    # Accumulators for sales_benchmarks (sale_price >= 100000)
    nta_sales: dict[tuple[int, str, str], list[tuple[int, int, float | None]]] = defaultdict(list)
    boro_sales: dict[tuple[int, str], list[tuple[int, int, float | None]]] = defaultdict(list)

    query = """
        SELECT
            borough,
            taxclass,
            property_type,
            units_resolved,
            market_value,
            assessed_value,
            taxable_assessed,
            net_tax,
            total_abatement_amount,
            effective_rate,
            monthly_tax_per_unit,
            sale_price,
            year_built,
            ct2020,
            nta2020
        FROM properties
    """

    for (
        borough,
        taxclass,
        property_type,
        units_resolved,
        market_value,
        assessed_value,
        taxable_assessed,
        net_tax,
        total_abatement_amount,
        effective_rate,
        monthly_tax_per_unit,
        sale_price,
        year_built,
        ct2020,
        raw_nta,
    ) in cur.execute(query):
        boro = int(borough)
        tc = str(taxclass or "")
        ptype = str(property_type or "unknown")
        units = int(units_resolved or 0)
        mv = int(market_value or 0)
        av = int(assessed_value or 0)
        tav = int(taxable_assessed or 0)
        nt = int(net_tax or 0)
        ab = int(total_abatement_amount or 0)
        er = float(effective_rate) if effective_rate is not None else None
        mtpu = float(monthly_tax_per_unit) if monthly_tax_per_unit is not None else None

        # 1. tax_class_summary
        if tc not in tc_stats:
            tc_stats[tc] = [0, 0, 0, 0, 0, 0, 0]
        s_tc = tc_stats[tc]
        s_tc[0] += 1
        s_tc[1] += units
        s_tc[2] += mv
        s_tc[3] += av
        s_tc[4] += tav
        s_tc[5] += nt
        s_tc[6] += ab
        if er is not None and mv > 0:
            tc_rates[tc].append(er)
        if mtpu is not None and mtpu > 0:
            tc_mtpu[tc].append(mtpu)

        # 2. borough_property_summary
        bp_key = (boro, ptype)
        if bp_key not in bp_stats:
            bp_stats[bp_key] = [0, 0, 0, 0, 0, 0]
        s_bp = bp_stats[bp_key]
        s_bp[0] += 1
        s_bp[1] += units
        s_bp[2] += mv
        s_bp[3] += av
        s_bp[4] += nt
        s_bp[5] += ab
        if er is not None and mv > 0:
            bp_rates[bp_key].append(er)

        # 3. nta_tax_burden
        nta = resolve_nta(raw_nta, ct2020, crosswalk)
        if nta:
            nta_boro_counts[nta][boro] += 1
            s_nta = nta_stats[nta]
            s_nta[0] += 1
            if ab > 0:
                s_nta[1] += 1
                s_nta[2] += ab
            if er is not None and mv > 0:
                if tc.startswith("1"):
                    nta_c1_rates[nta].append(er)
                elif tc.startswith("2"):
                    nta_c2_rates[nta].append(er)
            if mtpu is not None and mtpu > 0:
                nta_mtpu[nta].append(mtpu)

        # 4. sales_benchmarks
        if sale_price is not None and int(sale_price) >= 100000:
            sp = int(sale_price)
            yb = int(year_built) if (year_built is not None and int(year_built) >= 1700) else 0
            er_sale = er if (er is not None and mv > 0) else None
            boro_sales[(boro, ptype)].append((sp, yb, er_sale))
            if nta:
                nta_sales[(boro, nta, ptype)].append((sp, yb, er_sale))

    counts: dict[str, int] = {}

    # Write tax_class_summary.csv
    tc_rows = []
    for tc in sorted(tc_stats, key=lambda k: (TAXCLASS_ORDER.get(k, 99), k)):
        p_cnt, u_tot, mv_tot, av_tot, tav_tot, nt_tot, ab_tot = tc_stats[tc]
        weighted_er = (nt_tot / mv_tot) if mv_tot > 0 else None
        med_er = median(tc_rates[tc])
        med_mtpu = median(tc_mtpu[tc])
        tc_rows.append([
            tc,
            p_cnt,
            u_tot,
            mv_tot,
            av_tot,
            tav_tot,
            nt_tot,
            ab_tot,
            fmt_float(weighted_er, 6),
            fmt_float(med_er, 6),
            fmt_float(med_mtpu, 2),
        ])
    counts["tax_class_summary.csv"] = write_csv(
        out_dir / "tax_and_budget" / "tax_class_summary.csv",
        [
            "taxclass",
            "parcel_count",
            "total_units",
            "total_market_value",
            "total_assessed_value",
            "total_taxable_assessed",
            "total_net_tax",
            "total_abatement_amount",
            "weighted_effective_rate",
            "median_effective_rate",
            "median_monthly_tax_per_unit",
        ],
        tc_rows,
    )

    # Write borough_property_summary.csv
    bp_rows = []
    for (boro, ptype) in sorted(bp_stats):
        p_cnt, u_tot, mv_tot, av_tot, nt_tot, ab_tot = bp_stats[(boro, ptype)]
        weighted_er = (nt_tot / mv_tot) if mv_tot > 0 else None
        med_er = median(bp_rates[(boro, ptype)])
        bp_rows.append([
            boro,
            BOROUGH_NAMES.get(boro, ""),
            ptype,
            p_cnt,
            u_tot,
            mv_tot,
            av_tot,
            nt_tot,
            ab_tot,
            fmt_float(weighted_er, 6),
            fmt_float(med_er, 6),
        ])
    counts["borough_property_summary.csv"] = write_csv(
        out_dir / "tax_and_budget" / "borough_property_summary.csv",
        [
            "borough",
            "borough_name",
            "property_type",
            "parcel_count",
            "total_units",
            "total_market_value",
            "total_assessed_value",
            "total_net_tax",
            "total_abatement_amount",
            "weighted_effective_rate",
            "median_effective_rate",
        ],
        bp_rows,
    )

    # Write nta_tax_burden.csv
    nta_rows = []
    for nta in sorted(nta_stats):
        p_cnt, ab_cnt, ab_usd = nta_stats[nta]
        boro = max(nta_boro_counts[nta].items(), key=lambda kv: kv[1])[0]
        demo_inc, demo_rent, demo_renter = nta_demo.get(nta, (None, None, None))
        nta_rows.append((
            boro,
            nta,
            [
                nta,
                boro,
                BOROUGH_NAMES.get(boro, ""),
                p_cnt,
                fmt_float(median(nta_c1_rates[nta]), 6),
                fmt_float(median(nta_c2_rates[nta]), 6),
                fmt_float(median(nta_mtpu[nta]), 2),
                ab_cnt,
                ab_usd,
                fmt_int(demo_inc),
                fmt_int(demo_rent),
                fmt_float(demo_renter, 4),
            ],
        ))
    nta_rows.sort(key=lambda item: (item[0], item[1]))
    counts["nta_tax_burden.csv"] = write_csv(
        out_dir / "tax_and_budget" / "nta_tax_burden.csv",
        [
            "nta2020",
            "borough",
            "borough_name",
            "parcel_count",
            "class1_median_eff_rate",
            "class2_median_eff_rate",
            "median_monthly_tax_per_unit",
            "abated_parcels",
            "total_abatement_usd",
            "tract_median_household_income",
            "tract_median_gross_rent",
            "pct_renter",
        ],
        [r[2] for r in nta_rows],
    )

    # Write nta_recent_sales_summary.csv (requiring n >= 5)
    nta_sale_rows = []
    for (boro, nta, ptype) in sorted(nta_sales):
        recs = nta_sales[(boro, nta, ptype)]
        if len(recs) < 5:
            continue
        prices = sorted(r[0] for r in recs)
        years = [r[1] for r in recs if r[1] > 0]
        ers = [r[2] for r in recs if r[2] is not None]
        nta_sale_rows.append([
            boro,
            BOROUGH_NAMES.get(boro, ""),
            nta,
            ptype,
            len(recs),
            prices[0],
            fmt_int(quantile(prices, 0.25)),
            fmt_int(quantile(prices, 0.50)),
            fmt_int(quantile(prices, 0.75)),
            fmt_int(median(years)),
            fmt_float(median(ers), 6),
        ])
    counts["nta_recent_sales_summary.csv"] = write_csv(
        out_dir / "sales_benchmarks" / "nta_recent_sales_summary.csv",
        [
            "borough",
            "borough_name",
            "nta2020",
            "property_type",
            "sale_count",
            "min_sale_price",
            "p25_sale_price",
            "median_sale_price",
            "p75_sale_price",
            "median_year_built",
            "median_effective_rate",
        ],
        nta_sale_rows,
    )

    # Write borough_property_type_sales.csv (requiring n >= 5)
    boro_sale_rows = []
    for (boro, ptype) in sorted(boro_sales):
        recs = boro_sales[(boro, ptype)]
        if len(recs) < 5:
            continue
        prices = sorted(r[0] for r in recs)
        years = [r[1] for r in recs if r[1] > 0]
        ers = [r[2] for r in recs if r[2] is not None]
        boro_sale_rows.append([
            boro,
            BOROUGH_NAMES.get(boro, ""),
            ptype,
            len(recs),
            prices[0],
            fmt_int(quantile(prices, 0.25)),
            fmt_int(quantile(prices, 0.50)),
            fmt_int(quantile(prices, 0.75)),
            fmt_int(median(years)),
            fmt_float(median(ers), 6),
        ])
    counts["borough_property_type_sales.csv"] = write_csv(
        out_dir / "sales_benchmarks" / "borough_property_type_sales.csv",
        [
            "borough",
            "borough_name",
            "property_type",
            "sale_count",
            "min_sale_price",
            "p25_sale_price",
            "median_sale_price",
            "p75_sale_price",
            "median_year_built",
            "median_effective_rate",
        ],
        boro_sale_rows,
    )

    return counts


def classify_open_bc_bin(open_bc: int) -> str:
    if open_bc <= 0:
        return "0"
    if open_bc <= 4:
        return "1-4"
    if open_bc <= 9:
        return "5-9"
    if open_bc <= 19:
        return "10-19"
    if open_bc <= 49:
        return "20-49"
    return "50+"


def build_housing_and_crossover_tables(
    conn: sqlite3.Connection,
    out_dir: Path,
    crosswalk: dict[str, str],
    nta_demo: dict[str, tuple[int | None, int | None, float | None]],
) -> dict[str, int]:
    cur = conn.cursor()
    counts: dict[str, int] = {}

    # 1. borough_housing_summary.csv
    bh_rows = []
    for (
        boro,
        matched,
        with_bc,
        tot_bc,
        tot_c,
        tot_all,
        tot_lit,
        with_harass,
        tot_harass,
    ) in cur.execute(
        """
        SELECT
            p.borough,
            COUNT(*) AS matched_buildings,
            SUM(CASE WHEN COALESCE(w.open_bc, 0) > 0 THEN 1 ELSE 0 END) AS buildings_with_open_bc,
            SUM(COALESCE(w.open_bc, 0)) AS total_open_bc,
            SUM(COALESCE(w.open_c, 0)) AS total_open_c,
            SUM(COALESCE(w.all_viol, 0)) AS total_all_violations,
            SUM(COALESCE(w.litigations, 0)) AS total_hpd_litigations,
            SUM(CASE WHEN COALESCE(w.harassment_findings, 0) > 0 THEN 1 ELSE 0 END) AS buildings_with_harassment_finding,
            SUM(COALESCE(w.harassment_findings, 0)) AS total_harassment_findings
        FROM properties p
        JOIN wml w USING (bbl)
        GROUP BY p.borough
        ORDER BY p.borough
        """
    ):
        bh_rows.append([
            int(boro),
            BOROUGH_NAMES.get(int(boro), ""),
            int(matched),
            int(with_bc),
            int(tot_bc),
            int(tot_c),
            int(tot_all),
            int(tot_lit),
            int(with_harass),
            int(tot_harass),
        ])
    counts["borough_housing_summary.csv"] = write_csv(
        out_dir / "housing" / "borough_housing_summary.csv",
        [
            "borough",
            "borough_name",
            "matched_buildings",
            "buildings_with_open_bc",
            "total_open_bc",
            "total_open_c",
            "total_all_violations",
            "total_hpd_litigations",
            "buildings_with_harassment_finding",
            "total_harassment_findings",
        ],
        bh_rows,
    )

    # Single scan over properties JOIN wml for:
    # - violation_load_vs_tax_rate.csv
    # - nta_housing_and_tax.csv
    # - abated_high_violation_buildings.csv
    # - harassment_abated_buildings.csv
    bin_counts: dict[str, list[int]] = {b: [0, 0, 0, 0] for b in OPEN_BC_BIN_ORDER}
    bin_ers: dict[str, list[float]] = defaultdict(list)
    bin_mtpus: dict[str, list[float]] = defaultdict(list)

    nta_boro_counts: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    # [matched, c2_cnt, units, c2_mv, c2_nt, abated_cnt, ab_usd, open_bc, open_c, lit, harass]
    nta_agg: dict[str, list[int]] = defaultdict(lambda: [0] * 11)
    nta_c2_ers: dict[str, list[float]] = defaultdict(list)

    abated_high_viol: list[tuple[int, str, list[object]]] = []
    harassment_abated: list[tuple[int, str, list[object]]] = []

    join_query = """
        SELECT
            p.bbl,
            p.full_address,
            p.borough,
            p.zip,
            p.taxclass,
            p.bldg_class,
            p.property_type,
            p.owner,
            p.units_resolved,
            p.year_built,
            p.market_value,
            p.net_tax,
            p.effective_rate,
            p.monthly_tax_per_unit,
            p.has_j51,
            p.total_abatement_amount,
            p.ct2020,
            p.nta2020,
            COALESCE(w.open_bc, 0),
            COALESCE(w.open_c, 0),
            COALESCE(w.litigations, 0),
            COALESCE(w.harassment_findings, 0)
        FROM properties p
        JOIN wml w USING (bbl)
    """

    for (
        bbl,
        full_address,
        borough,
        zip_code,
        taxclass,
        bldg_class,
        property_type,
        owner,
        units_resolved,
        year_built,
        market_value,
        net_tax,
        effective_rate,
        monthly_tax_per_unit,
        has_j51,
        total_abatement_amount,
        ct2020,
        raw_nta,
        open_bc,
        open_c,
        litigations,
        harassment_findings,
    ) in cur.execute(join_query):
        boro = int(borough)
        tc = str(taxclass or "")
        ptype = str(property_type or "")
        units = int(units_resolved or 0)
        mv = int(market_value or 0)
        nt = int(net_tax or 0)
        er = float(effective_rate) if effective_rate is not None else 0.0
        mtpu = float(monthly_tax_per_unit) if monthly_tax_per_unit is not None else None
        j51 = int(has_j51 or 0)
        ab = int(total_abatement_amount or 0)
        bc = int(open_bc)
        oc = int(open_c)
        lit = int(litigations)
        harass = int(harassment_findings)
        nta = resolve_nta(raw_nta, ct2020, crosswalk)

        # Flagship "Pays Twice": Class 2 rental buildings
        if tc == "2" and ptype == "rental":
            b = classify_open_bc_bin(bc)
            bs = bin_counts[b]
            bs[0] += 1
            bs[1] += units
            if ab > 0:
                bs[2] += 1
                bs[3] += ab
            if mv > 0:
                bin_ers[b].append(er)
            if mtpu is not None and mtpu > 0:
                bin_mtpus[b].append(mtpu)

        # Neighborhood housing & tax join
        if nta:
            nta_boro_counts[nta][boro] += 1
            ag = nta_agg[nta]
            ag[0] += 1
            if tc.startswith("2"):
                ag[1] += 1
                ag[3] += mv
                ag[4] += nt
                if mv > 0:
                    nta_c2_ers[nta].append(er)
            ag[2] += units
            if ab > 0:
                ag[5] += 1
                ag[6] += ab
            ag[7] += bc
            ag[8] += oc
            ag[9] += lit
            ag[10] += harass

        # BBL-level crossover subsets (NEVER include owner string)
        need_abated_viol = ptype in ("rental", "coop", "condo") and ab > 0 and bc >= 20
        need_harass_abated = harass > 0 and ab > 0
        # Privacy gate (docs/LEGAL_AND_PRIVACY.md Rule 2): never publish the address of a
        # likely owner-occupied home. Drop 1-3 family parcels and small non-corporate buildings.
        small_private = ptype == "1-3_family" or (not is_corporate_entity(owner) and (units or 0) <= 4)
        if (need_abated_viol or need_harass_abated) and not small_private:
            yb_str = str(int(year_built)) if (year_built is not None and int(year_built) >= 1700) else ""
            bbl_row: list[object] = [
                str(bbl),
                (full_address or "").strip(),
                boro,
                (zip_code or "").strip(),
                tc,
                (bldg_class or "").strip(),
                ptype,
                is_corporate_entity(owner),
                units,
                yb_str,
                mv,
                nt,
                fmt_float(er, 6),
                j51,
                ab,
                bc,
                oc,
                lit,
                harass,
                nta,
            ]
            if need_abated_viol:
                abated_high_viol.append((-ab, str(bbl), bbl_row))
            if need_harass_abated:
                harassment_abated.append((-ab, str(bbl), bbl_row))

    # 2. Write violation_load_vs_tax_rate.csv
    vl_rows = []
    for b in OPEN_BC_BIN_ORDER:
        b_cnt, u_tot, ab_cnt, ab_usd = bin_counts[b]
        ers = bin_ers[b]
        mtpus = bin_mtpus[b]
        avg_er = (sum(ers) / len(ers)) if ers else None
        med_er = median(ers)
        avg_mtpu = (sum(mtpus) / len(mtpus)) if mtpus else None
        vl_rows.append([
            b,
            b_cnt,
            u_tot,
            fmt_float(avg_er, 6),
            fmt_float(med_er, 6),
            fmt_float(avg_mtpu, 2),
            ab_cnt,
            ab_usd,
        ])
    counts["violation_load_vs_tax_rate.csv"] = write_csv(
        out_dir / "crossover" / "violation_load_vs_tax_rate.csv",
        [
            "open_bc_bin",
            "building_count",
            "total_units",
            "avg_effective_rate",
            "median_effective_rate",
            "avg_monthly_tax_per_unit",
            "abated_building_count",
            "total_abatement_usd",
        ],
        vl_rows,
    )

    # 3. Write nta_housing_and_tax.csv
    nht_rows = []
    for nta in sorted(nta_agg):
        ag = nta_agg[nta]
        boro = max(nta_boro_counts[nta].items(), key=lambda kv: kv[1])[0]
        demo_inc, demo_rent, demo_renter = nta_demo.get(nta, (None, None, None))
        c2_weighted = (ag[4] / ag[3]) if ag[3] > 0 else None
        bc_per_100 = (ag[7] * 100.0 / ag[2]) if ag[2] > 0 else None
        nht_rows.append((
            boro,
            nta,
            [
                nta,
                boro,
                BOROUGH_NAMES.get(boro, ""),
                ag[0],
                ag[1],
                ag[2],
                fmt_float(median(nta_c2_ers[nta]), 6),
                fmt_float(c2_weighted, 6),
                ag[5],
                ag[6],
                ag[7],
                fmt_float(bc_per_100, 2),
                ag[8],
                ag[9],
                ag[10],
                fmt_int(demo_inc),
                fmt_int(demo_rent),
                fmt_float(demo_renter, 4),
            ],
        ))
    nht_rows.sort(key=lambda item: (item[0], item[1]))
    counts["nta_housing_and_tax.csv"] = write_csv(
        out_dir / "crossover" / "nta_housing_and_tax.csv",
        [
            "nta2020",
            "borough",
            "borough_name",
            "matched_buildings",
            "class2_buildings",
            "total_units",
            "class2_median_eff_rate",
            "class2_weighted_eff_rate",
            "abated_buildings",
            "total_abatement_usd",
            "total_open_bc",
            "open_bc_per_100_units",
            "total_open_c",
            "total_hpd_litigations",
            "total_harassment_findings",
            "tract_median_household_income",
            "tract_median_gross_rent",
            "pct_renter",
        ],
        [r[2] for r in nht_rows],
    )

    bbl_headers = [
        "bbl",
        "full_address",
        "borough",
        "zip",
        "taxclass",
        "bldg_class",
        "property_type",
        "is_corporate_owner",
        "units_resolved",
        "year_built",
        "market_value",
        "net_tax",
        "effective_rate",
        "has_j51",
        "total_abatement_amount",
        "open_bc",
        "open_c",
        "litigations",
        "harassment_findings",
        "nta2020",
    ]

    # 4. Write abated_high_violation_buildings.csv (all rows if < 250KB, else top 500)
    abated_high_viol.sort(key=lambda item: (item[0], item[1]))
    abated_path = out_dir / "crossover" / "abated_high_violation_buildings.csv"
    n_written = write_csv(abated_path, bbl_headers, [r[2] for r in abated_high_viol])
    if abated_path.stat().st_size >= 250 * 1024:
        n_written = write_csv(abated_path, bbl_headers, [r[2] for r in abated_high_viol[:500]])
    counts["abated_high_violation_buildings.csv"] = n_written

    # 5. Write harassment_abated_buildings.csv
    harassment_abated.sort(key=lambda item: (item[0], item[1]))
    counts["harassment_abated_buildings.csv"] = write_csv(
        out_dir / "crossover" / "harassment_abated_buildings.csv",
        bbl_headers,
        [r[2] for r in harassment_abated],
    )

    return counts


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate deterministic CSV subsets from the NYC tax + housing SQLite database."
    )
    parser.add_argument(
        "--sqlite",
        type=Path,
        default=default_sqlite_path(),
        help="Path to combined.sqlite or module3.sqlite.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=REPO_ROOT / "datasets",
        help="Output datasets root directory (default: <repo>/datasets).",
    )
    parser.add_argument(
        "--crosswalk",
        type=Path,
        default=CROSSWALK_PATH,
        help="Path to ct2020 -> nta2020 neighborhood crosswalk CSV.",
    )
    parser.add_argument(
        "--only",
        choices=("all", "tax", "housing"),
        default="all",
        help="tax: tax_and_budget + sales_benchmarks tables only (needs properties, census_tracts); "
        "housing: housing + crossover tables only (also needs wml); all: both (default).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    sqlite_path = args.sqlite.resolve()
    if not sqlite_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {sqlite_path}")
    if sqlite_path.stat().st_size < 1024:
        raise RuntimeError(
            f"SQLite file {sqlite_path} appears to be an unhydrated Git LFS pointer "
            f"({sqlite_path.stat().st_size} bytes). Pass --sqlite /path/to/combined.sqlite."
        )

    crosswalk = load_ct2020_crosswalk(args.crosswalk.resolve())
    conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    try:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            )
        }
        required = {"properties", "census_tracts"}
        missing = required - tables
        if missing:
            raise RuntimeError(
                f"SQLite database {sqlite_path} is missing required tables: {sorted(missing)}"
            )

        nta_demo = load_nta_demographics(conn, crosswalk)
        counts = {}
        if args.only != "housing":
            counts.update(build_tax_and_sales_tables(conn, args.out_dir, crosswalk, nta_demo))
        if args.only != "tax":
            if "wml" not in tables:
                raise RuntimeError(
                    f"SQLite database {sqlite_path} has no `wml` table, so housing and crossover "
                    "tables cannot be built. Pass --only tax to build the tax and sales tables "
                    "from module3.sqlite, or --sqlite combined.sqlite for everything."
                )
            counts.update(build_housing_and_crossover_tables(conn, args.out_dir, crosswalk, nta_demo))
    finally:
        conn.close()

    for name, row_count in sorted(counts.items()):
        print(f"{name}: {row_count} rows")


if __name__ == "__main__":
    main()
