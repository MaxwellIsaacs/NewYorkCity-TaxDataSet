#!/usr/bin/env node
/**
 * Ingest-freshness gate — reads the freshness bookkeeping this repo ALREADY has
 * and fails loudly when the pipeline behind it is dead.
 *
 * It builds no store of its own. Two tables, both already populated:
 *
 *   app.dataset_freshness  dataset_slug, socrata_id, rows_updated_at,
 *                          view_last_modified, last_ingest_at, checked_at
 *   app.ingest_log         dataset_slug, started_at, finished_at,
 *                          rows_before, rows_after, status, error
 *
 * The dataset universe is the UNION of the slugs in those two tables, because
 * each table can omit a dataset the other knows about and both omissions are
 * themselves defects (a dataset that ingests but has no freshness row is
 * invisible to every freshness surface on the site; a freshness row with no run
 * behind it has nothing explaining where its timestamps came from).
 *
 * Checks, per dataset:
 *   freshness-row      a freshness row exists at all
 *   checked-age        checked_at is no older than --max-check-age-days
 *   ingest-lag         last_ingest_at is not behind rows_updated_at by more
 *                      than --max-ingest-lag-days
 *   last-run           the newest ingest_log run did not fail (and exists)
 *   unlogged-refresh   checked_at is not newer than the newest logged run by
 *                      more than --max-unlogged-days
 *
 * READ THIS BEFORE TRUSTING `ingest-lag`. Both columns it compares are written
 * by the same poll, in the same transaction: `rows_updated_at` is not the
 * source's live stamp, it is OUR CACHED COPY of the source's stamp as of the
 * last time we looked. So the check can only catch "we polled, saw newer rows
 * upstream, and did not load them" — it is structurally blind to "we stopped
 * polling", which is the failure this repo actually has. `checked-age` is the
 * check that catches that. The gate prints `ingest-lag`'s blindness alongside
 * its result so a green there is never mistaken for a healthy pipeline.
 *
 * A CHECK THAT CANNOT FAIL IS NOT A CHECK. `--self-test` runs every check
 * family against two synthetic row sets — one healthy, one carrying exactly one
 * defect per family — and exits non-zero unless the healthy set comes back all
 * green AND the defective set comes back red on every family. It needs no
 * database. Run it whenever you touch a threshold or a predicate.
 *
 * Usage
 *   node scripts/check-freshness.mjs [--url URL] [--as-of ISO]
 *                                    [--max-check-age-days N]
 *                                    [--max-ingest-lag-days N]
 *                                    [--max-unlogged-days N]
 *                                    [--rows FILE] [--self-test] [--json]
 *
 * The database URL comes from --url, then $FRESHNESS_DATABASE_URL, then
 * $BUILD_DATABASE_URL. There is deliberately NO default: a gate that silently
 * points at the wrong cluster reports the wrong pipeline.
 *
 * Exit codes: 0 all green · 1 one or more checks red · 2 could not read the
 * data (unreachable DB, missing table, bad arguments). 1 and 2 are distinct on
 * purpose — "the pipeline is stale" and "I could not tell" are different facts.
 */

import { readFileSync } from "node:fs";
import { argv, env, exit } from "node:process";

const DAY_MS = 86_400_000;

export const DEFAULT_THRESHOLDS = {
  /** How stale a `checked_at` may be before the poll counts as stopped. */
  maxCheckAgeDays: 2,
  /** How far `last_ingest_at` may trail `rows_updated_at`. */
  maxIngestLagDays: 2,
  /** How far `checked_at` may run ahead of the newest logged run. */
  maxUnloggedDays: 2,
};

const ms = (v) => (v == null ? null : new Date(v).getTime());
const days = (a, b) => (b - a) / DAY_MS;
/**
 * DISPLAY ONLY. Every threshold comparison below runs on the UNROUNDED day
 * count: rounding first made a 2.04d gap read as "2.0d" and slip past a 2d
 * threshold, so the gate was green on a dataset it should have failed.
 */
const round1 = (n) => Math.round(n * 10) / 10;
/**
 * YYYY-MM-DD, whatever the driver handed us. postgres.js returns `timestamptz`
 * as a Date, and `String(date)` is "Tue Jul 07 2026 …" — slicing THAT drops the
 * year, which is the one component a staleness reading cannot afford to lose
 * (`pluto`'s rows_updated_at is 2025-12-31, and "Wed Dec 31" reads as this year).
 */
