"""Rebuild the landlord portfolio graph (``just rebuild-graph``).

Entry point: ``python -m etl.portfolio.rebuild``.

Algorithm (spec 4.a; reproduces JustFix "Who Owns What" + an edge-pruning
improvement):

  1. NODES   — one node per distinct ``(app.normalize_name(name),
               app.normalize_address(business address))`` over
               ``hpd_contacts`` rows whose ``type`` is an owner role.
  2. EDGES   — two undirected edge classes:
                 (a) two nodes sharing the same normalized business address
                     (that address is NOT pruned, see step 3);
                 (b) two nodes whose normalized names have trigram
                     ``similarity() >= 0.85``.
  3. PRUNE   — a business address carried by MORE than the settings threshold
               (``portfolio_edge_prune_threshold``, default 50) distinct
               nodes is excluded *as an edge source* (registered-agent /
               law-office chaining). The address stays on every contact row
               for display; only its address-edges are dropped. Every pruned
               address + its occupancy count is written to
               ``excluded_addresses.tsv`` (repo root, gitignored).
  4. COMPONENTS — connected components via networkx -> one ``portfolio_id``
               per component, written back to ``hpd_contacts.portfolio_id``
               (the single sanctioned raw-table mutation).
  5. AGGREGATES — per-portfolio rollups into ``app.portfolio_aggregate``
               (exposed by ``app.portfolio(portfolio_id)``).

Idempotent and full-lock (runs in the 02:00-06:00 window). Components are
deterministic: ``portfolio_id`` = the smallest node_id in the component, so
reruns over unchanged data yield identical ids.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import networkx as nx
import psycopg

from common.settings import Settings
from etl.portfolio.sql import CONTACT_NODES_SQL, OWNER_TYPES

logger = logging.getLogger("etl.portfolio.rebuild")

REPO_ROOT = Path(__file__).resolve().parents[2]
EXCLUDED_ADDRESSES_TSV = REPO_ROOT / "excluded_addresses.tsv"

# Trigram name-edge threshold (the spec value; pg_trgm similarity()).
NAME_SIMILARITY_THRESHOLD = 0.85

# A normalized name carried by MORE than this many distinct nodes (i.e.
# distinct business addresses) is too common to be identifying — think
# "DAVID COHEN" — so it stops creating name edges, mirroring the address
# prune. Nodes with a pruned name still link by shared address.
NAME_PRUNE_THRESHOLD = 25
EXCLUDED_NAMES_TSV = REPO_ROOT / "excluded_names.tsv"


def _build_node_tables(cur: psycopg.Cursor) -> tuple[int, int]:
    """Materialize node working tables. Returns (node_count, row_count)."""
    # Per-contact-row projection (ctid -> node key + bbl). TEMP tables cannot
    # be schema-qualified, so plain (unqualified) names are used throughout.
    cur.execute("DROP TABLE IF EXISTS app_portfolio_node_row")
    cur.execute(
        f"CREATE TEMP TABLE app_portfolio_node_row AS {CONTACT_NODES_SQL}",
        {"owner_types": list(OWNER_TYPES)},
    )
    cur.execute("SELECT count(*) FROM app_portfolio_node_row")
    row_count = int(cur.fetchone()[0])

    # Distinct nodes, each assigned a stable small-integer node_id (row_number
    # over the sorted key -> deterministic across reruns on unchanged data).
    cur.execute("DROP TABLE IF EXISTS app_portfolio_node")
    cur.execute(
        """
        CREATE TEMP TABLE app_portfolio_node AS
        SELECT
            row_number() OVER (ORDER BY norm_name, norm_addr) AS node_id,
            norm_name,
            norm_addr
        FROM (
            SELECT DISTINCT norm_name, norm_addr FROM app_portfolio_node_row
        ) d
        """
    )
    cur.execute("CREATE UNIQUE INDEX ON app_portfolio_node (norm_name, norm_addr)")
    cur.execute("CREATE INDEX ON app_portfolio_node (norm_addr)")
    cur.execute("CREATE INDEX ON app_portfolio_node (norm_name)")
    cur.execute("ANALYZE app_portfolio_node")
    cur.execute("SELECT count(*) FROM app_portfolio_node")
    node_count = int(cur.fetchone()[0])

    # Distinct names, each a stable name_id. Name edges (trigram similarity)
    # are computed over THIS set, then fanned out to nodes — so identical
    # names are compared once, not once per node-pair. The GIN trigram index
    # lives here (over distinct names) to bound the similarity self-join.
    cur.execute("DROP TABLE IF EXISTS app_portfolio_name")
    cur.execute(
        """
        CREATE TEMP TABLE app_portfolio_name AS
        SELECT row_number() OVER (ORDER BY norm_name) AS name_id, norm_name
        FROM (SELECT DISTINCT norm_name FROM app_portfolio_node) d
        """
    )
    cur.execute("CREATE UNIQUE INDEX ON app_portfolio_name (norm_name)")
    cur.execute("CREATE UNIQUE INDEX ON app_portfolio_name (name_id)")
    cur.execute(
        "CREATE INDEX ON app_portfolio_name "
        "USING gin (norm_name public.gin_trgm_ops)"
    )
    cur.execute("ANALYZE app_portfolio_name")
    return node_count, row_count


def _write_pruned_addresses(cur: psycopg.Cursor, threshold: int) -> int:
    """Find over-threshold addresses, write the TSV, return pruned count.

    A normalized business address carried by MORE than ``threshold`` distinct
    nodes is excluded as an edge source. The full set is written (with
    occupancy counts) to ``excluded_addresses.tsv``.
    """
    cur.execute("DROP TABLE IF EXISTS app_portfolio_pruned_addr")
    cur.execute(
        """
        CREATE TEMP TABLE app_portfolio_pruned_addr AS
        SELECT norm_addr, count(*) AS occupancy
        FROM app_portfolio_node
        GROUP BY norm_addr
        HAVING count(*) > %(threshold)s
        """,
        {"threshold": threshold},
    )
    cur.execute("CREATE UNIQUE INDEX ON app_portfolio_pruned_addr (norm_addr)")

    cur.execute(
        "SELECT norm_addr, occupancy FROM app_portfolio_pruned_addr "
        "ORDER BY occupancy DESC, norm_addr"
    )
    rows = cur.fetchall()
    with EXCLUDED_ADDRESSES_TSV.open("w", encoding="utf-8") as fh:
        fh.write("normalized_address\toccupancy\n")
        for addr, occ in rows:
            fh.write(f"{addr}\t{occ}\n")
    logger.info(
        "pruned %d business addresses (> %d distinct entities); wrote %s",
        len(rows),
        threshold,
        EXCLUDED_ADDRESSES_TSV,
    )
    return len(rows)


def _write_pruned_names(cur: psycopg.Cursor, threshold: int) -> int:
    """Find over-threshold names, write the TSV, return pruned count.

    Symmetric with :func:`_write_pruned_addresses`: a normalized name carried
    by MORE than ``threshold`` distinct nodes is excluded as a name-edge
    source (both the exact-match name vertex and the trigram arm). The name
    stays on every contact row for display; only its name edges are dropped.
    """
    cur.execute("DROP TABLE IF EXISTS app_portfolio_pruned_name")
    cur.execute(
        """
        CREATE TEMP TABLE app_portfolio_pruned_name AS
        SELECT m.name_id, n.norm_name, count(*) AS occupancy
        FROM app_portfolio_node n
        JOIN app_portfolio_name m ON m.norm_name = n.norm_name
        GROUP BY m.name_id, n.norm_name
        HAVING count(*) > %(threshold)s
        """,
        {"threshold": threshold},
    )
    cur.execute("CREATE UNIQUE INDEX ON app_portfolio_pruned_name (name_id)")

    cur.execute(
        "SELECT norm_name, occupancy FROM app_portfolio_pruned_name "
        "ORDER BY occupancy DESC, norm_name"
    )
    rows = cur.fetchall()
    with EXCLUDED_NAMES_TSV.open("w", encoding="utf-8") as fh:
        fh.write("normalized_name\toccupancy\n")
        for name, occ in rows:
            fh.write(f"{name}\t{occ}\n")
    logger.info(
        "pruned %d names (> %d distinct nodes); wrote %s",
        len(rows),
        threshold,
        EXCLUDED_NAMES_TSV,
    )
    return len(rows)


def _collect_edges(cur: psycopg.Cursor) -> tuple[list[tuple[int, int]], int, int]:
    """Return (addr_edges, name_pair_edges).

    ``addr_edges`` are ``(node_id, node_id)`` pairs sharing a non-pruned
    address; ``name_pair_edges`` are ``(name_id, name_id)`` pairs of
    trigram-similar DISTINCT names. The heavy candidate matching (equi-join on
    address, trigram index probe on name) runs in Postgres; networkx does the
    component union (see ``_assign_components``).
    """
    # (a) Address edges: distinct node pairs sharing a NON-pruned normalized
    #     address. The self-join is bounded because pruned (high-occupancy)
    #     addresses are removed first, so no address spans > threshold nodes.
    cur.execute(
        """
        SELECT a.node_id, b.node_id
        FROM app_portfolio_node a
        JOIN app_portfolio_node b
          ON a.norm_addr = b.norm_addr
         AND a.node_id < b.node_id
        WHERE NOT EXISTS (
            SELECT 1 FROM app_portfolio_pruned_addr p
            WHERE p.norm_addr = a.norm_addr
        )
        """
    )
    addr_edges = [(int(x), int(y)) for x, y in cur.fetchall()]

    # (b) Name edges. Computed over DISTINCT names (not nodes): the trigram
    #     similarity of two names is independent of how many nodes carry each,
    #     so collapsing to distinct names first avoids the quadratic blow-up
    #     of comparing identical strings node-by-node. We emit name_id pairs;
    #     the rebuild then fans them out to node pairs via the name->nodes map
    #     and (separately) connects all same-name nodes through a name vertex.
    #     pg_trgm '%' uses the GIN index to find candidates; similarity()
    #     enforces the exact 0.85 cutoff.
    cur.execute(
        "SELECT set_config('pg_trgm.similarity_threshold', %s, false)",
        (str(NAME_SIMILARITY_THRESHOLD),),
    )
    cur.execute(
        """
        SELECT a.name_id, b.name_id
        FROM app_portfolio_name a
        JOIN app_portfolio_name b
          ON a.norm_name %% b.norm_name
         AND a.name_id < b.name_id
        WHERE similarity(a.norm_name, b.norm_name) >= %(thresh)s
          AND NOT EXISTS (
              SELECT 1 FROM app_portfolio_pruned_name p
              WHERE p.name_id IN (a.name_id, b.name_id)
          )
        """,
        {"thresh": NAME_SIMILARITY_THRESHOLD},
    )
    name_pair_edges = [(int(x), int(y)) for x, y in cur.fetchall()]

    return addr_edges, name_pair_edges


def _assign_components(
    node_name: list[tuple[int, int | None]],
    addr_edges: list[tuple[int, int]],
    name_pair_edges: list[tuple[int, int]],
) -> dict[int, int]:
    """Connected components via networkx -> {node_id: portfolio_id}.

    Two vertex namespaces share one graph:
      * real nodes      -> positive ints (node_id),
      * name vertices   -> ``("N", name_id)`` tuples.
    Every node with a non-pruned name is linked to its name vertex (so all
    same-name nodes connect transitively through it — the "shared name" edge
    class, exact-match arm; nodes whose name was pruned as too common carry
    ``name_id=None`` and connect only by address),
    trigram name pairs link name vertices to each other (the >=0.85 arm), and
    address edges link nodes directly. Each node is a vertex even if isolated,
    so singletons get their own portfolio. ``portfolio_id`` is the MINIMUM
    real node_id in the component -> stable across reruns on unchanged data.
    """
    g = nx.Graph()
    node_ids = [nid for nid, _ in node_name]
    g.add_nodes_from(node_ids)
    # node <-> its name vertex
    g.add_edges_from(
        (nid, ("N", name_id))
        for nid, name_id in node_name
        if name_id is not None
    )
    # trigram-similar name vertices
    g.add_edges_from((("N", a), ("N", b)) for a, b in name_pair_edges)
    # shared-address node pairs
    g.add_edges_from(addr_edges)

    mapping: dict[int, int] = {}
    component_count = 0
    for comp in nx.connected_components(g):
        real = [v for v in comp if isinstance(v, int)]
        if not real:
            continue  # a name-only island with no nodes (cannot happen, guard)
        pid = min(real)
        for v in real:
            mapping[v] = pid
        component_count += 1
    logger.info("assigned %d connected components", component_count)
    return mapping


def _write_portfolio_ids(cur: psycopg.Cursor, mapping: dict[int, int]) -> None:
    """Write portfolio_id back to hpd_contacts via the node key -> pid chain.

    The mapping is keyed by node_id; we resolve each node_id to its
    (norm_name, norm_addr) key, then update every contact row whose recomputed
    key matches. We deliberately recompute the key from the live
    ``hpd_contacts`` columns (rather than carrying a captured ``ctid``) because
    the reset-to-NULL update would change row ctids mid-transaction.
    """
    # Load the {node_id: portfolio_id} mapping into a temp table.
    cur.execute("DROP TABLE IF EXISTS app_portfolio_map")
    cur.execute(
        "CREATE TEMP TABLE app_portfolio_map "
        "(node_id bigint PRIMARY KEY, portfolio_id bigint)"
    )
    if mapping:
        with cur.copy(
            "COPY app_portfolio_map (node_id, portfolio_id) FROM STDIN"
        ) as cp:
            for nid, pid in mapping.items():
                cp.write_row((nid, pid))
    cur.execute("ANALYZE app_portfolio_map")

    # node key -> portfolio_id, materialized once for the keyed UPDATE.
    cur.execute("DROP TABLE IF EXISTS app_portfolio_key_pid")
    cur.execute(
        """
        CREATE TEMP TABLE app_portfolio_key_pid AS
        SELECT n.norm_name, n.norm_addr, m.portfolio_id
        FROM app_portfolio_node n
        JOIN app_portfolio_map m ON m.node_id = n.node_id
        """
    )
    cur.execute(
        "CREATE INDEX ON app_portfolio_key_pid (norm_name, norm_addr)"
    )
    cur.execute("ANALYZE app_portfolio_key_pid")

    # Resolve each contact row's portfolio_id ONCE (ctids stable: no mutation
    # yet), recomputing its node key inline via the shared expression. Owner
    # types only carry a key; everything else resolves to NULL. The LEFT JOIN
    # gives a complete (ctid -> pid-or-NULL) map.
    from etl.portfolio.sql import OWNER_TYPES, RAW_ADDR_EXPR, RAW_NAME_EXPR

    cur.execute("DROP TABLE IF EXISTS app_portfolio_row_pid")
    cur.execute(
        f"""
        CREATE TEMP TABLE app_portfolio_row_pid AS
        SELECT c.ctid AS row_ctid, kp.portfolio_id
        FROM public.hpd_contacts c
        LEFT JOIN app_portfolio_key_pid kp
          ON c.type = ANY(%(owner_types)s)
         AND kp.norm_name = app.normalize_name({RAW_NAME_EXPR})
         AND kp.norm_addr = app.normalize_address({RAW_ADDR_EXPR})
        """,
        {"owner_types": list(OWNER_TYPES)},
    )
    cur.execute("CREATE INDEX ON app_portfolio_row_pid (row_ctid)")
    cur.execute("ANALYZE app_portfolio_row_pid")

    # Single keyed UPDATE by ctid (valid: the map was built before this, the
    # only mutation, runs). Every row is written exactly once, so de-listed
    # rows correctly go NULL and reruns never keep a stale id.
    cur.execute(
        """
        UPDATE public.hpd_contacts AS c
        SET portfolio_id = rp.portfolio_id
        FROM app_portfolio_row_pid rp
        WHERE c.ctid = rp.row_ctid
          AND c.portfolio_id IS DISTINCT FROM rp.portfolio_id
        """
    )


def _compute_aggregates(cur: psycopg.Cursor) -> int:
    """Recompute app.portfolio_aggregate from raw facts. Returns row count.

    Each portfolio's BBL set is the distinct parent-registration BBLs of its
    contact rows. Aggregates degrade gracefully: violation/complaint/eviction/
    tax/oath sources are LEFT-joined, so a portfolio with no matching facts
    reports zeros rather than failing.
    """
    # Portfolio -> distinct BBL set (from the contact rows' parent regs).
    cur.execute("DROP TABLE IF EXISTS app_portfolio_bbl")
    cur.execute(
        """
        CREATE TEMP TABLE app_portfolio_bbl AS
        SELECT DISTINCT c.portfolio_id, r.bbl
        FROM public.hpd_contacts c
        JOIN (
            SELECT DISTINCT ON (registrationid) registrationid, bbl, boroid, block, lot
            FROM public.hpd_registrations
            ORDER BY registrationid, lastregistrationdate DESC NULLS LAST
        ) raw ON raw.registrationid = c.registrationid
        CROSS JOIN LATERAL (
            SELECT app.normalize_bbl(
                COALESCE(raw.bbl,
                    raw.boroid::text || '-' || raw.block::text || '-' || raw.lot::text)
            ) AS bbl
        ) r
        WHERE c.portfolio_id IS NOT NULL AND r.bbl IS NOT NULL
        """
    )
    cur.execute("CREATE INDEX ON app_portfolio_bbl (portfolio_id)")
    cur.execute("CREATE INDEX ON app_portfolio_bbl (bbl)")
    cur.execute("ANALYZE app_portfolio_bbl")

    # Contact count per portfolio.
    cur.execute(
        """
        CREATE TEMP TABLE app_portfolio_contacts AS
        SELECT portfolio_id, count(*) AS contact_count
        FROM public.hpd_contacts
        WHERE portfolio_id IS NOT NULL
        GROUP BY portfolio_id
        """
    )

    # Open HPD violations by class (A/B/C) per BBL, from app.fact.
    _have_violations = _fact_present(cur, "hpd_violations")
    _have_complaints = _fact_present(cur, "hpd_complaints")
    _have_bbl_tax = _relation_present(cur, "app", "bbl_tax")
    # OATH needs BOTH the aggregate function AND its underlying raw table
    # (the function is late-bound and raises undefined_table otherwise).
    _have_oath = _function_present(cur, "oath_by_bbl") and _relation_present(
        cur, "public", "oath_hearings"
    )
    _have_evictions = _relation_present(cur, "public", "marshals_evictions")

    cur.execute("DROP TABLE IF EXISTS app_portfolio_aggregate_new")
    cur.execute(f"CREATE TEMP TABLE app_portfolio_aggregate_new AS {_aggregate_sql(have_violations=_have_violations, have_complaints=_have_complaints, have_bbl_tax=_have_bbl_tax, have_oath=_have_oath, have_evictions=_have_evictions)}")

    # Bulk-replace the persistent table.
    cur.execute("TRUNCATE app.portfolio_aggregate")
    cur.execute(
        """
        INSERT INTO app.portfolio_aggregate (
            portfolio_id, bbl_count, unit_count,
            open_violations_a, open_violations_b, open_violations_c,
            open_complaints, oath_penalties, evictions_executed,
            exemption_per_year, contact_count, rebuilt_at
        )
        SELECT
            portfolio_id, bbl_count, unit_count,
            open_violations_a, open_violations_b, open_violations_c,
            open_complaints, oath_penalties, evictions_executed,
            exemption_per_year, contact_count, now()
        FROM app_portfolio_aggregate_new
        """
    )
    cur.execute("SELECT count(*) FROM app.portfolio_aggregate")
    return int(cur.fetchone()[0])


def _aggregate_sql(
    *,
    have_violations: bool,
    have_complaints: bool,
    have_bbl_tax: bool,
    have_oath: bool,
    have_evictions: bool,
) -> str:
    """Assemble the per-portfolio aggregate SELECT, degrading on absent data.

    Sources that are not yet ingested contribute a zero/NULL-shaped CTE so the
    join shape is identical and the column always exists.
    """
    # --- violations (open Class A/B/C) ---
    if have_violations:
        violations_cte = """
        viol AS (
            SELECT
                f.bbl,
                count(*) FILTER (WHERE upper(f.payload->>'class') = 'A') AS open_a,
                count(*) FILTER (WHERE upper(f.payload->>'class') = 'B') AS open_b,
                count(*) FILTER (WHERE upper(f.payload->>'class') = 'C') AS open_c
            FROM app.fact f
            WHERE f.source_dataset = 'hpd_violations'
              AND f.bbl IS NOT NULL
              AND upper(coalesce(f.payload->>'violationstatus', '')) = 'OPEN'
            GROUP BY f.bbl
        )
        """
    else:
        violations_cte = """
        viol AS (
            SELECT NULL::char(10) AS bbl, 0::bigint AS open_a,
                   0::bigint AS open_b, 0::bigint AS open_c WHERE false
        )
        """

    # --- complaints (open) ---
    if have_complaints:
        complaints_cte = """
        compl AS (
            SELECT f.bbl, count(*) AS open_complaints
            FROM app.fact f
            WHERE f.source_dataset = 'hpd_complaints'
              AND f.bbl IS NOT NULL
              AND upper(coalesce(f.payload->>'complaintstatus', '')) = 'OPEN'
            GROUP BY f.bbl
        )
        """
    else:
        complaints_cte = """
        compl AS (
            SELECT NULL::char(10) AS bbl, 0::bigint AS open_complaints WHERE false
        )
        """

    # --- tax: PLUTO units + 421-a/J-51 $/yr ---
    if have_bbl_tax:
        tax_cte = """
        tax AS (
            SELECT
                t.bbl,
                coalesce(t.unitsres, 0) AS unitsres,
                coalesce(t."421a_per_year", 0) + coalesce(t.j51_per_year, 0)
                    AS exemption_per_year
            FROM app.bbl_tax t
        )
        """
    else:
        tax_cte = """
        tax AS (
            SELECT NULL::char(10) AS bbl, 0::bigint AS unitsres,
                   0::numeric AS exemption_per_year WHERE false
        )
        """

    # --- OATH penalties (summed across issuing agencies) ---
    if have_oath:
        oath_cte = """
        oath AS (
            SELECT b.bbl,
                   coalesce(sum(o.total_penalties), 0) AS oath_penalties
            FROM (SELECT DISTINCT bbl FROM app_portfolio_bbl) b
            CROSS JOIN LATERAL app.oath_by_bbl(b.bbl) o
            GROUP BY b.bbl
        )
        """
    else:
        oath_cte = """
        oath AS (
            SELECT NULL::char(10) AS bbl, 0::numeric AS oath_penalties WHERE false
        )
        """

    # --- marshal-executed evictions ---
    if have_evictions:
        evict_cte = """
        evict AS (
            SELECT bbl, count(*) AS evictions_executed
            FROM public.marshals_evictions
            WHERE bbl IS NOT NULL
            GROUP BY bbl
        )
        """
    else:
        evict_cte = """
        evict AS (
            SELECT NULL::char(10) AS bbl, 0::bigint AS evictions_executed WHERE false
        )
        """

    return f"""
    WITH
    {violations_cte},
    {complaints_cte},
    {tax_cte},
    {oath_cte},
    {evict_cte},
    per_bbl AS (
        SELECT
            pb.portfolio_id,
            pb.bbl,
            coalesce(tax.unitsres, 0)            AS unitsres,
            coalesce(tax.exemption_per_year, 0)  AS exemption_per_year,
            coalesce(viol.open_a, 0)             AS open_a,
            coalesce(viol.open_b, 0)             AS open_b,
            coalesce(viol.open_c, 0)             AS open_c,
            coalesce(compl.open_complaints, 0)   AS open_complaints,
            coalesce(oath.oath_penalties, 0)     AS oath_penalties,
            coalesce(evict.evictions_executed,0) AS evictions_executed
        FROM app_portfolio_bbl pb
        LEFT JOIN tax   ON tax.bbl   = pb.bbl
        LEFT JOIN viol  ON viol.bbl  = pb.bbl
        LEFT JOIN compl ON compl.bbl = pb.bbl
        LEFT JOIN oath  ON oath.bbl  = pb.bbl
        LEFT JOIN evict ON evict.bbl = pb.bbl
    ),
    rolled AS (
        SELECT
            portfolio_id,
            count(DISTINCT bbl)              AS bbl_count,
            sum(unitsres)::bigint            AS unit_count,
            sum(open_a)::bigint              AS open_violations_a,
            sum(open_b)::bigint              AS open_violations_b,
            sum(open_c)::bigint              AS open_violations_c,
            sum(open_complaints)::bigint     AS open_complaints,
            sum(oath_penalties)::numeric     AS oath_penalties,
            sum(evictions_executed)::bigint  AS evictions_executed,
            sum(exemption_per_year)::numeric AS exemption_per_year
        FROM per_bbl
        GROUP BY portfolio_id
    )
    SELECT
        coalesce(c.portfolio_id, r.portfolio_id) AS portfolio_id,
        coalesce(r.bbl_count, 0)                 AS bbl_count,
        coalesce(r.unit_count, 0)                AS unit_count,
        coalesce(r.open_violations_a, 0)         AS open_violations_a,
        coalesce(r.open_violations_b, 0)         AS open_violations_b,
        coalesce(r.open_violations_c, 0)         AS open_violations_c,
        coalesce(r.open_complaints, 0)           AS open_complaints,
        coalesce(r.oath_penalties, 0)            AS oath_penalties,
        coalesce(r.evictions_executed, 0)        AS evictions_executed,
        coalesce(r.exemption_per_year, 0)        AS exemption_per_year,
        coalesce(c.contact_count, 0)             AS contact_count
    FROM app_portfolio_contacts c
    FULL OUTER JOIN rolled r ON r.portfolio_id = c.portfolio_id
    """


def _fact_present(cur: psycopg.Cursor, source_dataset: str) -> bool:
    cur.execute(
        "SELECT EXISTS (SELECT 1 FROM app.fact WHERE source_dataset = %s LIMIT 1)",
        (source_dataset,),
    )
    return bool(cur.fetchone()[0])


def _relation_present(cur: psycopg.Cursor, schema: str, name: str) -> bool:
    cur.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = %s AND c.relname = %s AND c.relkind IN ('r','p','v','m')
        )
        """,
        (schema, name),
    )
    return bool(cur.fetchone()[0])


