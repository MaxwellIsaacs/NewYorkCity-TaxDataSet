"""Materialized summary views: bbl/portfolio/person/entity.

Revision ID: 5b01
Revises: 0001
Create Date: 2026-06-24

Task 5.b. Precomputes every aggregate the API (6.a) needs so each endpoint is
a pure key lookup. Four **materialized** views in schema ``app``:

* ``app.bbl_summary``       — one row per BBL appearing in any dataset.
* ``app.portfolio_summary`` — one row per ``portfolio_id``.
* ``app.person_summary``    — one row per ``app.person.person_id``.
* ``app.entity_summary``    — one row per ``app.entity.entity_id``.

Each view carries a UNIQUE index on its key (required for
``REFRESH MATERIALIZED VIEW CONCURRENTLY``) plus the trigram / lookup indexes
6.a's ``/api/search`` endpoints need.

Guard / degradation + APPLY ORDER (read this)
---------------------------------------------
The view bodies read objects built by the OTHER parallel branches — the ACRIS
``app.latest_deed`` / ``app.latest_mortgage`` functions (3.c), ``app.oath_by_bbl``
(3.b), ``app.hpd_active_registration`` (3.a), ``app.bbl_tax`` (3.d),
``app.portfolio_aggregate`` + ``hpd_contacts.portfolio_id`` (4.a),
``public.cfb_contributions`` (3.f) and the raw nycdb tables those functions
late-bind. Alembic applies sibling branches (all rooted at ``0001``) in
DESCENDING revision-id order, so ``5b01`` — the highest id — applies **first**,
before any of those objects exist. Therefore:

* Every external dependency is probed for EXISTENCE (table / function / column)
  in :func:`_presence`. Absent ones degrade to an empty, correctly-shaped stub
  (a ``WHERE false`` CTE, or — for ``portfolio_summary``, whose whole body is
  ``FROM app.portfolio_aggregate`` — an all-stub view). So ``alembic upgrade
  heads`` ALWAYS succeeds and creates all four matviews (as stubs on a fresh
  DB), each with its UNIQUE key index.
* Because 5b01 runs first, ``alembic downgrade 0001 && alembic upgrade heads``
  would just rebuild the stubs again. To give the views their REAL bodies once
  the upstream objects + ingested data are present, run
  ``python -m etl.refresh_views --rebuild`` (it re-runs :func:`create_all`
  against current object presence, then populates). Routine nightly refreshes
  use ``just refresh-views`` (CONCURRENTLY, definitions unchanged).
* Sources present contribute real data; absent optional sources contribute a
  zero/NULL-shaped CTE so each view's column list is invariant regardless of
  what is ingested — exactly like 4.a's ``app.portfolio_aggregate`` rebuild.

fact_id map shape (``bbl_summary.fact_ids``)
-------------------------------------------
``jsonb`` object mapping ``dataset_slug`` (text) -> a single **representative**
``fact_id`` (the most recent ``app.fact`` row for that BBL+dataset, by
``source_timestamp`` then ``fact_id``). One resolvable anchor per dataset that
contributed to the row, bounded in size. 6.a builds ``provenance`` blocks from
it: each surfaced figure cites the representative fact, whose ``source_row_url``
links to the upstream record. Empty ``{}`` only if the BBL has no facts (it
came in via ``app.bbl_tax`` only).
"""

from __future__ import annotations

from alembic import op

from db.util import table_exists

# revision identifiers, used by Alembic.
revision = "5b01"
down_revision = "0001"
branch_labels = None
depends_on = None


VIEW_NAMES = (
    "bbl_summary",
    "portfolio_summary",
    "person_summary",
    "entity_summary",
)


