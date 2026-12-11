"""ACRIS signatory enrichment — discover portfolio MERGE CANDIDATES.

Entry point: ``python -m etl.acris_enrichment.run``.

Algorithm (spec 3.b / task 5.a):

  1. For every BBL that HPD's portfolio graph (task 4.a) places under a
     ``portfolio_id``, collect the deed grantees (``app.latest_deed`` Party_2)
     and mortgage borrowers (``app.latest_mortgage`` Party_1). Staten-Island
     sentinel rows are skipped. Each signatory is carried with the supporting
     ``app.fact`` (``acris_parties``) ``fact_id`` (provenance).

  2. Resolve each party NAME:
       * ENTITY ROUTING — if ``app.normalize_entity_name`` strips a corporate
         designator (the entity-normalized name differs from the plain
         normalized name), the party is an entity (LLC / CORP / LP / ...). It
         is routed to ``app.entity`` resolution and never matched as a person.
       * HUMAN — otherwise the name is human-looking. We trigram-match it
         against existing ``app.person.normalized_name`` (the ONE sanctioned
         fuzzy step) at the configured threshold; on a match we reuse that
         ``person_id``, else we create a new ``source_dataset='acris'`` person.

  3. If a single resolved person P signs across N >= 2 BBLs whose HPD contacts
     carry DIFFERENT ``portfolio_id``s, record a MERGE CANDIDATE in
     ``app.portfolio_merge_candidate`` — person_id, the >= 2 distinct
     portfolio_ids, and per-BBL fact-backed evidence.

INVARIANTS (hard):
  * NO AUTO-MERGE. ``hpd_contacts.portfolio_id`` is READ-ONLY here; this module
    issues no UPDATE/INSERT/DELETE against it. The candidate is a SUGGESTION
    surfaced by 6.a's ``/api/person`` only.
  * Normalization only via ``app.normalize_name`` / ``app.normalize_entity_name``.
  * Legal posture: only the recorded signatory NAME + role are used; no
    home/party address is ever read or stored.

Idempotent: persons upsert on their unique key; candidates upsert on
``(person_id, portfolio_ids)``. Reruns over unchanged data leave the candidate
set unchanged (counts stable).
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field

import psycopg

from common.settings import Settings
from etl.acris_enrichment.sql import (
    BEST_PERSON_MATCH_SQL,
    ENTITY_MATCH_SQL,
    INSERT_ENTITY_SQL,
    INSERT_PERSON_SQL,
    OWNER_TYPES,
    PORTFOLIO_BBL_SQL,
    SIGNATORIES_SQL,
    UPSERT_CANDIDATE_SQL,
)

logger = logging.getLogger("etl.acris_enrichment.run")

# Trigram similarity threshold for resolving a HUMAN-looking signatory name to
# an existing app.person. Set high (full names, instrument-of-record spelling):
# 0.9 keeps "JOHN A SMITH" / "JOHN SMITH" style matches together while refusing
# unrelated names. Documented in 5.a-handoff.md. Tunable via the constructor.
PERSON_SIMILARITY_THRESHOLD = 0.9


@dataclass
class Stats:
    """Run counters reported in the log + returned to the caller."""

    portfolio_bbls: int = 0
    signatories: int = 0
    signatories_missing_fact: int = 0
    persons_matched: int = 0
    persons_created: int = 0
    entities_routed: int = 0
    candidates: int = 0
    candidates_inserted: int = 0
    candidates_updated: int = 0
    elapsed_seconds: int = 0

    def as_dict(self) -> dict[str, int]:
        return {k: int(v) for k, v in self.__dict__.items()}


@dataclass
class _PersonAccum:
    """Per-resolved-person accumulator across the BBLs they sign on."""

    portfolios: set[int] = field(default_factory=set)
    evidence: list[dict] = field(default_factory=list)


class Enrichment:
    """Stateful enrichment pass over one connection."""

    def __init__(self, threshold: float = PERSON_SIMILARITY_THRESHOLD) -> None:
        self.threshold = threshold
        self.stats = Stats()
        # Cache resolved (norm_name -> person_id) within a run so the same
        # signatory name is resolved (and counted) exactly once.
        self._person_cache: dict[str, int] = {}

    # --- name resolution ------------------------------------------------

    def _is_entity(self, cur: psycopg.Cursor, name: str) -> tuple[bool, str, str]:
        """Return (is_entity, normalized_name, entity_normalized_name).

        ENTITY when ``app.normalize_entity_name`` stripped a designator, i.e.
        the entity-normalized form differs from the plain normalized form.
        """
        cur.execute(
            "SELECT app.normalize_name(%(n)s), app.normalize_entity_name(%(n)s)",
            {"n": name},
        )
        norm, ent = cur.fetchone()
        is_entity = norm is not None and ent is not None and ent != norm
        return is_entity, norm, ent

    def _resolve_entity(self, cur: psycopg.Cursor, ent_norm: str) -> None:
        """Route an entity name to app.entity (resolution only — no merge)."""
        self.stats.entities_routed += 1
        cur.execute(ENTITY_MATCH_SQL, {"norm_entity": ent_norm})
        if cur.fetchone() is None:
            # No app.entity ingest exists yet, so seed the entity roster from
            # the instruments themselves (idempotent on the unique key).
            cur.execute(INSERT_ENTITY_SQL, {"norm": ent_norm})
        # Whether or not an entity row exists, entities never seed person-based
        # merge candidates (the spec's person-signatory rule). We resolve for
        # bookkeeping/provenance symmetry and stop here.

    def _resolve_person(
        self, cur: psycopg.Cursor, norm: str, display: str
    ) -> int:
        """Trigram-match the human name to app.person, else create. Cached."""
        if norm in self._person_cache:
            return self._person_cache[norm]

        cur.execute(
            BEST_PERSON_MATCH_SQL, {"name": norm, "threshold": self.threshold}
        )
        row = cur.fetchone()
        if row is not None:
            person_id = int(row[0])
            self.stats.persons_matched += 1
        else:
            cur.execute(INSERT_PERSON_SQL, {"norm": norm, "display": display})
            person_id = int(cur.fetchone()[0])
            self.stats.persons_created += 1

        self._person_cache[norm] = person_id
        return person_id

    # --- main pass ------------------------------------------------------

    def run(self, conn: psycopg.Connection) -> Stats:
        t0 = time.monotonic()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT set_config('pg_trgm.similarity_threshold', %s, false)",
                (str(self.threshold),),
            )

            # (portfolio_id, bbl) footprint -> a temp table the signatory query
            # reads. Materialized once; the SIGNATORIES_SQL distinct-bbl scan
            # then drives the per-BBL ACRIS lookups.
            cur.execute("DROP TABLE IF EXISTS app_enrich_portfolio_bbl")
            cur.execute(
                f"CREATE TEMP TABLE app_enrich_portfolio_bbl AS {PORTFOLIO_BBL_SQL}",
                {"owner_types": list(OWNER_TYPES)},
            )
            cur.execute("CREATE INDEX ON app_enrich_portfolio_bbl (bbl)")
            cur.execute("ANALYZE app_enrich_portfolio_bbl")
            cur.execute("SELECT count(*) FROM app_enrich_portfolio_bbl")
            self.stats.portfolio_bbls = int(cur.fetchone()[0])

            # bbl -> set of portfolio_ids (a BBL can sit under several).
            cur.execute(
                "SELECT bbl, portfolio_id FROM app_enrich_portfolio_bbl"
            )
            bbl_portfolios: dict[str, set[int]] = {}
            for bbl, pid in cur.fetchall():
                bbl_portfolios.setdefault(bbl, set()).add(int(pid))

            # Collect signatories (deed grantees + mortgage borrowers) +
            # fact_id. Use a second cursor for per-name resolution so the main
            # streaming cursor is undisturbed.
            self._accumulate(conn, cur, bbl_portfolios)

        # Persist candidates (>= 2 distinct portfolios) in a fresh cursor.
        with conn.cursor() as cur:
            self._write_candidates(cur)

        conn.commit()
        self.stats.elapsed_seconds = int(time.monotonic() - t0)
        self._log()
        return self.stats

    def _accumulate(
        self,
        conn: psycopg.Connection,
        sig_cur: psycopg.Cursor,
        bbl_portfolios: dict[str, set[int]],
    ) -> None:
        """Resolve every signatory and accumulate per-person portfolio sets."""
        self._accum: dict[int, _PersonAccum] = {}
        sig_cur.execute(SIGNATORIES_SQL)
        rows = sig_cur.fetchall()
        self.stats.signatories = len(rows)

        with conn.cursor() as rcur:
            for bbl, role, document_id, doc_type, name, fact_id in rows:
                if fact_id is None:
                    # No provenance fact — cannot back a candidate; skip.
                    self.stats.signatories_missing_fact += 1
                    continue

                is_entity, norm, ent = self._is_entity(rcur, name)
                if norm is None:
                    continue
                if is_entity:
                    self._resolve_entity(rcur, ent)
                    continue

                person_id = self._resolve_person(rcur, norm, name)
                acc = self._accum.setdefault(person_id, _PersonAccum())
                acc.portfolios |= bbl_portfolios.get(bbl, set())
                acc.evidence.append(
                    {
                        "bbl": bbl,
                        "portfolio_ids": sorted(bbl_portfolios.get(bbl, set())),
                        "party_role": role,
                        "document_id": document_id,
                        "doc_type": doc_type,
                        "fact_id": int(fact_id),
                    }
                )

    def _write_candidates(self, cur: psycopg.Cursor) -> None:
        """Upsert every person tying >= 2 DISTINCT portfolio_ids."""
        for person_id, acc in self._accum.items():
            if len(acc.portfolios) < 2:
                continue  # single portfolio -> not a merge suggestion
            portfolio_ids = sorted(acc.portfolios)
            evidence = sorted(
                acc.evidence, key=lambda e: (e["bbl"], e["party_role"])
            )
            cur.execute(
                UPSERT_CANDIDATE_SQL,
                {
                    "person_id": person_id,
                    "portfolio_ids": portfolio_ids,
                    "evidence": json.dumps(evidence),
                },
            )
            _id, inserted = cur.fetchone()
            self.stats.candidates += 1
            if inserted:
                self.stats.candidates_inserted += 1
            else:
                self.stats.candidates_updated += 1

    def _log(self) -> None:
        s = self.stats
        logger.info(
            "enrichment complete: %d portfolio BBLs, %d signatories "
            "(%d missing fact), persons matched=%d created=%d, "
            "entities routed=%d, candidates=%d (inserted=%d updated=%d) in %ds",
            s.portfolio_bbls, s.signatories, s.signatories_missing_fact,
            s.persons_matched, s.persons_created, s.entities_routed,
            s.candidates, s.candidates_inserted, s.candidates_updated,
            s.elapsed_seconds,
        )


def run(dsn: str | None = None, threshold: float | None = None) -> dict[str, int]:
    """Run the full enrichment pass. Returns a stats dict."""
    settings = Settings()
    dsn = dsn or settings.database_url
    enrich = Enrichment(
        threshold=threshold if threshold is not None else PERSON_SIMILARITY_THRESHOLD
    )
    with psycopg.connect(dsn) as conn:
        conn.autocommit = False
        return enrich.run(conn).as_dict()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    run()


if __name__ == "__main__":
    main()
