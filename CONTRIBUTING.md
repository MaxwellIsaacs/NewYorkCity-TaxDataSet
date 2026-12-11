# Contributing to `nyc-civic-data`

`nyc-civic-data` is the public data catalog, subset archive, and reproducible ETL monorepo for [Paper Route NYC](https://paperroute.nyc). Reporters, civic technologists, researchers, and agency analysts rely on this repository to audit numbers back to official government filings. Every contribution must preserve mechanical provenance and our statutory privacy posture.

## Hard Guardrails

Pull requests that violate any of the following rules cannot be merged.

### 1. Zero Personal Identifying Information in Committed Subsets

All pipelines and published subsets operate under the legal posture documented in [`docs/LEGAL_AND_PRIVACY.md`](docs/LEGAL_AND_PRIVACY.md) (New York Civil Rights Law Section 74 fair-and-true report privilege and Sections 70-a and 76-a anti-SLAPP protections).

- **Never commit tenant or complainant identities.** Names, apartment numbers, phone numbers, and petitioner fields from HPD complaints, 311 requests, HP actions, or Marshal eviction dockets must be stripped before data hits disk.
- **Never commit natural-person residential addresses or individual tax-bill names in curated subsets.** Even where an upstream agency publishes an `owner` string on a property tax bill or deed, committed CSV and JSON subsets under `datasets/` must omit owner names and natural-person home addresses. The one exception is the parcel database `module3.sqlite` (Git LFS), which by maintainer decision keeps DOF's public `owner` column as published on the roll; see [`docs/LEGAL_AND_PRIVACY.md`](docs/LEGAL_AND_PRIVACY.md) Rule 3. Do not add owner strings anywhere else, and do not join them into extracts.
- **Never commit private listing scrapes.** Residential sales benchmarks and property metrics must derive exclusively from public government releases (NYC DOF Rolling Sales, ACRIS, RPAD, and DCP PLUTO). Never ingest Zillow, StreetEasy, Realtor.com, or brokerage-gated feeds.
- **Never commit unreviewed LLM outputs as facts.** Language models may assist with code generation or statutory anomaly triage, but every row published under `datasets/` must be either deterministic arithmetic over official records or human-verified statutory citations backed by primary text.

### 2. Mechanical Provenance and Socrata ID Verification

NYC agencies retire and replace Socrata 4x4 dataset identifiers without redirecting old endpoints. Frozen endpoints silently return stale years.

- Verify every NYC Open Data 4x4 identifier against live Socrata metadata (`https://data.cityofnewyork.us/api/views/<4x4>.json`) before adding or modifying an ingest script. Check `rowsUpdatedAt` to confirm the feed is actively maintained.
- Check [`docs/SOURCING_AND_PROVENANCE.md`](docs/SOURCING_AND_PROVENANCE.md) to ensure you do not reintroduce retired identifiers such as `yjxr-fw8i` (use `8y4t-faws` for DOF PVAD/RPAD) or `uwyv-629c` and `a2nx-4u46` (use `ygpa-z7cr` for HPD Complaints and Problems).
- Use deterministic keyset pagination (`$select=*,:id`, `$order=:id`, `$where=:id > '<last_id>'`) rather than large `$offset` scans on Socrata SODA v2 endpoints.
- Every dataset added to `datasets/` must be registered in `site/catalog.json` (run `make catalog`; it records columns, row counts and checksums) and its upstream source, fiscal or calendar vintage, join keys and known caveats must be documented in [`docs/SOURCING_AND_PROVENANCE.md`](docs/SOURCING_AND_PROVENANCE.md) and, for caveats, the README's "Known data caveats" section.

### 3. Canonical Key Normalization

Never write ad-hoc regexes for Borough-Block-Lot (BBL) identifiers, NYC street addresses, or New York statutory citations inside one-off scripts. Import the tested normalizers from `pkg/nyc_civic/`:

- **BBL and BBLE:** `nyc_civic.bbl` (`normalize_bbl`, `normalize_bble`, `split_bbl`, `join_bbl`, `is_condo_unit_lot`).
- **NYC Addresses:** `nyc_civic.address` (`normalize_nyc_address`).
- **NY Statutory Citations:** `nyc_civic.ny_citations` (`parse_ny_citation`, `words_to_int`).

## Local Setup and Verification

1. Install the core package and test dependencies in a virtual environment:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -e ".[dev]"
   ```

2. If your change touches subset generation or catalog metadata, rebuild the lightweight extracts:

   ```bash
   make subsets
   ```

3. Run the full verification suite before opening a pull request:

   ```bash
   make test
   ```

   `make test` runs `pytest` over `tests/` (`test_bbl.py`, `test_address_and_citations.py`, `test_tax_law_and_prep.py`, `test_catalog_and_subsets.py`, `test_public_db.py`). Those tests enforce BBL and address normalization edge cases, statutory citation parsing, CSV schema and privacy invariants across `datasets/`, that `site/catalog.json` checksums match the files, and the ban on `owner` columns in committed extracts.

## Reporting Data Errors or Agency Updates

If an upstream NYC or NYS agency modifies a record, retires a Socrata view, or issues a corrected roll, open an issue with:

1. The affected dataset path or Socrata 4x4 identifier.
2. The specific BBL, `fact_id`, or statutory citation involved.
3. A link to the updated official government record.

See [`docs/LEGAL_AND_PRIVACY.md`](docs/LEGAL_AND_PRIVACY.md) for how upstream agency corrections propagate through our pipelines.