# --------------------------------------------------------------------------- #
# bbl_summary
# --------------------------------------------------------------------------- #
def _bbl_summary_sql(
    *,
    have_bbl_tax: bool,
    have_active_reg: bool,
    have_oath: bool,
    have_hpd_contacts: bool,
    have_acris: bool,
) -> str:
    # Optional CTEs degrade to an empty (WHERE false) shape so the column list
    # is invariant whether or not the source is ingested.
    if have_bbl_tax:
        tax_cte = """
        tax AS (
            SELECT bbl, tax_class, assessed_value, market_value,
                   has_j51, has_421a, has_421g, has_icap,
                   j51_per_year, "421a_per_year", "421g_per_year", icap_per_year,
                   unitsres, yearbuilt, bldgclass, lotarea
            FROM app.bbl_tax
        )
        """
    else:
        tax_cte = """
        tax AS (
            SELECT NULL::char(10) AS bbl, NULL::text AS tax_class,
                   NULL::bigint AS assessed_value, NULL::bigint AS market_value,
                   NULL::boolean AS has_j51, NULL::boolean AS has_421a,
                   NULL::boolean AS has_421g, NULL::boolean AS has_icap,
                   NULL::numeric AS j51_per_year, NULL::numeric AS "421a_per_year",
                   NULL::numeric AS "421g_per_year", NULL::numeric AS icap_per_year,
                   NULL::integer AS unitsres, NULL::smallint AS yearbuilt,
                   NULL::text AS bldgclass, NULL::bigint AS lotarea
            WHERE false
        )
        """

    if have_oath:
        oath_cte = """
        oath AS (
            SELECT u.bbl,
                   coalesce(sum(o.record_count), 0)::bigint   AS oath_record_count,
                   coalesce(sum(o.total_penalties), 0)::numeric AS oath_penalties,
                   coalesce(jsonb_object_agg(o.issuing_agency,
                            jsonb_build_object('record_count', o.record_count,
                                               'penalties', o.total_penalties))
                            FILTER (WHERE o.issuing_agency IS NOT NULL), '{}'::jsonb)
                       AS oath_by_agency
            FROM bbl_universe u
            CROSS JOIN LATERAL app.oath_by_bbl(u.bbl) o
            GROUP BY u.bbl
        )
        """
    else:
        oath_cte = """
        oath AS (
            SELECT NULL::char(10) AS bbl, 0::bigint AS oath_record_count,
                   0::numeric AS oath_penalties, '{}'::jsonb AS oath_by_agency
            WHERE false
        )
        """

    if have_active_reg:
        reg_cte = """
        reg AS (
            SELECT u.bbl,
                   r.registrationid    AS active_registration_id,
                   r.housenumber       AS reg_housenumber,
                   r.streetname        AS reg_streetname,
                   r.zip               AS reg_zip,
                   r.boro              AS reg_boro,
                   r.lastregistrationdate AS reg_last_registration_date,
                   r.registrationenddate  AS reg_registration_end_date
            FROM bbl_universe u
            CROSS JOIN LATERAL app.hpd_active_registration(u.bbl) r
        )
        """
    else:
        reg_cte = """
        reg AS (
            SELECT NULL::char(10) AS bbl, NULL::integer AS active_registration_id,
                   NULL::text AS reg_housenumber, NULL::text AS reg_streetname,
                   NULL::text AS reg_zip, NULL::text AS reg_boro,
                   NULL::date AS reg_last_registration_date,
                   NULL::date AS reg_registration_end_date
            WHERE false
        )
        """

    # Active-registration contact summary: head-officer / owner names attached
    # to the active registration. BUSINESS fields only (legal posture). Joined
    # by registrationid so it follows the active registration. Empty when
    # hpd_contacts is absent.
    if have_active_reg and have_hpd_contacts:
        contact_cte = """
        contact AS (
            SELECT reg.bbl,
                   count(c.*)::bigint AS active_contact_count,
                   coalesce(jsonb_agg(DISTINCT jsonb_build_object(
                       'type', c.type,
                       'name', coalesce(
                           nullif(btrim(c.corporationname), ''),
                           nullif(btrim(concat_ws(' ', c.firstname, c.lastname)), '')),
                       'business_address', nullif(btrim(concat_ws(' ',
                           c.businesshousenumber, c.businessstreetname,
                           c.businessapartment, c.businesscity,
                           c.businessstate, c.businesszip)), '')
                   )) FILTER (WHERE c.registrationcontactid IS NOT NULL),
                   '[]'::jsonb) AS active_contacts
            FROM reg
            JOIN public.hpd_contacts c
              ON c.registrationid = reg.active_registration_id
            WHERE reg.active_registration_id IS NOT NULL
            GROUP BY reg.bbl
        )
        """
    else:
        contact_cte = """
        contact AS (
            SELECT NULL::char(10) AS bbl, 0::bigint AS active_contact_count,
                   '[]'::jsonb AS active_contacts
            WHERE false
        )
        """

    # Latest deed / mortgage via the ACRIS plpgsql lookups. Those functions
    # late-bind public.real_property_* at call time, so when ACRIS is not
    # ingested the CROSS JOIN LATERAL would raise undefined_table on REFRESH;
    # degrade to an empty shape (the column list stays invariant).
    if have_acris:
        deed_cte = """
        deed AS (
            SELECT u.bbl, d.excluded_richmond_county,
                   d.document_id AS deed_document_id,
                   d.doc_type AS deed_doc_type,
                   d.recorded_filed AS deed_recorded_filed,
                   d.doc_amount AS deed_amount,
                   nullif(string_agg(DISTINCT d.party_name, ' | '), '') AS deed_parties
            FROM bbl_universe u
            CROSS JOIN LATERAL app.latest_deed(u.bbl) d
            GROUP BY u.bbl, d.excluded_richmond_county, d.document_id,
                     d.doc_type, d.recorded_filed, d.doc_amount
        )
        """
        mort_cte = """
        mort AS (
            SELECT u.bbl, m.document_id AS mortgage_document_id,
                   m.doc_type AS mortgage_doc_type,
                   m.recorded_filed AS mortgage_recorded_filed,
                   m.doc_amount AS mortgage_amount,
                   nullif(string_agg(DISTINCT m.party_name, ' | '), '') AS mortgage_parties
            FROM bbl_universe u
            CROSS JOIN LATERAL app.latest_mortgage(u.bbl) m
            GROUP BY u.bbl, m.document_id, m.doc_type, m.recorded_filed, m.doc_amount
        )
        """
    else:
        deed_cte = """
        deed AS (
            SELECT NULL::char(10) AS bbl, NULL::boolean AS excluded_richmond_county,
                   NULL::text AS deed_document_id, NULL::text AS deed_doc_type,
                   NULL::date AS deed_recorded_filed, NULL::bigint AS deed_amount,
                   NULL::text AS deed_parties
            WHERE false
        )
        """
        mort_cte = """
        mort AS (
            SELECT NULL::char(10) AS bbl, NULL::text AS mortgage_document_id,
                   NULL::text AS mortgage_doc_type, NULL::date AS mortgage_recorded_filed,
                   NULL::bigint AS mortgage_amount, NULL::text AS mortgage_parties
            WHERE false
        )
        """

    # portfolio_id for the BBL via the active registration's owner contacts.
    # References both ``reg`` and public.hpd_contacts, so it degrades to an
    # empty shape unless BOTH are available.
    if have_active_reg and have_hpd_contacts:
        portfolio_cte = """
        portfolio AS (
            SELECT DISTINCT ON (reg.bbl) reg.bbl, c.portfolio_id
            FROM reg
            JOIN public.hpd_contacts c
              ON c.registrationid = reg.active_registration_id
            WHERE c.portfolio_id IS NOT NULL
            ORDER BY reg.bbl, c.portfolio_id
        )
        """
    else:
        portfolio_cte = """
        portfolio AS (
            SELECT NULL::char(10) AS bbl, NULL::bigint AS portfolio_id
            WHERE false
        )
        """

    # CTE ORDER MATTERS: a non-recursive WITH item may only reference items
    # declared earlier. ``tax`` precedes ``bbl_universe`` (which unions it);
    # ``reg`` precedes ``contact``/``portfolio`` (which reference it).
    return f"""
    CREATE MATERIALIZED VIEW app.bbl_summary AS
    WITH
    {tax_cte},
    bbl_universe AS (
        SELECT bbl FROM app.fact WHERE bbl IS NOT NULL
        UNION
        SELECT bbl FROM tax
    ),
    -- Per-dataset representative fact_id (newest by source_timestamp) and the
    -- full fact_id list per BBL+dataset, plus dataset-specific aggregates.
    facts AS (
        SELECT bbl, source_dataset, fact_id, source_timestamp, payload
        FROM app.fact
        WHERE bbl IS NOT NULL
    ),
    fact_ids AS (
        SELECT bbl,
               jsonb_object_agg(source_dataset, rep_fact_id) AS fact_ids
        FROM (
            SELECT DISTINCT ON (bbl, source_dataset)
                   bbl, source_dataset, fact_id AS rep_fact_id
            FROM facts
            ORDER BY bbl, source_dataset,
                     source_timestamp DESC NULLS LAST, fact_id DESC
        ) reps
        GROUP BY bbl
    ),
    -- Open HPD violations by class A/B/C/I (open = violationstatus 'Open').
    hpd_viol AS (
        SELECT bbl,
            count(*) FILTER (WHERE upper(payload->>'class') = 'A')::bigint AS hpd_viol_a,
            count(*) FILTER (WHERE upper(payload->>'class') = 'B')::bigint AS hpd_viol_b,
            count(*) FILTER (WHERE upper(payload->>'class') = 'C')::bigint AS hpd_viol_c,
            count(*) FILTER (WHERE upper(payload->>'class') = 'I')::bigint AS hpd_viol_i
        FROM facts
        WHERE source_dataset = 'hpd_violations'
          AND upper(coalesce(payload->>'violationstatus', '')) = 'OPEN'
        GROUP BY bbl
    ),
    hpd_compl AS (
        SELECT bbl, count(*)::bigint AS hpd_open_complaints
        FROM facts
        WHERE source_dataset = 'hpd_complaints'
          AND upper(coalesce(payload->>'complaintstatus', '')) = 'OPEN'
        GROUP BY bbl
    ),
    h311 AS (
        SELECT bbl, count(*)::bigint AS housing_311_count
        FROM facts
        WHERE source_dataset = '311_housing'
        GROUP BY bbl
    ),
    dob_viol AS (
        SELECT bbl, count(*)::bigint AS dob_violation_count
        FROM facts WHERE source_dataset = 'dob_violations' GROUP BY bbl
    ),
    dob_compl AS (
        SELECT bbl, count(*)::bigint AS dob_complaint_count
        FROM facts WHERE source_dataset = 'dob_complaints' GROUP BY bbl
    ),
    evict AS (
        SELECT bbl, count(*)::bigint AS eviction_count
        FROM facts WHERE source_dataset = 'marshals_evictions' GROUP BY bbl
    ),
    {deed_cte},
    {mort_cte},
    {oath_cte},
    {reg_cte},
    {contact_cte},
    {portfolio_cte}
    SELECT
        u.bbl,
        -- address / borough display (prefer active registration, else deed)
        reg.reg_housenumber                        AS housenumber,
        reg.reg_streetname                         AS streetname,
        reg.reg_zip                                AS zip,
        coalesce(reg.reg_boro,
                 CASE left(u.bbl, 1)
                     WHEN '1' THEN 'MANHATTAN' WHEN '2' THEN 'BRONX'
                     WHEN '3' THEN 'BROOKLYN'  WHEN '4' THEN 'QUEENS'
                     WHEN '5' THEN 'STATEN ISLAND' END) AS borough,
        reg.active_registration_id,
        reg.reg_last_registration_date             AS last_registration_date,
        reg.reg_registration_end_date              AS registration_end_date,
        coalesce(contact.active_contact_count, 0)  AS active_contact_count,
        coalesce(contact.active_contacts, '[]'::jsonb) AS active_contacts,
        -- HPD violations / complaints
        coalesce(hpd_viol.hpd_viol_a, 0)           AS open_hpd_violations_a,
        coalesce(hpd_viol.hpd_viol_b, 0)           AS open_hpd_violations_b,
        coalesce(hpd_viol.hpd_viol_c, 0)           AS open_hpd_violations_c,
        coalesce(hpd_viol.hpd_viol_i, 0)           AS open_hpd_violations_i,
        coalesce(hpd_compl.hpd_open_complaints, 0) AS open_hpd_complaints,
        -- 311 housing
        coalesce(h311.housing_311_count, 0)        AS housing_311_count,
        -- DOB
        coalesce(dob_viol.dob_violation_count, 0)  AS dob_violation_count,
        coalesce(dob_compl.dob_complaint_count, 0) AS dob_complaint_count,
        -- OATH
        coalesce(oath.oath_record_count, 0)        AS oath_record_count,
        coalesce(oath.oath_penalties, 0)           AS oath_penalties,
        coalesce(oath.oath_by_agency, '{{}}'::jsonb) AS oath_by_agency,
        -- evictions
        coalesce(evict.eviction_count, 0)          AS eviction_count,
        -- deed / mortgage
        coalesce(deed.excluded_richmond_county, false) AS excluded_richmond_county,
        deed.deed_document_id,
        deed.deed_doc_type,
        deed.deed_recorded_filed,
        deed.deed_amount,
        deed.deed_parties,
        mort.mortgage_document_id,
        mort.mortgage_doc_type,
        mort.mortgage_recorded_filed,
        mort.mortgage_amount,
        mort.mortgage_parties,
        -- tax + exemptions
        tax.tax_class,
        tax.assessed_value,
        tax.market_value,
        coalesce(tax.has_j51, false)  AS has_j51,
        coalesce(tax.has_421a, false) AS has_421a,
        coalesce(tax.has_421g, false) AS has_421g,
        coalesce(tax.has_icap, false) AS has_icap,
        tax.j51_per_year,
        tax."421a_per_year",
        tax."421g_per_year",
        tax.icap_per_year,
        -- PLUTO
        tax.unitsres,
        tax.yearbuilt,
        tax.bldgclass,
        tax.lotarea,
        -- portfolio + provenance
        portfolio.portfolio_id,
        coalesce(fact_ids.fact_ids, '{{}}'::jsonb)  AS fact_ids
    FROM bbl_universe u
    LEFT JOIN fact_ids ON fact_ids.bbl = u.bbl
    LEFT JOIN hpd_viol ON hpd_viol.bbl = u.bbl
    LEFT JOIN hpd_compl ON hpd_compl.bbl = u.bbl
    LEFT JOIN h311 ON h311.bbl = u.bbl
    LEFT JOIN dob_viol ON dob_viol.bbl = u.bbl
    LEFT JOIN dob_compl ON dob_compl.bbl = u.bbl
    LEFT JOIN evict ON evict.bbl = u.bbl
    LEFT JOIN deed ON deed.bbl = u.bbl
    LEFT JOIN mort ON mort.bbl = u.bbl
    LEFT JOIN tax ON tax.bbl = u.bbl
    LEFT JOIN oath ON oath.bbl = u.bbl
    LEFT JOIN reg ON reg.bbl = u.bbl
    LEFT JOIN contact ON contact.bbl = u.bbl
    LEFT JOIN portfolio ON portfolio.bbl = u.bbl
    WITH NO DATA;
    """


