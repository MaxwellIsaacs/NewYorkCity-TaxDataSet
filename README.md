# nyc-civic-data

Open NYC civic data, shared normalizers, and the ETL that rebuilds all of it. This is the data layer behind [Paper Route NYC](https://paperroute.nyc): property taxes, rental housing enforcement, sales benchmarks, tax-aid intake, statute graphs and commuter rail feeds, joined on the same keys.

Formerly `NewYorkCity-TaxDataSet`. Datasets are `CC0-1.0`. Code is `AGPL-3.0-or-later`.

## What is in here

| Domain | Where | What |
| --- | --- | --- |
| Property tax and budget | `datasets/tax_and_budget/`, `module3.sqlite` (Git LFS) | 1,085,019 FY2026 parcels, tax class and borough rollups, neighborhood tax burden, the NYC-to-Albany fiscal drain, subsidized condo index, matched-value pairs |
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
| `make subsets` | Regenerate `datasets/crossover/` and sales extracts from the SQLite database |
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

- **421-a flag.** `has_421a` is `0` on every row of `module3.sqlite`, so it says nothing. Use `total_abatement_amount > 0` for abatements and `has_j51` to separate J-51. The flag is not carried into any committed extract.
- **Heat complaints are not published.** `heat_complaints` is zero on every row of the housing join the extracts are built from, so the former `heat_complaints` and `total_heat_complaints` columns were all zero. They have been removed from the housing and crossover extracts rather than published as zero complaints.
- **VITA sites are historical.** `datasets/tax_prep_and_aid/vita_sites.*` reproduces NYC Open Data `5kqf-fg3n`, whose rows were last updated in July 2019 and describe the 2019 filing season. Confirm hours and status with each provider. `zip` is parsed from the upstream mapped address because the upstream `postcode` field is empty. Upstream `ada_accessible` is empty on every row and is not published.

## Citing

See [`CITATION.cff`](CITATION.cff). Please cite the upstream agencies as well.
