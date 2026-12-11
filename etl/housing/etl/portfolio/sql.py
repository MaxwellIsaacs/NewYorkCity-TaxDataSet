"""Canonical SQL fragments for the portfolio graph.

Kept in one place so the node-key derivation is *byte-identical* everywhere
(rebuild, tests, and any downstream re-normalization in 5.a/5.b). The node key
is the pair ``(app.normalize_name(<name>), app.normalize_address(<biz addr>))``
exactly as the 4.a prompt mandates; the expressions below define what "<name>"
and "<biz addr>" mean for an ``hpd_contacts`` row.
"""

from __future__ import annotations

# Owner-role contact types that seed nodes (spec-mandated set).
OWNER_TYPES = ("HeadOfficer", "IndividualOwner", "CorporateOwner", "JointOwner")

# The raw "name" of a contact: the corporation name for corporate roles,
# otherwise the human first/last name. COALESCE picks corporationname first
# (HeadOfficer/CorporateOwner carry it); IndividualOwner/JointOwner carry a
# person name. Normalized via app.normalize_name per the spec.
RAW_NAME_EXPR = """
    COALESCE(
        NULLIF(btrim(c.corporationname), ''),
        NULLIF(btrim(concat_ws(' ', c.firstname, c.lastname)), '')
    )
"""

# The raw business *address* string assembled from the business-address
# columns (house number + street, then apartment/city/state/zip for
# disambiguation). app.normalize_address standardizes suffixes/directionals
# and collapses whitespace. Only BUSINESS address fields are ever used
# (legal posture: no human residential address exists on this table).
RAW_ADDR_EXPR = """
    concat_ws(' ',
        NULLIF(btrim(c.businesshousenumber), ''),
        NULLIF(btrim(c.businessstreetname), ''),
        NULLIF(btrim(c.businessapartment), ''),
        NULLIF(btrim(c.businesscity), ''),
        NULLIF(btrim(c.businessstate), ''),
        NULLIF(btrim(c.businesszip), '')
    )
"""

# Per-contact-row projection of the normalized node key. A row only
# participates if it has BOTH a non-null normalized name AND a non-null
# normalized address (an entity with no resolvable identity cannot anchor an
# edge). The distinct (norm_name, norm_addr) pairs over this projection are
# the graph nodes. portfolio_id is later written back by recomputing the same
# key from the live columns (see rebuild._write_portfolio_ids).
CONTACT_NODES_SQL = f"""
SELECT
    app.normalize_name({RAW_NAME_EXPR})         AS norm_name,
    app.normalize_address({RAW_ADDR_EXPR})      AS norm_addr
FROM public.hpd_contacts AS c
WHERE c.type = ANY(%(owner_types)s)
  AND app.normalize_name({RAW_NAME_EXPR}) IS NOT NULL
  AND app.normalize_address({RAW_ADDR_EXPR}) IS NOT NULL
"""