BBL_SUMMARY_INDEXES = """
    CREATE UNIQUE INDEX bbl_summary_bbl_uidx ON app.bbl_summary (bbl);
    CREATE INDEX bbl_summary_portfolio_id_idx ON app.bbl_summary (portfolio_id);
    CREATE INDEX bbl_summary_streetname_trgm_idx ON app.bbl_summary
        USING gin (streetname public.gin_trgm_ops);
"""


# --------------------------------------------------------------------------- #
# portfolio_summary
# --------------------------------------------------------------------------- #
def _portfolio_summary_sql(
    *, have_hpd_contacts: bool, have_hpd_reg: bool, have_portfolio_agg: bool
) -> str:
    # When app.portfolio_aggregate (task 4.a) does not yet exist — e.g. on the
    # first ``alembic upgrade heads``, where 5b01 applies BEFORE 4a02 — the view
    # is created as an empty, correctly-shaped stub so CREATE never fails. The
    # ``etl.refresh_views --rebuild`` step re-creates it for real once 4.a's
    # aggregate is present.
    if not have_portfolio_agg:
        return """
    CREATE MATERIALIZED VIEW app.portfolio_summary AS
    SELECT
        NULL::bigint AS portfolio_id, NULL::bigint AS bbl_count,
        NULL::bigint AS unit_count, NULL::bigint AS open_violations_a,
        NULL::bigint AS open_violations_b, NULL::bigint AS open_violations_c,
        NULL::bigint AS open_complaints, NULL::numeric AS oath_penalties,
        NULL::bigint AS evictions_executed, NULL::numeric AS exemption_per_year,
        NULL::bigint AS contact_count, NULL::timestamptz AS rebuilt_at,
        ARRAY[]::char(10)[] AS member_bbls, '[]'::jsonb AS member_contacts,
        '[]'::jsonb AS member_persons, '[]'::jsonb AS member_entities
    WHERE false
    WITH NO DATA;
    """
    # Member BBLs need both hpd_contacts (portfolio_id) and hpd_registrations
    # (the registration BBL); member contact/person/entity lists need only
    # hpd_contacts. All three degrade to empty shapes when their sources are
    # absent so the view's column list is invariant and CREATE never fails on
    # a missing raw table.
    if have_hpd_contacts and have_hpd_reg:
        member_bbls_expr = """
                coalesce((
                    SELECT array_agg(DISTINCT reg.bbl)
                    FROM public.hpd_contacts c
                    JOIN public.hpd_registrations reg
                      ON reg.registrationid = c.registrationid
                    WHERE c.portfolio_id = pa.portfolio_id
                      AND reg.bbl IS NOT NULL
                ), ARRAY[]::char(10)[])"""
    else:
        member_bbls_expr = "ARRAY[]::char(10)[]"

    if have_hpd_contacts:
        members_cte = f"""
        members AS (
            SELECT
                pa.portfolio_id,
                {member_bbls_expr} AS member_bbls,
                coalesce((
                    SELECT jsonb_agg(DISTINCT jsonb_build_object(
                        'name', coalesce(
                            nullif(btrim(c.corporationname), ''),
                            nullif(btrim(concat_ws(' ', c.firstname, c.lastname)), '')),
                        'type', c.type))
                    FROM public.hpd_contacts c
                    WHERE c.portfolio_id = pa.portfolio_id
                ), '[]'::jsonb) AS member_contacts
            FROM app.portfolio_aggregate pa
        )
        """
        persons_cte = """
        persons AS (
            SELECT m.portfolio_id,
                   coalesce(jsonb_agg(DISTINCT jsonb_build_object(
                       'person_id', p.person_id, 'display_name', p.display_name))
                       FILTER (WHERE p.person_id IS NOT NULL), '[]'::jsonb)
                       AS member_persons
            FROM members m
            LEFT JOIN public.hpd_contacts c2 ON c2.portfolio_id = m.portfolio_id
            LEFT JOIN app.person p
              ON p.normalized_name = app.normalize_name(coalesce(
                     nullif(btrim(c2.corporationname), ''),
                     nullif(btrim(concat_ws(' ', c2.firstname, c2.lastname)), '')))
            GROUP BY m.portfolio_id
        )
        """
        entities_cte = """
        entities AS (
            SELECT m.portfolio_id,
                   coalesce(jsonb_agg(DISTINCT jsonb_build_object(
                       'entity_id', e.entity_id, 'normalized_name', e.normalized_name))
                       FILTER (WHERE e.entity_id IS NOT NULL), '[]'::jsonb)
                       AS member_entities
            FROM members m
            LEFT JOIN public.hpd_contacts c3 ON c3.portfolio_id = m.portfolio_id
            LEFT JOIN app.entity e
              ON e.normalized_name = app.normalize_entity_name(coalesce(
                     nullif(btrim(c3.corporationname), ''),
                     nullif(btrim(concat_ws(' ', c3.firstname, c3.lastname)), '')))
            GROUP BY m.portfolio_id
        )
        """
    else:
        members_cte = """
        members AS (
            SELECT pa.portfolio_id,
                   ARRAY[]::char(10)[] AS member_bbls,
                   '[]'::jsonb AS member_contacts
            FROM app.portfolio_aggregate pa
        )
        """
        persons_cte = """
        persons AS (
            SELECT m.portfolio_id, '[]'::jsonb AS member_persons FROM members m
        )
        """
        entities_cte = """
        entities AS (
            SELECT m.portfolio_id, '[]'::jsonb AS member_entities FROM members m
        )
        """
    return f"""
    CREATE MATERIALIZED VIEW app.portfolio_summary AS
    WITH {members_cte},
    {persons_cte},
    {entities_cte}
    SELECT
        pa.portfolio_id,
        pa.bbl_count, pa.unit_count,
        pa.open_violations_a, pa.open_violations_b, pa.open_violations_c,
        pa.open_complaints, pa.oath_penalties, pa.evictions_executed,
        pa.exemption_per_year, pa.contact_count, pa.rebuilt_at,
        coalesce(m.member_bbls, ARRAY[]::char(10)[]) AS member_bbls,
        coalesce(m.member_contacts, '[]'::jsonb)     AS member_contacts,
        coalesce(pe.member_persons, '[]'::jsonb)     AS member_persons,
        coalesce(en.member_entities, '[]'::jsonb)    AS member_entities
    FROM app.portfolio_aggregate pa
    LEFT JOIN members m  ON m.portfolio_id = pa.portfolio_id
    LEFT JOIN persons pe ON pe.portfolio_id = pa.portfolio_id
    LEFT JOIN entities en ON en.portfolio_id = pa.portfolio_id
    WITH NO DATA;
    """