const day = (v) => {
  if (v == null) return "—";
  const d = v instanceof Date ? v : new Date(v);
  return Number.isNaN(d.getTime()) ? String(v) : d.toISOString().slice(0, 10);
};

/**
 * One `app.dataset_freshness` row. Timestamps are whatever the caller has —
 * postgres.js hands back `Date`, a `--rows` fixture hands back an ISO string,
 * and both are accepted.
 *
 * @typedef {object} FreshnessRow
 * @property {string} dataset_slug
 * @property {string|null} [socrata_id]
 * @property {Date|string|null} [rows_updated_at]
 * @property {Date|string|null} [view_last_modified]
 * @property {Date|string|null} [last_ingest_at]
 * @property {Date|string|null} [checked_at]
 */

/**
 * One `app.ingest_log` row.
 *
 * @typedef {object} RunRow
 * @property {string} dataset_slug
 * @property {Date|string} started_at
 * @property {Date|string|null} [finished_at]
 * @property {string} status  'running' | 'success' | 'failure'
 * @property {string|null} [error]
 * @property {number|string|null} [rows_before]
 * @property {number|string|null} [rows_after]
 */

/**
 * @typedef {object} Thresholds
 * @property {number} [maxCheckAgeDays]
 * @property {number} [maxIngestLagDays]
 * @property {number} [maxUnloggedDays]
 */

/**
 * @typedef {object} CheckRecord
 * @property {string} slug
 * @property {string} check
 * @property {'PASS'|'FAIL'|'SKIP'} status
 * @property {string} detail
 */

/**
 * Pure evaluation. `freshness` and `runs` are plain row arrays; `runs` may hold
 * every run or just the newest per dataset — the newest `started_at` wins here
 * either way. Returns one record per (dataset, check) plus a tally.
 *
 * @param {{freshness?: FreshnessRow[], runs?: RunRow[], asOf?: string,
 *          thresholds?: Thresholds}} [input]
 * @returns {{asOf: string, thresholds: Required<Thresholds>,
 *            checks: CheckRecord[],
 *            tally: {PASS: number, FAIL: number, SKIP: number}}}
 */
