"""Graph query API: pure SQL over the reader's tables, no model calls.

Term lookups are alias-aware: a label matches terms by `label`/`norm_label` case-insensitively, then expands
to every term sharing the same canonical root (`COALESCE(term.canonical_id, term.id)`), so once 2.b sets
`canonical_id`, "assessed valuation" and "assessed value" resolve to the same rows.

Provision-bearing rows always carry `cite`, `heading`, `text`, `text_norm`; extraction rows also carry `quote`.
"""
from __future__ import annotations

import sqlite3

_P = "p.cite, p.heading, p.text, p.text_norm"


def _root_ids(con: sqlite3.Connection, term_label: str) -> list[int]:
    """Canonical roots of every term whose label matches (case-insensitive, whitespace-stripped)."""
    lab = term_label.strip().lower()
    return [r[0] for r in con.execute(
        "SELECT DISTINCT COALESCE(canonical_id, id) FROM term WHERE lower(trim(label))=? OR lower(norm_label)=?", (lab, lab))]


def _group_sql(roots: list[int]) -> tuple[str, list[int]]:
    return f"SELECT id FROM term WHERE COALESCE(canonical_id, id) IN ({','.join('?' * len(roots))})", roots


def _extractions(con: sqlite3.Connection, table: str, term_label: str) -> list[sqlite3.Row]:
    roots = _root_ids(con, term_label)
    if not roots:
        return []
    grp, args = _group_sql(roots)
    extra = ", x.scope" if table == "definition" else ""
    return con.execute(
        f"SELECT x.id, x.term_id, t.label, x.provision_id, x.quote, x.verified{extra}, {_P} "
        f"FROM {table} x JOIN term t ON t.id=x.term_id JOIN provision p ON p.id=x.provision_id "
        f"WHERE x.term_id IN ({grp}) ORDER BY p.cite, x.id", args).fetchall()


def definitions(con: sqlite3.Connection, term_label: str) -> list[sqlite3.Row]:
    """Definition rows for the term (and its aliases) joined to the defining provision."""
    return _extractions(con, "definition", term_label)


def uses(con: sqlite3.Connection, term_label: str) -> list[sqlite3.Row]:
    """term_use rows for the term (and its aliases) joined to the using provision."""
    return _extractions(con, "term_use", term_label)


def touches(con: sqlite3.Connection, term_label: str) -> list[sqlite3.Row]:
    """Distinct provisions that define OR use the term; `defines`/`uses` are 0/1 flags."""
    roots = _root_ids(con, term_label)
    if not roots:
        return []
    grp, args = _group_sql(roots)
    return con.execute(
        f"SELECT p.id, {_P}, MAX(r.d) AS defines, MAX(r.u) AS uses FROM ("
        f"  SELECT provision_id pid, 1 d, 0 u FROM definition WHERE term_id IN ({grp})"
        f"  UNION ALL SELECT provision_id, 0, 1 FROM term_use WHERE term_id IN ({grp})"
        f") r JOIN provision p ON p.id=r.pid GROUP BY p.id ORDER BY p.cite", args + args).fetchall()


def dangling_xrefs(con: sqlite3.Connection, limit: int = 200) -> list[sqlite3.Row]:
    """xrefs that point at no provision and are not classified as resolved elsewhere (resolution NULL or
    'unresolved'). `cite`/`heading`/`text`/`text_norm` describe the *from* provision; `to_cite` is the raw target."""
    return con.execute(
        f"SELECT x.id, x.from_provision_id, x.to_cite, x.kind, x.quote, x.resolution, x.verified, {_P} "
        "FROM xref x JOIN provision p ON p.id=x.from_provision_id "
        "WHERE x.to_provision_id IS NULL AND (x.resolution IS NULL OR x.resolution='unresolved') "
        "ORDER BY x.id LIMIT ?", (limit,)).fetchall()


def thresholds_by_name(con: sqlite3.Connection) -> dict[str, list[sqlite3.Row]]:
    """Threshold rows grouped by lower(trim(name)); only names with >= 2 rows are returned."""
    out: dict[str, list[sqlite3.Row]] = {}
    for r in con.execute(
            f"SELECT lower(trim(t.name)) AS key, t.id, t.provision_id, t.name, t.kind, t.value_num, t.unit, t.comparator, "
            f"t.quote, t.verified, {_P} FROM threshold t JOIN provision p ON p.id=t.provision_id "
            "WHERE t.name IS NOT NULL AND trim(t.name)!='' AND lower(trim(t.name)) IN ("
            "  SELECT lower(trim(name)) FROM threshold WHERE name IS NOT NULL GROUP BY lower(trim(name)) HAVING COUNT(*)>=2) "
            "ORDER BY key, p.cite, t.id"):
        out.setdefault(r["key"], []).append(r)
    return out