PORTFOLIO_SUMMARY_INDEXES = """
    CREATE UNIQUE INDEX portfolio_summary_portfolio_id_uidx
        ON app.portfolio_summary (portfolio_id);
"""


# --------------------------------------------------------------------------- #
# person_summary
# --------------------------------------------------------------------------- #
def _person_summary_sql(*, have_hpd_contacts: bool, have_cfb: bool, have_oath: bool) -> str:
    # Portfolios via hpd_contacts match on normalized name (EXACT).
    if have_hpd_contacts:
        portfolios_cte = """
        portfolios AS (
            SELECT p.person_id,
                   coalesce(array_agg(DISTINCT c.portfolio_id)
                            FILTER (WHERE c.portfolio_id IS NOT NULL),
                            ARRAY[]::bigint[]) AS portfolio_ids
            FROM app.person p
            LEFT JOIN public.hpd_contacts c
              ON app.normalize_name(coalesce(
                     nullif(btrim(c.corporationname), ''),
                     nullif(btrim(concat_ws(' ', c.firstname, c.lastname)), '')))
                 = p.normalized_name
            GROUP BY p.person_id
        )
        """
    else:
        portfolios_cte = """
        portfolios AS (
            SELECT p.person_id, ARRAY[]::bigint[] AS portfolio_ids
            FROM app.person p
        )
        """

    # CFB donations via EXACT normalized-name equality (inlined set-based;
    # mirrors app.cfb_donations_by_normalized_name's matching predicate).
    if have_cfb:
        donations_cte = """
        donations AS (
            SELECT p.person_id,
                   count(d.*)::bigint AS donation_count,
                   coalesce(sum(d.amnt), 0)::numeric AS donation_total
            FROM app.person p
            LEFT JOIN public.cfb_contributions d
              ON d.normalized_donor_name = p.normalized_name
            GROUP BY p.person_id
        )
        """
    else:
        donations_cte = """
        donations AS (
            SELECT p.person_id, 0::bigint AS donation_count,
                   0::numeric AS donation_total
            FROM app.person p
        )
        """

    # OATH respondent matches by EXACT normalized name. oath_hearings respondent
    # full name lives in respondentlastname (see 3.b handoff).
    if have_oath:
        oath_cte = """
        oath AS (
            SELECT p.person_id, count(o.*)::bigint AS oath_respondent_count
            FROM app.person p
            LEFT JOIN public.oath_hearings o
              ON app.normalize_name(o.respondentlastname) = p.normalized_name
            GROUP BY p.person_id
        )
        """
    else:
        oath_cte = """
        oath AS (
            SELECT p.person_id, 0::bigint AS oath_respondent_count
            FROM app.person p
        )
        """

    return f"""
    CREATE MATERIALIZED VIEW app.person_summary AS
    WITH {portfolios_cte}, {donations_cte}, {oath_cte}
    SELECT
        p.person_id,
        p.normalized_name,
        p.display_name,
        coalesce(pf.portfolio_ids, ARRAY[]::bigint[]) AS portfolio_ids,
        coalesce(d.donation_count, 0)   AS donation_count,
        coalesce(d.donation_total, 0)   AS donation_total,
        coalesce(o.oath_respondent_count, 0) AS oath_respondent_count
    FROM app.person p
    LEFT JOIN portfolios pf ON pf.person_id = p.person_id
    LEFT JOIN donations d   ON d.person_id = p.person_id
    LEFT JOIN oath o        ON o.person_id = p.person_id
    WITH NO DATA;
    """