export function evaluate({ freshness = [], runs = [], asOf, thresholds } = {}) {
  const t = { ...DEFAULT_THRESHOLDS, ...(thresholds ?? {}) };
  const now = ms(asOf ?? new Date().toISOString());

  const fByslug = new Map(freshness.map((r) => [r.dataset_slug, r]));
  const newestRun = new Map();
  for (const r of runs) {
    const prev = newestRun.get(r.dataset_slug);
    if (!prev || ms(r.started_at) > ms(prev.started_at)) {
      newestRun.set(r.dataset_slug, r);
    }
  }

  const slugs = [...new Set([...fByslug.keys(), ...newestRun.keys()])].sort();
  const out = [];
  const add = (slug, check, status, detail) =>
    out.push({ slug, check, status, detail });

  for (const slug of slugs) {
    const f = fByslug.get(slug);
    const run = newestRun.get(slug);

    // --- freshness-row ------------------------------------------------------
    if (!f) {
      add(
        slug,
        "freshness-row",
        "FAIL",
        "ingested (ingest_log) but absent from app.dataset_freshness — " +
          "invisible to every freshness surface on the site",
      );
    } else {
      add(slug, "freshness-row", "PASS", `socrata_id ${f.socrata_id ?? "—"}`);
    }

    // --- checked-age --------------------------------------------------------
    if (!f) {
      add(slug, "checked-age", "SKIP", "no freshness row to age");
    } else if (f.checked_at == null) {
      add(slug, "checked-age", "FAIL", "checked_at is NULL");
    } else {
      const exact = days(ms(f.checked_at), now);
      const age = round1(exact);
      const bad = exact > t.maxCheckAgeDays;
      add(
        slug,
        "checked-age",
        bad ? "FAIL" : "PASS",
        `checked_at ${day(f.checked_at)} — ${age}d old` +
          (bad ? ` (> ${t.maxCheckAgeDays}d: the poll has stopped)` : ""),
      );
    }

    // --- ingest-lag ---------------------------------------------------------
    if (!f) {
      add(slug, "ingest-lag", "SKIP", "no freshness row to compare");
    } else if (f.last_ingest_at == null) {
      add(slug, "ingest-lag", "FAIL", "last_ingest_at is NULL — never ingested");
    } else if (f.rows_updated_at == null) {
      add(slug, "ingest-lag", "SKIP", "rows_updated_at is NULL — nothing to compare");
    } else {
      const exact = days(ms(f.last_ingest_at), ms(f.rows_updated_at));
      const lag = round1(exact);
      const bad = exact > t.maxIngestLagDays;
      add(
        slug,
        "ingest-lag",
        bad ? "FAIL" : "PASS",
        `rows_updated_at ${day(f.rows_updated_at)} vs last_ingest_at ` +
          `${day(f.last_ingest_at)} — ${lag}d` +
          (bad ? ` (> ${t.maxIngestLagDays}d: newer rows upstream, not loaded)` : ""),
      );
    }

    // --- last-run -----------------------------------------------------------
    if (!run) {
      add(
        slug,
        "last-run",
        "FAIL",
        "no app.ingest_log run has ever been recorded for this dataset",
      );
    } else if (run.status === "failure") {
      add(
        slug,
        "last-run",
        "FAIL",
        `newest run ${day(run.started_at)} FAILED: ` +
          String(run.error ?? "(no error recorded)").split("\n")[0].slice(0, 160),
      );
    } else {
      add(
        slug,
        "last-run",
        "PASS",
        `newest run ${day(run.started_at)} ${run.status}` +
          (run.rows_after != null ? ` — ${run.rows_after} rows` : ""),
      );
    }

    // --- unlogged-refresh ---------------------------------------------------
    if (!f || !run || f.checked_at == null) {
      add(slug, "unlogged-refresh", "SKIP", "needs both a freshness row and a run");
    } else {
      const exact = days(ms(run.started_at), ms(f.checked_at));
      const ahead = round1(exact);
      const bad = exact > t.maxUnloggedDays;
      add(
        slug,
        "unlogged-refresh",
        bad ? "FAIL" : "PASS",
        `checked_at ${day(f.checked_at)} is ${ahead}d ahead of the newest ` +
          `logged run ${day(run.started_at)}` +
          (bad
            ? " (> " +
              t.maxUnloggedDays +
              "d: something refreshes this dataset without writing ingest_log)"
            : ""),
      );
    }
  }

  const tally = { PASS: 0, FAIL: 0, SKIP: 0 };
  for (const r of out) tally[r.status] += 1;
  return { asOf: new Date(now).toISOString(), thresholds: t, checks: out, tally };
}

// ---------------------------------------------------------------------------
// Self-test: every family proved red AND green, with no database.
// ---------------------------------------------------------------------------

const AS_OF = "2026-01-10T00:00:00Z";

/** All five families green. */
const HEALTHY = {
  freshness: [
    {
      dataset_slug: "good",
      socrata_id: "aaaa-bbbb",
      rows_updated_at: "2026-01-09T00:00:00Z",
      view_last_modified: "2026-01-09T00:00:00Z",
      last_ingest_at: "2026-01-09T06:00:00Z",
      checked_at: "2026-01-09T06:00:00Z",
    },
  ],
  runs: [
    {
      dataset_slug: "good",
      started_at: "2026-01-09T05:00:00Z",
      status: "success",
      rows_after: 10,
      error: null,
    },
  ],
};

