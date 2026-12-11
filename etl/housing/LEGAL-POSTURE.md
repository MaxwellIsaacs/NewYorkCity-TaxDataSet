# Legal posture

This document records the legal theory under which ratemylandlord.nyc
publishes data, and the **hard constraints** that theory imposes on every
component of this system. These constraints are not stylistic preferences;
they are load-bearing. Any change that weakens them requires revisiting this
document first.

## Theory of publication

### Fair and true report — NY Civil Rights Law § 74

New York Civil Rights Law § 74 bars civil actions for the publication of a
**fair and true report of any judicial proceeding, legislative proceeding, or
other official proceeding**. Everything this system serves is a restatement
of official government records: HPD registrations, violations, complaints,
and litigations; DOB records; DOF and ACRIS filings; court dockets; and
similar public datasets published by the City and State of New York.

"Fair and true" has been construed by New York courts as **substantial
accuracy** — the report need not be verbatim, but it must not produce a
different effect on the reader than the underlying record would. Our
substantial-accuracy posture rests on the **`fact_id` provenance chain**:

- Every datum the API surfaces is a row in `app.fact`, carrying its source
  dataset, source primary key, a URL to the official source record, and the
  source record's own timestamp.
- Every API response row carries its `fact_id`, so every displayed datum
  links back — mechanically, not editorially — to the official record it
  restates.
- The system performs no editorializing transformation between the source
  record and the displayed datum. Aggregations (counts, portfolio groupings)
  are arithmetic over fact rows, each of which remains independently
  traceable.

If a source agency corrects or withdraws a record, re-ingestion propagates
that correction; the fact chain always reflects the current official record.

### Anti-SLAPP — NY Civil Rights Law §§ 70-a, 76-a

New York's amended anti-SLAPP law (2020) protects communication **in
connection with an issue of public interest**, construed broadly. Housing
conditions, code enforcement, and the conduct of landlords operating
registered multiple dwellings in New York City are squarely matters of
public interest. Under § 76-a, a plaintiff suing over such publication must
demonstrate **actual malice** (knowing falsity or reckless disregard for
truth); under § 70-a, a defendant may recover costs and attorney's fees for
a SLAPP suit lacking a substantial basis. Publishing official records with a
mechanical provenance chain and no editorial distortion is the posture this
regime is designed to protect.

## Hard constraints

These are enforced at the API layer and assumed by every downstream
component. **No exceptions.**

1. **The API never returns tenant names.** Complainants, petitioners in HP
   actions, and any other tenant-identifying fields are excluded at the
   view/serialization layer. Tenant identity is never part of any response
   payload, search index, or dump.

2. **The API never returns home addresses of named humans.** The only
   addresses associated with a named natural person are **business addresses
   as they appear in HPD registration/contact filings and ACRIS documents**
   — addresses the person themself filed with the government in a business
   capacity. No residential address of a natural person is ever inferred,
   joined in, or displayed.

3. **Every displayed datum links to the official source record.** No fact
   without a `fact_id`; no `fact_id` without `source_dataset`, `source_pk`,
   `source_row_url`, and `source_timestamp`. A response row that cannot be
   traced to an official record must not be served.

4. **Read-only restatement.** The public API performs no writes and accepts
   no user-generated content into the fact store. Nothing user-submitted is
   ever commingled with official-record facts.

## What this is not

This system does not assert that any landlord is a bad actor; it restates
what official proceedings and filings say, with links to those records.
Counts and groupings are presented as what they are — arithmetic over cited
public records.