PERSON_SUMMARY_INDEXES = """
    CREATE UNIQUE INDEX person_summary_person_id_uidx ON app.person_summary (person_id);
    CREATE INDEX person_summary_display_name_trgm_idx ON app.person_summary
        USING gin (display_name public.gin_trgm_ops);
    CREATE INDEX person_summary_normalized_name_idx ON app.person_summary (normalized_name);
"""


# --------------------------------------------------------------------------- #
# entity_summary
# --------------------------------------------------------------------------- #
def _entity_summary_sql(*, have_hpd_contacts: bool) -> str:
    # Portfolios + business-address display via hpd_contacts match on
    # entity-normalized name. BUSINESS addresses only (legal posture).
    if have_hpd_contacts:
        match_cte = """
        matched AS (
            SELECT e.entity_id,
                   coalesce(array_agg(DISTINCT c.portfolio_id)
                            FILTER (WHERE c.portfolio_id IS NOT NULL),
                            ARRAY[]::bigint[]) AS portfolio_ids,
                   coalesce(jsonb_agg(DISTINCT
                       nullif(btrim(concat_ws(' ',
                           c.businesshousenumber, c.businessstreetname,
                           c.businessapartment, c.businesscity,
                           c.businessstate, c.businesszip)), ''))
                       FILTER (WHERE nullif(btrim(concat_ws(' ',
                           c.businesshousenumber, c.businessstreetname,
                           c.businessapartment, c.businesscity,
                           c.businessstate, c.businesszip)), '') IS NOT NULL),
                       '[]'::jsonb) AS business_addresses
            FROM app.entity e
            LEFT JOIN public.hpd_contacts c
              ON app.normalize_entity_name(coalesce(
                     nullif(btrim(c.corporationname), ''),
                     nullif(btrim(concat_ws(' ', c.firstname, c.lastname)), '')))
                 = e.normalized_name
            GROUP BY e.entity_id
        )
        """
    else:
        match_cte = """
        matched AS (
            SELECT e.entity_id, ARRAY[]::bigint[] AS portfolio_ids,
                   '[]'::jsonb AS business_addresses
            FROM app.entity e
        )
        """
    return f"""
    CREATE MATERIALIZED VIEW app.entity_summary AS
    WITH {match_cte}
    SELECT
        e.entity_id,
        e.normalized_name,
        e.dos_id,
        coalesce(m.portfolio_ids, ARRAY[]::bigint[]) AS portfolio_ids,
        coalesce(m.business_addresses, '[]'::jsonb)  AS business_addresses
    FROM app.entity e
    LEFT JOIN matched m ON m.entity_id = e.entity_id
    WITH NO DATA;
    """