/** One dataset per family, each tripping exactly that family. */
const DEFECTIVE = {
  freshness: [
    // checked-age: polled 60 days ago.
    {
      dataset_slug: "stale-poll",
      socrata_id: "cccc-dddd",
      rows_updated_at: "2025-11-11T00:00:00Z",
      last_ingest_at: "2025-11-11T06:00:00Z",
      checked_at: "2025-11-11T06:00:00Z",
    },
    // ingest-lag: polled today, saw rows 30 days newer than our load.
    {
      dataset_slug: "behind-source",
      socrata_id: "eeee-ffff",
      rows_updated_at: "2026-01-09T00:00:00Z",
      last_ingest_at: "2025-12-01T00:00:00Z",
      checked_at: "2026-01-09T12:00:00Z",
    },
    // unlogged-refresh: freshness bumped today, newest logged run 90 days ago.
    {
      dataset_slug: "unlogged",
      socrata_id: "gggg-hhhh",
      rows_updated_at: "2026-01-09T00:00:00Z",
      last_ingest_at: "2026-01-09T12:00:00Z",
      checked_at: "2026-01-09T12:00:00Z",
    },
    // last-run: newest run failed.
    {
      dataset_slug: "failed-run",
      socrata_id: "iiii-jjjj",
      rows_updated_at: "2026-01-09T00:00:00Z",
      last_ingest_at: "2026-01-09T12:00:00Z",
      checked_at: "2026-01-09T12:00:00Z",
    },
  ],
  runs: [
    { dataset_slug: "stale-poll", started_at: "2025-11-11T05:00:00Z", status: "success" },
    { dataset_slug: "behind-source", started_at: "2026-01-09T05:00:00Z", status: "success" },
    { dataset_slug: "unlogged", started_at: "2025-10-11T05:00:00Z", status: "success" },
    {
      dataset_slug: "failed-run",
      started_at: "2026-01-09T05:00:00Z",
      status: "failure",
      error: 'DiskFull: could not write to file "base/pgsql_tmp/x"',
    },
    // freshness-row: logged a run, never got a freshness row.
    { dataset_slug: "no-freshness-row", started_at: "2026-01-09T05:00:00Z", status: "success" },
  ],
};

const FAMILIES = [
  "freshness-row",
  "checked-age",
  "ingest-lag",
  "last-run",
  "unlogged-refresh",
];

/**
 * Returns a list of self-test failures; empty means the gate can move.
 * @returns {string[]}
 */
export function selfTest() {
  const problems = [];

  const green = evaluate({ ...HEALTHY, asOf: AS_OF });
  if (green.tally.FAIL !== 0) {
    problems.push(
      `healthy fixture produced ${green.tally.FAIL} FAIL(s): ` +
        green.checks.filter((c) => c.status === "FAIL").map((c) => `${c.slug}/${c.check}`).join(", "),
    );
  }
  for (const fam of FAMILIES) {
    if (!green.checks.some((c) => c.check === fam && c.status === "PASS")) {
      problems.push(`healthy fixture never reached PASS on ${fam}`);
    }
  }

  const red = evaluate({ ...DEFECTIVE, asOf: AS_OF });
  for (const fam of FAMILIES) {
    if (!red.checks.some((c) => c.check === fam && c.status === "FAIL")) {
      problems.push(`defective fixture never reached FAIL on ${fam}`);
    }
  }
  return problems;
}

// ---------------------------------------------------------------------------
// CLI
// ---------------------------------------------------------------------------

function parseArgs(args) {
  const o = { thresholds: {} };
  for (let i = 0; i < args.length; i += 1) {
    const a = args[i];
    const next = () => {
      const v = args[i + 1];
      if (v == null) throw new Error(`${a} needs a value`);
      i += 1;
      return v;
    };
    if (a === "--self-test") o.selfTestOnly = true;
    else if (a === "--json") o.json = true;
    else if (a === "--url") o.url = next();
    else if (a === "--rows") o.rows = next();
    else if (a === "--as-of") o.asOf = next();
    else if (a === "--max-check-age-days") o.thresholds.maxCheckAgeDays = Number(next());
    else if (a === "--max-ingest-lag-days") o.thresholds.maxIngestLagDays = Number(next());
    else if (a === "--max-unlogged-days") o.thresholds.maxUnloggedDays = Number(next());
    else throw new Error(`unknown argument ${a}`);
  }
  return o;
}

async function readFromDb(url) {
  const { default: postgres } = await import("postgres");
  const sql = postgres(url, { onnotice: () => {}, max: 2 });
  try {
    const freshness = await sql`
      SELECT dataset_slug, socrata_id, rows_updated_at, view_last_modified,
             last_ingest_at, checked_at
      FROM app.dataset_freshness
    `;
    // Newest run per dataset. DISTINCT ON keeps the gate's input small without
    // moving the "newest wins" rule out of evaluate().
    const runs = await sql`
      SELECT DISTINCT ON (dataset_slug)
             dataset_slug, started_at, finished_at, rows_before, rows_after,
             status, error
      FROM app.ingest_log
      ORDER BY dataset_slug, started_at DESC
    `;
    return {
      freshness: freshness.map((r) => ({ ...r })),
      runs: runs.map((r) => ({ ...r })),
    };
  } finally {
    await sql.end({ timeout: 5 });
  }
}

