# System Architecture: `nyc-civic-data`

`nyc-civic-data` unifies the data engineering, canonical key normalization, and public subset distribution behind [Paper Route NYC](https://paperroute.nyc). Across New York City and New York State agencies, public records covering the same physical building or legal rule are fragmented across incompatible identifier formats, retired Socrata views, borough-specific spreadsheets, and unindexed statutory text. This repository resolves those sources into deterministic, provenance-carrying datasets that reporters, researchers, and civic engineers can query directly or rebuild from scratch.

## Design Principles

1. **Deterministic joins before analytics.** Every parcel identifier, street address, and statutory cross-reference passes through shared normalizers in `pkg/nyc_civic/` before any cross-domain join executes.
2. **Mechanical provenance.** In our housing accountability store (`app.fact`), every record carries `source_dataset`, `source_pk`, `source_row_url`, and `source_timestamp`. Aggregations are pure arithmetic over traceable official records.
3. **Right-sized storage tiers.** Parcel-wide fiscal snapshots (`1,085,019` FY2026 lots) ship in an embedded Git LFS SQLite database (`module3.sqlite`) for instant local querying. High-cardinality multi-year agency histories (`153.6M+` rows across 20 datasets) live in PostgreSQL (`rml`) and export audited, PII-free summary tables into `datasets/`.
4. **Privacy by construction.** Tenant identities, complainant names, and natural-person home addresses are excluded at the projection and export boundary, never hidden solely in frontend UI code. One deliberate exception: `module3.sqlite` keeps DOF's public `owner` column as published on the roll (maintainer decision, see [`LEGAL_AND_PRIVACY.md`](LEGAL_AND_PRIVACY.md) Rule 3). `make public-db` writes an owner-free copy.

---

## 1. End-to-End Multi-Domain ETL DAG

The pipeline ingests more than 30 public government feeds across seven civic domains, normalizes join keys through `pkg/nyc_civic/`, materializes domain databases, and exports lightweight, PII-free extracts to `datasets/` and `site/catalog.json`.

```mermaid
flowchart TD
    subgraph Sources["Upstream Public Government Feeds (30+ Sources)"]
        S_DOF["NYC DOF Socrata & Rolling Sales (8y4t-faws, rgyu-ii48, muvi-b6kx, y7az-s7wc, XLSX)"]
        S_DCP["NYC DCP PLUTO & NTA2020 Boundaries (64uk-42ks, t4u8-ceg4)"]
        S_HPD["NYC HPD Registrations, Contacts, Violations, Complaints, Litigations (tesw-yqqr, feu5-w2e2, wvxf-dwi5, ygpa-z7cr, 59kj-x8nc, kj4p-ruqc)"]
        S_DOB["NYC DOB & OATH Enforcement (3h2n-5cm9, 6bgk-3dad, eabe-havv, rjte-hkhv, a3tu-zh2h)"]
        S_ACRIS["NYC DOF ACRIS Deeds, Mortgages, Legals, Parties (bnx9-e6tj, 8h5j-fqxa, 636b-3b5g, qjp4-ri2f)"]
        S_CIVIC["Marshals Evictions, 311 Housing, NYC CFB Bulk (6z8x-wfk4, erm2-nwe9, nyccfb.info)"]
        S_CEN["US Census ACS 5-Year API & Batch Geocoder (B19013, B03002, B25064, B25003)"]
        S_VITA["NYC DCWP VITA Sites, IRS Form 13614-C AcroForm, Vetted Aid Registry"]
        S_LAW["NYS Senate Open Legislation API v3 (RPTL, Tax Law, MDL, RPAPL)"]
        S_HIST["NYC Council Adopted Budget, CUNY ISLG Fiscal Flow, 1975 FEA Statutes"]
        S_MTA["MTA Keyless GTFS-RT Feeds (LIRR & Metro-North Protobuf + Ext 1005)"]
    end

    subgraph Core["Shared Normalizer Package (pkg/nyc_civic)"]
        N_BBL["bbl.py (10-digit BBL & BBLE, Condo Lot Ranges)"]
        N_ADDR["address.py (Borough-Aware Street & Ordinal Canonicalizer)"]
        N_CITE["ny_citations.py (Deterministic Statute & English-Number Parser)"]
    end

    subgraph Engines["Domain ETL Pipelines (etl/*)"]
        E_TAX["etl/tax_roll (5-Stage FY2026 Property Tax & Condo Subsidy Engine)"]
        E_HOUS["etl/housing (Socrata Keyset Delta Ingest, Fact Projections, Portfolio Graph)"]
        E_CROSS["etl/crossover (BBL Tax x Housing Enforcement & Sales Benchmark Builder)"]
        E_PREP["etl/tax_prep (377-Field 13614-C Mapper & 29-Language Resource Matcher)"]
        E_LAW["etl/tax_law (Statutory Reference Graph & 41-Item Anomaly Verifier)"]
        E_TRAN["etl/transit (GTFS-RT Protobuf + Track/TrainStatus Ext 1005 Decoder)"]
    end

    subgraph Stores["Analytical Stores"]
        DB_SQLITE["module3.sqlite (Git LFS: 1,085,019 Parcels, 2,327 Census Tracts)"]
        DB_PG["PostgreSQL rml (153.6M app.fact Rows, 121.5K Portfolios, 1.16M Addresses)"]
    end

    subgraph Outputs["Committed Public Extracts & Live Paper Route Tools"]
        D_SUB["datasets/* (CC0-1.0 PII-Free CSV, JSON, JSONL Subsets)"]
        D_CAT["site/catalog.json (Machine-Readable Portal Manifest)"]
        T_TOOLS["Live Civic Tools (whopaystaxes.nyc, whosmylandlord.nyc, househunches.casa, letspaytaxes.nyc, whosdeadnow.nyc)"]
    end

    S_DOF --> N_BBL
    S_DCP --> N_BBL
    S_HPD --> N_BBL
    S_HPD --> N_ADDR
    S_DOB --> N_BBL
    S_ACRIS --> N_BBL
    S_ACRIS --> N_ADDR
    S_CIVIC --> N_ADDR
    S_LAW --> N_CITE

    N_BBL --> E_TAX
    N_BBL --> E_HOUS
    N_ADDR --> E_HOUS
    S_CEN --> E_TAX
    E_TAX --> DB_SQLITE
    E_HOUS --> DB_PG

    DB_SQLITE --> E_CROSS
    DB_PG --> E_CROSS
    S_DOF --> E_CROSS

    S_VITA --> E_PREP
    N_CITE --> E_LAW
    S_HIST --> D_SUB
    S_MTA --> E_TRAN

    DB_SQLITE --> D_SUB
    DB_PG --> D_SUB
    E_CROSS --> D_SUB
    E_PREP --> D_SUB
    E_LAW --> D_SUB
    E_TRAN --> D_SUB

    D_SUB --> D_CAT
    DB_SQLITE --> T_TOOLS
    DB_PG --> T_TOOLS
    D_SUB --> T_TOOLS
```

---

## 2. Cross-Domain Entity-Relationship and Join Key Graph

Seven canonical keys tie our datasets together without heuristic fuzzy matching on unverified strings:

- **`BBL` (`10`-character string, `[1-5]\d{5}\d{4}`):** Primary parcel key joining DOF assessments, PLUTO land use, ACRIS deeds and mortgages, HPD building registrations, HPD violations, OATH penalties, and crossover subsets.
- **`CT2020` (`11`-digit GEOID, `36` + 3-digit county FIPS + 6-digit tract):** Connects every parcel to US Census ACS 5-year household income, gross rent, renter share, and demographic tables. Avoiding bare 6-digit tract numbers prevents cross-borough collisions.
- **`NTA2020` (DCP Neighborhood Tabulation Area code, e.g. `BK0101`):** Joins parcel-level tax burdens and arms-length DOF Rolling Sales benchmarks at the neighborhood level.
- **`CONDO_NO` (integer DOF condominium declaration number):** Groups individual condominium unit lots (`7501`-`7599` billing lots and `1001+` unit lots) into whole-building complexes for the Top 200 Condo Subsidy Index.
- **`REGISTRATION_ID` (integer HPD registration key):** Links multiple-dwelling registrations (`tesw-yqqr`) to corporate owners, head officers, and managing agents (`feu5-w2e2`).
- **`PORTFOLIO_ID` (resolved graph component key):** Connects HPD registered corporate entities and business addresses into `121,471` landlord portfolios across `212,703` buildings.
- **`STATUTE_CITE` (canonical NY statutory node ID, e.g. `RPTL:467-m` or `RPTL:421-a`):** Links property exemption and abatement program codes (`muvi-b6kx`, `rgyu-ii48`) to NYS Senate Open Legislation statutory provisions and cross-reference edges.

```mermaid
erDiagram
    PARCEL_PROPERTIES {
        string bbl PK "10-digit Borough-Block-Lot"
        string ct2020 FK "11-digit 2020 Census Tract GEOID"
        string nta2020 FK "DCP 2020 Neighborhood Tabulation Area"
        int condo_no FK "DOF Condominium Declaration Number"
        string taxclass "1, 2, 2a, 2b, 2c, 3, or 4"
        int market_value "DOF FY2026 Full Market Value"
        int net_tax "Annual Net Property Tax Billed"
        float effective_rate "net_tax divided by market_value"
        int total_abatement_amount "Annual Tax Abatement Dollars"
    }

    CENSUS_TRACTS {
        string ct2020 PK "11-digit State+County+Tract GEOID"
        string nta2020 FK "Neighborhood Tabulation Area"
        int median_household_income "ACS 5-Year B19013"
        int median_gross_rent "ACS 5-Year B25064"
        float pct_renter "ACS 5-Year B25003"
    }

    NTA_SALES_BENCHMARKS {
        string nta2020 PK "DCP 2020 NTA Code"
        string property_category PK "1-3 Family, Condo, Coop, Rental"
        int sale_count "Arms-Length DOF Rolling Sales Count"
        int median_sale_price "Median Arms-Length Sale Price"
        float median_price_per_sqft "Median Price per Gross SqFt"
    }

    CONDO_COMPLEX_INDEX {
        int condo_no PK "DOF Condominium Number"
        string borough "Borough Name"
        int total_units "Aggregated Residential Units"
        int total_market_value "Summed Unit Market Values"
        int actual_tax "Summed Unit Net Taxes"
        int annual_subsidy "Counterfactual vs Citywide Rate Gap"
    }

    HPD_REGISTRATIONS {
        int registration_id PK "HPD Multiple Dwelling Registration ID"
        string bbl FK "10-digit Normalized Parcel BBL"
        int building_id "HPD Building Identifier"
        date last_registration_date "Latest Filing Date"
    }

    PORTFOLIO_ENTITIES {
        string portfolio_id PK "Resolved Landlord Graph Component ID"
        int registration_id FK "Linked HPD Registration ID"
        int bbl_count "Total Registered Buildings in Portfolio"
        int open_violations_b "Open Hazardous Class B Count"
        int open_violations_c "Open Immediately Hazardous Class C Count"
        float oath_penalties "Total Adjudicated OATH Penalties"
    }

    HOUSING_APP_FACT {
        bigint fact_id PK "Immutable Surrogate Fact Key"
        string bbl FK "10-digit Parcel BBL (Nullable)"
        string source_dataset "Canonical 20-Dataset Registry Slug"
        string source_pk "Upstream Agency Record Primary Key"
        string source_row_url "Deep Link to Official Record"
        timestamptz source_timestamp "Official Upstream Event Timestamp"
        jsonb payload "Null-Stripped Official Record Fields"
    }

    NY_STATUTE_PROVISIONS {
        string statute_cite PK "Canonical Citation e.g. RPTL:467-m"
        string law_id "Consolidated Law Code e.g. RPTL, TAX"
        string section "Normalized Section Number"
        int in_degree "Incoming Statutory Cross-References"
        float pagerank "Statutory Centrality Score"
    }

    CENSUS_TRACTS ||--o{ PARCEL_PROPERTIES : "enriches via CT2020"
    NTA_SALES_BENCHMARKS ||--o{ PARCEL_PROPERTIES : "benchmarks via NTA2020"
    CONDO_COMPLEX_INDEX ||--o{ PARCEL_PROPERTIES : "groups units via CONDO_NO"
    PARCEL_PROPERTIES ||--o{ HPD_REGISTRATIONS : "registers via BBL"
    HPD_REGISTRATIONS }o--|| PORTFOLIO_ENTITIES : "resolves via REGISTRATION_ID"
    PARCEL_PROPERTIES ||--o{ HOUSING_APP_FACT : "attaches facts via BBL"
    NY_STATUTE_PROVISIONS ||--o{ PARCEL_PROPERTIES : "governs exemptions via STATUTE_CITE"
```

---

## 3. Idempotent Socrata Ingest, Provenance Upsert, and PII-Free Export Flow

High-volume NYC Open Data tables (`wvxf-dwi5` HPD Violations at 11.2M rows, `ygpa-z7cr` HPD Complaints & Problems at 16.2M rows, `636b-3b5g` ACRIS Parties at 46.4M rows) break naive offset pagination and contain upstream duplicate keys within single API responses. Our housing and crossover pipelines enforce a five-step idempotent lifecycle:

1. **Keyset pagination on Socrata internal `:id`.** SODA v2 queries request `$select=*,:id`, `$order=:id`, and `$where=(watermark_filter) AND (:id > '<last_id>')` in 50,000-row pages, applying a 7-day watermark lookback to capture retroactive agency status edits.
2. **In-batch deduplication and typed `jsonb_to_recordset` upsert.** Raw tables in `public.*` belong exclusively to loaders. Locally computed graph columns (such as `portfolio_id` on `hpd_contacts`) are protected via `skip_update`.
3. **Append-idempotent projection into `app.fact`.** Per-dataset SQL projections (`db/facts/<slug>.sql`) normalize BBLs, strip null noise, attach deep provenance URLs, and upsert on `(source_dataset, source_pk)`.
4. **Portfolio graph and materialized rollups.** Entity resolution connects corporate officers and shared business addresses from HPD registrations into `app.portfolio_aggregate` and `app.address_index`.
5. **PII-redacted public subset export.** Crossover and portal exporters compute statistical aggregates and building-level enforcement summaries while dropping all owner name strings, natural-person residential addresses, and complainant fields before writing to `datasets/`. (The parcel database `module3.sqlite` itself keeps DOF's `owner` column; see Rule 3 of the legal doc.)

```mermaid
sequenceDiagram
    autonumber
    participant SODA as "NYC Open Data (SODA v2 API)"
    participant Loader as "Delta Loader (etl/housing)"
    participant Raw as "PostgreSQL public.<raw>"
    participant Fact as "PostgreSQL app.fact"
    participant Graph as "Portfolio & Crossover Views"
    participant Export as "datasets/* & site/catalog.json"

    Loader->>Fact: Read max(source_timestamp) minus 7-day safety watermark
    loop Keyset Pages (50,000 rows per batch)
        Loader->>SODA: GET /resource/{4x4}.json?$select=*,:id&$order=:id&$where=:id > last_id
        SODA-->>Loader: JSON batch with Socrata internal :id
        Loader->>Loader: Deduplicate repeated source PKs (keep latest in feed order)
        Loader->>Raw: INSERT via jsonb_to_recordset ON CONFLICT (pk) DO UPDATE
    end
    Loader->>Fact: Execute db/facts/{slug}.sql projection (normalize_bbl + source_row_url)
    Fact->>Fact: ON CONFLICT (source_dataset, source_pk) DO UPDATE payload & timestamps
    Loader->>Graph: Stamp app.dataset_freshness & refresh portfolio/building rollups
    Graph->>Export: Join BBL rollups with module3.sqlite fiscal metrics
    Export->>Export: Strip natural-person owner names & tenant PII, emit CSV/JSON + catalog.json
```

---

## Repository Layer Boundaries

| Directory / File | Responsibility | Storage & Format |
| --- | --- | --- |
| `pkg/nyc_civic/` | Pure-Python, zero-DB-dependency normalizers for NYC BBLs, borough addresses, and NY statutory citations. | Python package (`pip install -e .`) |
| `module3.sqlite` | Parcel-level tax roll (`1,085,019` properties, including DOF's public `owner` column), `2,327` census tracts, and reference rates. `make public-db` writes an owner-free copy. | SQLite 3 database tracked via Git LFS (`314 MB`) |
| `datasets/` | Human-readable, spreadsheet-friendly, PII-free extracts across all seven Paper Route domains. | CSV, JSON, JSONL (`CC0-1.0` public domain) |
| `etl/` | Reproducible extraction, normalization, statutory graph construction, GTFS-RT decoding, and subset builders. | Python 3.11+ & SQL pipelines (`AGPL-3.0-or-later`) |
| `site/` | Static open-data catalog UI and machine-readable `catalog.json` powering `data.paperroute.nyc`. | HTML, CSS, JS, JSON |
| `docs/` | Architecture, sourcing & gotchas, column-level data dictionary, legal posture, investigative briefs, and roadmap. | Markdown + Mermaid diagrams |
| `tests/` | Automated unit and data-invariant suite verifying normalizers, schema contracts, and PII redaction rules. | `pytest` suite (`make test`) |