ENTITY_SUMMARY_INDEXES = """
    CREATE UNIQUE INDEX entity_summary_entity_id_uidx ON app.entity_summary (entity_id);
    CREATE INDEX entity_summary_normalized_name_trgm_idx ON app.entity_summary
        USING gin (normalized_name public.gin_trgm_ops);
    CREATE INDEX entity_summary_dos_id_idx ON app.entity_summary (dos_id);
"""


# --------------------------------------------------------------------------- #
# Presence detection + shared (re)build entry points
# --------------------------------------------------------------------------- #
# IMPORTANT ORDERING NOTE
# -----------------------
# Alembic applies sibling branches (all rooted at 0001) in descending
# revision-id order, so ``5b01`` — the highest id — applies FIRST, before any
# of the 3.*/4.a migrations that create the functions/tables these views read
# (app.latest_deed, app.oath_by_bbl, app.hpd_active_registration, app.bbl_tax,
# app.portfolio_aggregate, ...). Every external dependency is therefore probed
# for EXISTENCE here: absent ones degrade to an empty-shaped stub so
# ``alembic upgrade heads`` always succeeds. The migration thus creates the
# four views (as stubs on a fresh DB). Once the upstream objects + ingested
# data are present, ``python -m etl.refresh_views --rebuild`` re-runs
# :func:`create_all` to re-create the views with their real bodies, then
# refreshes. Routine ``just refresh-views`` only refreshes (CONCURRENTLY).