def multi_definitions(con: sqlite3.Connection) -> list[tuple[str, list[sqlite3.Row]]]:
    """(canonical label, definition rows) for every term group defined in >= 2 distinct provisions."""
    out = []
    for g in con.execute(
            "SELECT COALESCE(t.canonical_id, t.id) AS root FROM definition d JOIN term t ON t.id=d.term_id "
            "GROUP BY root HAVING COUNT(DISTINCT d.provision_id)>=2 ORDER BY root"):
        label = con.execute("SELECT label FROM term WHERE id=?", (g["root"],)).fetchone()["label"]
        grp, args = _group_sql([g["root"]])
        rows = con.execute(
            f"SELECT d.id, d.term_id, t.label, d.provision_id, d.quote, d.scope, d.verified, {_P} "
            f"FROM definition d JOIN term t ON t.id=d.term_id JOIN provision p ON p.id=d.provision_id "
            f"WHERE d.term_id IN ({grp}) ORDER BY p.cite, d.id", args).fetchall()
        out.append((label, rows))
    return out


def neighbourhood(con: sqlite3.Connection, provision_id: int, depth: int = 1) -> dict:
    """{"provision", "xrefs_out", "xrefs_in", "terms", "siblings"} around one provision. Raises KeyError if absent.

    xrefs are followed through resolved `to_provision_id` links up to `depth` hops; each xref row has a `hop`
    column (1 = direct). xrefs_out rows describe the target (`cite` etc. NULL when unresolved), xrefs_in rows
    describe the source. `terms` are the terms defined/used *in this provision* (`role` = definition|use).
    `siblings` share this provision's parent_id (empty for top-level provisions)."""
    prov = con.execute("SELECT * FROM provision WHERE id=?", (provision_id,)).fetchone()
    if prov is None:
        raise KeyError(f"no provision id {provision_id}")
    out_rows, in_rows = [], []
    seen_x: set[int] = set()
    frontier, visited = {provision_id}, {provision_id}
    for hop in range(1, max(depth, 1) + 1):
        nxt: set[int] = set()
        for pid in sorted(frontier):
            for r in con.execute(
                    f"SELECT ? AS hop, x.id, x.from_provision_id, x.to_cite, x.to_provision_id, x.kind, x.quote, x.resolution, {_P} "
                    "FROM xref x LEFT JOIN provision p ON p.id=x.to_provision_id WHERE x.from_provision_id=? ORDER BY x.id", (hop, pid)):
                if r["id"] not in seen_x:
                    seen_x.add(r["id"]); out_rows.append(r)
                if r["to_provision_id"] is not None:
                    nxt.add(r["to_provision_id"])
            for r in con.execute(
                    f"SELECT ? AS hop, x.id, x.from_provision_id, x.to_cite, x.to_provision_id, x.kind, x.quote, x.resolution, {_P} "
                    "FROM xref x JOIN provision p ON p.id=x.from_provision_id WHERE x.to_provision_id=? ORDER BY x.id", (hop, pid)):
                if r["id"] not in seen_x:
                    seen_x.add(r["id"]); in_rows.append(r)
                nxt.add(r["from_provision_id"])
        frontier = nxt - visited
        visited |= frontier
        if not frontier:
            break
    terms = con.execute(
        "SELECT t.id, t.label, t.canonical_id, 'definition' AS role, d.quote FROM definition d JOIN term t ON t.id=d.term_id "
        "WHERE d.provision_id=? UNION ALL "
        "SELECT t.id, t.label, t.canonical_id, 'use', u.quote FROM term_use u JOIN term t ON t.id=u.term_id "
        "WHERE u.provision_id=? ORDER BY 4, 2", (provision_id, provision_id)).fetchall()
    siblings = [] if prov["parent_id"] is None else con.execute(
        "SELECT id, cite, heading, text, text_norm FROM provision WHERE parent_id=? AND id!=? ORDER BY id",
        (prov["parent_id"], provision_id)).fetchall()
    return {"provision": prov, "xrefs_out": out_rows, "xrefs_in": in_rows, "terms": terms, "siblings": siblings}


def fts(con: sqlite3.Connection, query: str, limit: int = 20) -> list[sqlite3.Row]:
    """provision_fts MATCH, best (bm25) first. A query that is not valid FTS5 syntax (e.g. '§425', stray quotes)
    is retried as a conjunction of quoted literal tokens."""
    sql = (f"SELECT p.id, {_P}, bm25(provision_fts) AS rank FROM provision_fts JOIN provision p ON p.id=provision_fts.rowid "
           "WHERE provision_fts MATCH ? ORDER BY rank LIMIT ?")
    try:
        return con.execute(sql, (query, limit)).fetchall()
    except sqlite3.OperationalError:
        lit = " ".join('"' + tok.replace('"', '""') + '"' for tok in query.split())
        return con.execute(sql, (lit, limit)).fetchall() if lit else []


def provision_by_cite(con: sqlite3.Connection, cite: str) -> sqlite3.Row | None:
    """The provision row with exactly this cite, or None."""
    return con.execute("SELECT * FROM provision WHERE cite=?", (cite,)).fetchone()