function report(result) {
  const { checks, tally, thresholds, asOf } = result;
  const w = Math.max(...checks.map((c) => c.slug.length), 7);
  let current = null;
  const lines = [];
  for (const c of checks) {
    if (c.slug !== current) {
      current = c.slug;
      lines.push("");
    }
    lines.push(
      `  ${c.status.padEnd(4)}  ${c.slug.padEnd(w)}  ${c.check.padEnd(16)}  ${c.detail}`,
    );
  }
  const header = [
    "ingest-freshness gate",
    `  as of ${asOf}`,
    `  thresholds  check-age ${thresholds.maxCheckAgeDays}d · ` +
      `ingest-lag ${thresholds.maxIngestLagDays}d · ` +
      `unlogged ${thresholds.maxUnloggedDays}d`,
  ];
  const byFamily = {};
  for (const c of checks) {
    byFamily[c.check] ??= { PASS: 0, FAIL: 0, SKIP: 0 };
    byFamily[c.check][c.status] += 1;
  }
  const famLines = Object.entries(byFamily).map(
    ([fam, t]) => `  ${fam.padEnd(16)} ${t.FAIL} fail · ${t.PASS} pass · ${t.SKIP} skip`,
  );
  return [
    ...header,
    ...lines,
    "",
    "by check family",
    ...famLines,
    "",
    "  NOTE  `ingest-lag` compares two columns written by the SAME poll, so a",
    "        green there means only 'the last time we looked we were level with",
    "        what we saw'. It cannot see a poll that stopped — that is",
    "        `checked-age`'s job. Never read a green ingest-lag as a live pipeline.",
    "",
    `${tally.FAIL === 0 ? "GREEN" : "RED"}  ${tally.FAIL} failed · ${tally.PASS} passed · ${tally.SKIP} skipped`,
  ].join("\n");
}

async function main() {
  let opts;
  try {
    opts = parseArgs(argv.slice(2));
  } catch (e) {
    console.error(`check-freshness: ${e.message}`);
    return 2;
  }

  const problems = selfTest();
  if (problems.length > 0) {
    console.error("check-freshness: SELF-TEST FAILED — the gate cannot be trusted:");
    for (const p of problems) console.error(`  - ${p}`);
    return 2;
  }
  if (opts.selfTestOnly) {
    console.log(
      "check-freshness self-test: all 5 check families proved both green " +
        "(healthy fixture) and red (defective fixture).",
    );
    return 0;
  }

  let input;
  if (opts.rows) {
    try {
      input = JSON.parse(readFileSync(opts.rows, "utf-8"));
    } catch (e) {
      console.error(`check-freshness: could not read --rows ${opts.rows}: ${e.message}`);
      return 2;
    }
  } else {
    const url = opts.url ?? env.FRESHNESS_DATABASE_URL ?? env.BUILD_DATABASE_URL;
    if (!url) {
      console.error(
        "check-freshness: no database URL. Pass --url, or set " +
          "FRESHNESS_DATABASE_URL / BUILD_DATABASE_URL. There is no default on " +
          "purpose — a gate pointed at the wrong cluster audits the wrong pipeline.",
      );
      return 2;
    }
    try {
      input = await readFromDb(url);
    } catch (e) {
      console.error(`check-freshness: could not read the freshness tables: ${e.message}`);
      return 2;
    }
  }

  const result = evaluate({
    freshness: input.freshness ?? [],
    runs: input.runs ?? [],
    asOf: opts.asOf,
    thresholds: opts.thresholds,
  });
  console.log(opts.json ? JSON.stringify(result, null, 2) : report(result));
  return result.tally.FAIL === 0 ? 0 : 1;
}

// Run only as a CLI; `import`ing this file (tests) must have no side effects.
if (import.meta.url === `file://${argv[1]}`) {
  exit(await main());
}