def _presence(tbl, fn, col) -> dict:
    """Probe which optional upstream objects exist.

    ``tbl(schema, table) -> bool``, ``fn(qualified_name) -> bool`` and
    ``col(schema, table, column) -> bool`` are backend-agnostic existence
    checks (work for both the alembic bind and a plain psycopg connection).
    """
    have_hpd_reg = tbl("public", "hpd_registrations")
    have_oath_raw = tbl("public", "oath_hearings")
    # Every hpd_contacts CTE reads the portfolio_id column, which task 4.a
    # (4a01) adds AFTER 5b01 runs — so require the column, not just the table.
    have_hpd_contacts = tbl("public", "hpd_contacts") and col(
        "public", "hpd_contacts", "portfolio_id"
    )
    return {
        "have_bbl_tax": tbl("app", "bbl_tax"),
        "have_hpd_contacts": have_hpd_contacts,
        "have_hpd_reg": have_hpd_reg,
        "have_portfolio_agg": tbl("app", "portfolio_aggregate"),
        "have_cfb": tbl("public", "cfb_contributions"),
        "have_oath_raw": have_oath_raw,
        # A function CTE is only safe when BOTH the function and the raw table
        # it late-binds at call time are present (else REFRESH would raise
        # undefined_function / undefined_table).
        "have_active_reg": fn("app.hpd_active_registration") and have_hpd_reg,
        "have_oath": fn("app.oath_by_bbl") and have_oath_raw,
        "have_acris": (
            fn("app.latest_deed")
            and fn("app.latest_mortgage")
            and tbl("public", "real_property_legals")
        ),
    }


