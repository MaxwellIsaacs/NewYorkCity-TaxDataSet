# Legal Posture, Privacy Redaction, and Provenance Governance

This document defines the statutory framework and technical constraints governing `nyc-civic-data` and the [Paper Route NYC](https://paperroute.nyc) portfolio of civic tools. These rules are load-bearing architectural requirements enforced in SQL projections, subset export scripts, and automated `pytest` checks. Any pull request that weakens them is rejected.

```mermaid
flowchart TD
    U["Upstream Official Records (NYC DOF, HPD, DOB, OATH, ACRIS, DOI, CFB, NYS Senate)"] --> G1["Ingest Redaction Gate"]
    G1 -->|"Drop tenant names, petitioners, apartment numbers, donor home addresses"| F["Provenance Store (app.fact: source_dataset, source_pk, source_row_url, source_timestamp)"]
    F --> G2["Public Subset Export Gate (etl/*/build_subsets.py)"]
    G2 -->|"Drop owner columns, natural-person names, and residential addresses"| D["Committed Public Extracts (datasets/* & site/catalog.json)"]
    D --> T["Automated Invariant Check (tests/test_catalog_and_subsets.py)"]
```

---

## 1. Statutory Publication Framework

### Fair and True Report Privilege (NY Civil Rights Law Section 74)

New York Civil Rights Law Section 74 bars civil actions against any person, firm, or corporation for the publication of a **fair and true report of any judicial proceeding, legislative proceeding, or other official proceeding**.

Every dataset, building rollup, fiscal ledger, and statutory edge in `nyc-civic-data` is a mechanical restatement of official proceedings and public government records maintained by New York City, New York State, and federal agencies:

- NYC Department of Finance (DOF) property tax assessment rolls, exemption and abatement rolls, Rolling Sales filings, and ACRIS recorded instruments.
- NYC Department of Housing Preservation and Development (HPD) multiple-dwelling registrations, Housing Maintenance Code violation inspections, complaint logs, and Housing Court litigation records.
- NYC Department of Buildings (DOB) violations and NYC Office of Administrative Trials and Hearings (OATH) adjudicated dockets.
- New York State Consolidated Laws published via the NYS Senate Open Legislation API and enacted state budgets.

New York courts construe "fair and true" as **substantial accuracy**: a summary or statistical aggregation must not produce a different effect on the reader than the underlying official record itself. Our substantial-accuracy guarantee rests on deterministic arithmetic and our mechanical provenance chain.

### Anti-SLAPP Protections (NY Civil Rights Law Sections 70-a and 76-a)

New York's amended anti-SLAPP statute (Sections 70-a and 76-a, expanded in November 2020) protects any communication in a public forum **in connection with an issue of public interest**, instructing courts to construe "public interest" broadly. Municipal property taxation, public tax subsidies, housing code enforcement, Housing Court harassment adjudications, and the operation of registered multiple dwellings in New York City sit squarely at the core of public interest reporting.

Under Section 76-a, any plaintiff challenging a publication governed by the statute must establish by clear and convincing evidence that the communication was made with knowledge of falsity or reckless disregard for truth. Under Section 70-a, defendants prevail on expedited motions to dismiss and recover mandatory costs and attorney's fees against meritless suits.

---

## 2. Mandatory Per-Fact Provenance Contract

In the WhosMyLandlord accountability pipeline (`etl/housing/`), no datum can be served or aggregated unless it exists as an immutable-keyed row in `app.fact` carrying four non-null provenance attributes:

1. **`source_dataset`:** Canonical slug mapping to the official agency feed in [`docs/SOURCING_AND_PROVENANCE.md`](SOURCING_AND_PROVENANCE.md).
2. **`source_pk`:** Stable upstream agency primary key (for example, HPD `violationid`, HPD `litigationid`, OATH `ticket_number`, or ACRIS `document_id`).
3. **`source_row_url`:** Direct deep link to the exact upstream Socrata API record or official government filing.
4. **`source_timestamp`:** Official agency event date recorded on the source filing (for example, `currentstatusdate` or `recorded_datetime`).

No editorializing transformation occurs between the raw agency table (`public.<raw>`) and `app.fact`. Building and portfolio counts are pure `COUNT` and `SUM` expressions over traceable fact rows. Furthermore, our public pipelines are **strictly read-only restatements**: we never accept user-submitted reviews, anonymous tips, private listing scrapes (such as Zillow or StreetEasy), or unreviewed LLM `finding` text into our fact stores or committed datasets.

---

## 3. Hard Privacy Constraints and PII Redaction Rules

Official government records frequently contain sensitive personal data or unverified party strings that responsible civic publishers should not redistribute in bulk git repositories. We enforce four rules. Rule 3 records where the parcel database deliberately differs from the committed subsets.

### Rule 1: Zero Tenant or Complainant Identities

Tenant names, 311 caller details, HP-action tenant petitioners, apartment numbers on individual complaint rows, and respondent names on Marshal eviction warrants are **never** ingested, indexed, or exported. Where NYC DOI redacts tenant names at the source (`6z8x-wfk4`), we never attempt re-identification or cross-record linkage against residential directories.

### Rule 2: Zero Natural-Person Residential Addresses

We never publish, infer, or geocode the home address of a named natural person:

- In HPD Registration Contacts (`feu5-w2e2`), only business addresses filed by registered owners, corporate officers, and managing agents in their official business capacity are processed in the live portfolio graph, and even those contact strings are excluded from the committed CSV extracts in `datasets/`.
- In NYC Campaign Finance Board filings (`cfb_donations`), donor home addresses are withheld upstream and are never derived, inferred, or joined to residential lots.
- In VITA tax-preparation tooling (`letspaytaxes.nyc`, `etl/tax_prep/`), IRS Form 13614-C intake runs entirely client-side or ephemerally without storing taxpayer names, Social Security Numbers, ITINs, immigration status answers, or household addresses on any server or database.

### Rule 3: Owner Names (parcel database and committed subsets)

NYC DOF's assessment roll (`8y4t-faws`) publishes a single unparsed `owner` text column containing both corporate entities (`123 MAIN STREET REALTY LLC`) and natural-person homeowners (`DOE, JANE`).

- **`module3.sqlite` publishes the `owner` column as DOF publishes it.** This is a maintainer decision. The column is public record, identical in content to DOF's own NYC Open Data release of the roll. About 798,000 of its 1,085,019 owner strings do not match the corporate-entity rule in `etl/crossover/build_subsets.py`, so it holds on the order of 800,000 natural-person homeowner names next to their property addresses. Users who do not need it can run `make public-db` (`etl/crossover/build_public_db.py`), which writes an owner-free copy with an integer `is_corporate_owner` flag in its place.
- **Committed CSV and JSON subsets under `datasets/` never carry owner strings.** They drop the `owner` column altogether and expose only `is_corporate_owner` where a building-level flag is needed. `tests/test_catalog_and_subsets.py` fails the build if any committed CSV exposes an `owner` column or if a building table publishes a likely owner-occupied home.
- **No harassment.** Owner names are published for tax-burden and accountability research. Do not use them to contact, target or harass individual homeowners. Requests to correct or suppress a record go through the takedown workflow in Section 5.

### Rule 4: Zero Private Listing Data or Unreviewed LLM Claims

- Residential price benchmarks in `datasets/sales_benchmarks/` derive strictly from NYC DOF Rolling Sales deeds and DCP PLUTO building attributes.
- No statutory anomaly dataset is committed yet (`etl/tax_law/` ships the parser and graph code only). Any future one must include only human-audited statutory gaps and settled New York Court of Appeals / Department of Taxation and Finance controls cited directly to primary statutory sections.

---

## 4. Portfolio Association and Entity-Resolution Disclaimers

Reporters and researchers using our housing and crossover datasets must observe four methodological caveats inherent to NYC public filings:

1. **Portfolio groupings reflect shared public registrations, not judicial veil-piercing.** Landlord portfolios in `whosmylandlord.nyc` are connected components built from HPD Multiple Dwelling Registrations (`tesw-yqqr`) and HPD Registration Contacts (`feu5-w2e2`) sharing corporate entities, registered officers, or registered business addresses. A shared managing agent or registered Head Officer links buildings operationally in HPD filings, which is distinct from proving common beneficial equity ownership.
2. **HPD registrations are self-reported and frequently lapse.** Absence of an active HPD registration does not prove a building has ceased operating as a rental or changed beneficial owners. Conversely, a listed Head Officer may be a property manager, site superintendent, or compliance attorney rather than the equity principal.
3. **OATH and HPD Litigation respondents are "as-charged" party names.** Upstream OATH tickets (`rjte-hkhv`) and HPD Housing Court dockets (`59kj-x8nc`) list the named respondent on the summons or petition, who may be a managing agent or predecessor entity rather than the current deed holder.
4. **Campaign finance matches require human verification.** Where the live WhosMyLandlord database links HPD contact names to NYC CFB contributions, matches are exact normalized-name matches only. Homonyms conflate distinct individuals sharing a common name, and spelling variations miss filings. Presence or absence of a name match is a research lead, never standalone proof of political donation by a specific landlord.

---

## 5. Upstream Agency Correction and Takedown Workflow

Because our pipelines key every record on `(source_dataset, source_pk)` and re-ingest on scheduled delta watermarks:

- **Automatic propagation:** When NYC HPD dismisses or closes a violation, when OATH vacates a penalty after a hearing, or when DOF revises an exemption on a subsequent assessment roll, the next delta or roll ingest overwrites the stale status in `public.<raw>`, updates `app.fact`, and refreshes downstream aggregates.
- **Manual refresh requests:** If an upstream NYC or NYS agency has corrected an official record on NYC Open Data or ACRIS and a committed extract in `nyc-civic-data` reflects an earlier snapshot, open a GitHub issue citing the dataset path, the 10-digit BBL or `source_pk`, and the live `data.cityofnewyork.us` URL showing the updated official status. Upon verifying the upstream official record, maintainers re-run `make subsets` and publish the updated extract.
