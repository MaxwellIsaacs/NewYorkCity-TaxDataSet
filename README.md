# nyc-civic-data

Open NYC civic data, shared normalizers, and the ETL that rebuilds all of it. This is the data layer behind [Paper Route NYC](https://paperroute.nyc): property taxes, rental housing enforcement, sales benchmarks, tax-aid intake, statute graphs and commuter rail feeds, joined on the same keys.

Formerly `NewYorkCity-TaxDataSet`. Datasets are `CC0-1.0`. Code is `AGPL-3.0-or-later`.

## What is in here

| Domain | Where | What |
| --- | --- | --- |
| Property tax and budget | `datasets/tax_and_budget/`, `module3.sqlite` (Git LFS) | 1,085,019 parcels (labelled FY2026 but built from older rolls, see caveats), tax class and borough rollups, neighborhood tax burden, the NYC-to-Albany fiscal drain, subsidized condo index, matched-value pairs |
| Housing enforcement | `datasets/housing/`, `etl/housing/` | HPD, DOB, OATH, ACRIS, evictions, 311 and campaign finance pipeline, borough rollups |
| Tax x housing crossover | `datasets/crossover/` | Neighborhood joins of tax rate against violation load, abated buildings with heavy violations, harassment findings |
| Sales benchmarks | `datasets/sales_benchmarks/` | Median sale price and effective tax rate by borough, property type and neighborhood |
| Tax law | `etl/tax_law/` | Deterministic NY statute parser and cross-reference graph |
| Tax prep and aid | `datasets/tax_prep_and_aid/`, `etl/tax_prep/` | Free tax prep site list (historical: 2019 filing season, the last upstream update), curated aid resources, fetcher and resource matcher |
| Transit | `etl/transit/` | LIRR and Metro-North GTFS-RT decoding |

Every committed extract is listed with columns, row counts and checksums in [`site/catalog.json`](site/catalog.json).

## How the data flows

```mermaid
%%{init: {"theme":"base","flowchart":{"curve":"basis","nodeSpacing":26,"rankSpacing":56,"padding":16,"htmlLabels":false},"themeVariables":{"fontSize":"15px","lineColor":"#86868b","primaryTextColor":"#1d1d1f","clusterBkg":"#fbfbfd","clusterBorder":"#e8e8ed"}}}%%
flowchart LR
    KEYS["nyc_civic<br/>shared normalizers"]

    subgraph SRC["Public sources"]
        S1["NYC Finance,<br/>Planning, Census"]
        S2["HPD, DOB,<br/>OATH, ACRIS"]
        S3["NYS Senate<br/>Open Legislation"]
        S4["NYC Consumer<br/>Protection"]
        S5["MTA rail feeds"]
    end

    subgraph ETL["Pipelines  (etl/)"]
        ROLL["tax_roll<br/>5 stages"]
        HOUS["housing<br/>ingest and facts"]
        TLAW["tax_law<br/>statute graph"]
        PREP["tax_prep<br/>sites, matcher"]
        TRAN["transit<br/>protobuf decode"]
    end

    subgraph STORE["Stores"]
        SQL["module3.sqlite<br/>1.09M parcels"]
        PG["PostgreSQL<br/>housing facts"]
        STAT["statutes.sqlite"]
    end

    CROSS["crossover<br/>join, privacy gate"]

    subgraph OUT["Published"]
        DATA["datasets/<br/>CC0 CSV and JSON"]
        CAT["site/catalog.json"]
    end

    S1 --> ROLL --> SQL --> CROSS
    S2 --> HOUS --> PG --> CROSS
    S3 --> TLAW --> STAT
    S4 --> PREP --> DATA
    S5 --> TRAN
    CROSS --> DATA --> CAT
    KEYS -.-> ETL

    classDef src fill:#ffffff,stroke:#d2d2d7,stroke-width:1px,color:#1d1d1f,rx:12,ry:12
    classDef core fill:#1d1d1f,stroke:#1d1d1f,stroke-width:1px,color:#f5f5f7,rx:12,ry:12
    classDef etl fill:#ffffff,stroke:#0071e3,stroke-width:1.5px,color:#1d1d1f,rx:12,ry:12
    classDef store fill:#f5f5f7,stroke:#d2d2d7,stroke-width:1px,color:#1d1d1f,rx:12,ry:12
    classDef out fill:#0071e3,stroke:#0071e3,stroke-width:1px,color:#ffffff,rx:12,ry:12
    class S1,S2,S3,S4,S5 src
    class KEYS core
    class ROLL,HOUS,TLAW,PREP,TRAN,CROSS etl
    class SQL,PG,STAT store
    class DATA,CAT out
    linkStyle default stroke:#86868b,stroke-width:1.2px
```

Solid arrows move data. The dotted arrow means every pipeline calls the shared normalizers. Full detail with every dataset id is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Quick start

```bash
git clone <this repo> && cd nyc-civic-data
make test                      # pytest: normalizers plus dataset invariants
python3 -c "import csv; print(next(csv.DictReader(open('datasets/tax_and_budget/tax_class_summary.csv'))))"
git lfs pull                   # optional: the 1.09M-parcel SQLite database
```

Normalizers need no dependencies:

```python
from nyc_civic import normalize_bbl, normalize_nyc_address, parse_ny_citation
normalize_bbl("1002340056.0")                    # '1002340056'
normalize_nyc_address("45 West 13th Street")     # '45 W 13 ST'
str(parse_ny_citation("RPTL section 421-a(2)(b)"))  # 'NYS-RPTL §421-a(2)(b)'
```

`pkg/nyc_civic/address.ts` is the same address normalizer for TypeScript. The two are kept in lockstep.

## Rebuild

| Command | Effect |
| --- | --- |
| `make test` | Run the test suite |
| `make tax-subsets` | Regenerate the tax and sales extracts and the stage 5 JSON from `module3.sqlite` (JSON step needs `pip install .[etl]`) |
| `make subsets` | Regenerate every CSV, including housing and crossover, from a combined database with the `wml` table (`NYC_COMBINED_SQLITE=path`) |
| `make catalog` | Regenerate `site/catalog.json` |
| `make tax-roll` | Run the five-stage FY2026 tax roll pipeline (needs `pip install .[etl]`) |
| `make public-db` | Optional. Write `module3.public.sqlite`, the parcel database without the `owner` column |

## Docs

- [Architecture](docs/ARCHITECTURE.md): the ETL DAG, join key graph and layer boundaries
- [Sourcing and provenance](docs/SOURCING_AND_PROVENANCE.md): every upstream feed, identifier and known gotcha
- [Legal and privacy](docs/LEGAL_AND_PRIVACY.md): what is published, what is redacted, takedown workflow

## Privacy

`module3.sqlite` is published with the DOF `owner` column intact. This is a maintainer decision. The column is the public record exactly as NYC Finance publishes it on NYC Open Data (Property Valuation and Assessment Data, `8y4t-faws`), and about 798,000 of its 1,085,019 owner strings do not match the corporate-entity rule in `etl/crossover/build_subsets.py`, so the file holds on the order of 800,000 natural-person homeowner names next to their property addresses. Do not use it to contact, target or harass anyone. Corrections and takedown requests go through the workflow in [`docs/LEGAL_AND_PRIVACY.md`](docs/LEGAL_AND_PRIVACY.md#5-upstream-agency-correction-and-takedown-workflow).

If you do not need owner strings, run `make public-db`. It writes `module3.public.sqlite`, a copy with `owner` dropped and an integer `is_corporate_owner` flag added.

The CSV and JSON extracts under `datasets/` never carry owner strings, and no tenant or complainant identity is committed anywhere. Building tables carry `is_corporate_owner` instead. `tests/test_catalog_and_subsets.py` enforces this.

## Known data caveats

- **`module3.sqlite` is not a clean FY2026 roll.** Checked against DOF's own roll on NYC Open Data (`8y4t-faws`) for 300 random parcels, its market values match the FY2023 final roll for 260, the FY2024 roll for 39 and both for 1. None match FY2026. The build predates the single-roll filter now in `etl/tax_roll/pipeline/stage2_clean.py` (`PVAD_ROLL`). Two further problems affect every dollar figure in it:
  - Tax was computed with class rates that are not FY2026 rates (19.963 / 12.267 / 12.826 / 10.646 per $100, a mix of FY2021 to FY2023 rates). `tax_rates.json` now holds DOF's FY2026 rates (19.843 / 12.439 / 11.108 / 10.848).
  - Partial exemptions are not subtracted. Stage 4 taxes `curtxbtot`. DOF's taxable billable assessed value is `curtxbtot - curtxbextot`: summed over the FY2026 roll by class, that difference equals the class totals in DOF's FY2026 annual report to the $0.1M. Fully exempt parcels are zeroed, so the database is far closer to DOF than the old rollups were, but it is not DOF's number.

  Rebuild with `make tax-roll` before quoting dollar figures as FY2026.
- **Official FY2026 figures to quote instead.** NYC Department of Finance, *Annual Report on the NYC Property Tax, FY2026* (Fast Facts and Table 4): levy $37,976.6M, net levy billed after abatements and STAR $36,184.2M. Net levy over taxable market value: class 1 $5,306.9M on $781.3B (0.68%), class 2 $13,880.3M on $395.1B (3.51%), class 3 $3,145.0M on $63.2B (4.98%), class 4 $13,852.1M on $334.8B (4.14%). Class 2 pays about 5.2 times the class 1 effective rate.
- **Effective rates in the rollups include exempt property in the denominator.** `weighted_effective_rate` in `tax_class_summary.csv` and `borough_property_summary.csv` is total net tax over total market value of every parcel, including fully exempt ones. DOF excludes fully exempt property. The gap is largest for class 4 (2.71% here, 4.14% from DOF).
- **Earlier tax rollups were built from a different database.** Until December 2026, `tax_class_summary.csv`, `borough_property_summary.csv`, `nta_tax_burden.csv` and both sales benchmark files came from a `combined.sqlite` (1,101,373 parcels, $53.95B net tax) that is on the FY2026 roll but taxes fully exempt parcels: the 41,094 parcels `module3.sqlite` zeroes as fully exempt carry $13.4B of net tax there, $10.6B of it in class 4. They have been regenerated from `module3.sqlite`, and `tests/test_catalog_and_subsets.py` now checks that their totals equal the database's parcel count in `site/catalog.json`.
- **Housing and crossover extracts still come from that older database.** `datasets/housing/borough_housing_summary.csv` and the four `datasets/crossover/` files need its `wml` housing table, which is not in `module3.sqlite`, so they were not regenerated. Their tax columns (`net_tax`, `effective_rate`, class 2 rates) come from that database and do not match `module3.sqlite`. Parcels that `module3.sqlite` treats as fully exempt make up 37 of 1,698 rows in `abated_high_violation_buildings.csv`, 14 of 403 in `harassment_abated_buildings.csv`, and 2,208 of the 21,962 class 2 rental buildings behind `violation_load_vs_tax_rate.csv`, each with a nonzero tax there. Rebuilding them needs the `wml` join (see `etl/crossover/README.md`) run against a corrected tax roll.
- **`property_type` has no `rental` value in `module3.sqlite`.** 133,786 parcels that the FY2026 build classified as `rental` are labelled `coop`, so `coop` rows in `borough_property_summary.csv` and `datasets/sales_benchmarks/` include rental buildings.
- **421-a flag.** `has_421a` is `0` on every row of `module3.sqlite`, so it says nothing. Use `total_abatement_amount > 0` for abatements and `has_j51` to separate J-51. The flag is not carried into any committed extract.
- **Heat complaints are not published.** `heat_complaints` is zero on every row of the housing join the extracts are built from, so the former `heat_complaints` and `total_heat_complaints` columns were all zero. They have been removed from the housing and crossover extracts rather than published as zero complaints.
- **VITA sites are historical.** `datasets/tax_prep_and_aid/vita_sites.*` reproduces NYC Open Data `5kqf-fg3n`, whose rows were last updated in July 2019 and describe the 2019 filing season. Confirm hours and status with each provider. `zip` is parsed from the upstream mapped address because the upstream `postcode` field is empty. Upstream `ada_accessible` is empty on every row and is not published.

## Citing

See [`CITATION.cff`](CITATION.cff). Please cite the upstream agencies as well.