def _function_present(cur: psycopg.Cursor, name: str) -> bool:
    cur.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'app' AND p.proname = %s
        )
        """,
        (name,),
    )
    return bool(cur.fetchone()[0])


def rebuild(dsn: str | None = None, threshold: int | None = None) -> dict[str, int]:
    """Run the full citywide rebuild. Returns a stats dict."""
    settings = Settings()
    dsn = dsn or settings.database_url
    threshold = threshold if threshold is not None else settings.portfolio_edge_prune_threshold

    t0 = time.monotonic()
    stats: dict[str, int] = {}
    with psycopg.connect(dsn) as conn:
        conn.autocommit = False
        with conn.cursor() as cur:
            node_count, row_count = _build_node_tables(cur)
            stats["nodes"] = node_count
            stats["contact_rows"] = row_count

            pruned = _write_pruned_addresses(cur, threshold)
            stats["pruned_addresses"] = pruned

            pruned_names = _write_pruned_names(cur, NAME_PRUNE_THRESHOLD)
            stats["pruned_names"] = pruned_names

            addr_edges, name_pair_edges = _collect_edges(cur)
            stats["address_edges"] = len(addr_edges)
            stats["name_pair_edges"] = len(name_pair_edges)

            # node -> name_id mapping (one row per node). Pruned (too-common)
            # names get NO name vertex: their nodes stay in the graph but only
            # connect through shared addresses.
            cur.execute(
                """
                SELECT n.node_id, m.name_id
                FROM app_portfolio_node n
                LEFT JOIN app_portfolio_name m
                  ON m.norm_name = n.norm_name
                 AND NOT EXISTS (
                     SELECT 1 FROM app_portfolio_pruned_name p
                     WHERE p.name_id = m.name_id
                 )
                """
            )
            node_name = [
                (int(a), int(b) if b is not None else None)
                for a, b in cur.fetchall()
            ]
            mapping = _assign_components(node_name, addr_edges, name_pair_edges)
            stats["edges"] = len(addr_edges) + len(name_pair_edges)
            stats["components"] = len(set(mapping.values()))

            _write_portfolio_ids(cur, mapping)

            agg_rows = _compute_aggregates(cur)
            stats["portfolios_aggregated"] = agg_rows
        conn.commit()

    stats["elapsed_seconds"] = int(time.monotonic() - t0)
    logger.info(
        "rebuild complete: %d nodes, %d edges (%d addr + %d name-pair), "
        "%d components, %d pruned addrs, %d pruned names, "
        "%d aggregate rows in %ds",
        stats["nodes"], stats["edges"], stats["address_edges"],
        stats["name_pair_edges"], stats["components"], stats["pruned_addresses"],
        stats["pruned_names"], stats["portfolios_aggregated"],
        stats["elapsed_seconds"],
    )
    return stats


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    rebuild()


if __name__ == "__main__":
    main()