def _run(execute, sql_block: str) -> None:
    """Execute every ``;``-separated statement in ``sql_block``.

    The view bodies / index blocks contain no embedded semicolons, so a plain
    split is safe and lets the same builder feed both ``op.execute`` (alembic)
    and a per-statement ``cursor.execute`` (psycopg, in refresh_views).
    """
    for stmt in sql_block.split(";"):
        stmt = stmt.strip()
        if stmt:
            execute(stmt)


def drop_all(execute) -> None:
    for name in VIEW_NAMES:
        execute(f"DROP MATERIALIZED VIEW IF EXISTS app.{name} CASCADE")


def create_all(execute, tbl, fn, col) -> None:
    """(Re)create the four matviews + indexes against current object presence.

    Idempotent: callers drop first (see :func:`drop_all`). ``execute`` runs a
    single SQL statement.
    """
    p = _presence(tbl, fn, col)
    _run(execute, _bbl_summary_sql(
        have_bbl_tax=p["have_bbl_tax"],
        have_active_reg=p["have_active_reg"],
        have_oath=p["have_oath"],
        have_hpd_contacts=p["have_hpd_contacts"],
        have_acris=p["have_acris"],
    ))
    _run(execute, BBL_SUMMARY_INDEXES)
    _run(execute, _portfolio_summary_sql(
        have_hpd_contacts=p["have_hpd_contacts"],
        have_hpd_reg=p["have_hpd_reg"],
        have_portfolio_agg=p["have_portfolio_agg"],
    ))
    _run(execute, PORTFOLIO_SUMMARY_INDEXES)
    _run(execute, _person_summary_sql(
        have_hpd_contacts=p["have_hpd_contacts"],
        have_cfb=p["have_cfb"],
        have_oath=p["have_oath_raw"],
    ))
    _run(execute, PERSON_SUMMARY_INDEXES)
    _run(execute, _entity_summary_sql(have_hpd_contacts=p["have_hpd_contacts"]))
    _run(execute, ENTITY_SUMMARY_INDEXES)


def _alembic_checkers():
    """Return (tbl, fn, col) existence checks bound to the alembic connection."""
    bind = op.get_bind()

    def tbl(schema: str, table: str) -> bool:
        return table_exists(bind, schema, table)

    def fn(qualified: str) -> bool:
        return bool(
            bind.exec_driver_sql(
                f"SELECT to_regproc('{qualified}') IS NOT NULL"
            ).scalar()
        )

    def col(schema: str, table: str, column: str) -> bool:
        return bool(
            bind.exec_driver_sql(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                f"WHERE table_schema='{schema}' AND table_name='{table}' "
                f"AND column_name='{column}')"
            ).scalar()
        )

    return tbl, fn, col


# --------------------------------------------------------------------------- #
def upgrade() -> None:
    tbl, fn, col = _alembic_checkers()
    # Idempotent: drop any pre-existing matviews then (re)create against the
    # objects currently present (stubs for absent ones — see ordering note).
    drop_all(op.execute)
    create_all(op.execute, tbl, fn, col)


def downgrade() -> None:
    drop_all(op.execute)
