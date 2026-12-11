#!/usr/bin/env node
/**
 * Stamp `our_snapshot_date` into the methodology frontmatter from the database.
 *
 * The one thing a reader of a methodology page actually needs is THE DATE OUR
 * COPY WAS TAKEN, and that date is not something a human should type: it lives
 * in `app.dataset_freshness.last_ingest_at` and it moves whenever the pipeline
 * runs. So this script writes it, and `--check` fails when a committed stamp has
 * drifted from the database. Nobody hand-authors `our_snapshot_date`.
 *
 * It also prints COVERAGE, which is the half a stamp alone would hide: every
 * methodology file that names a Socrata dataset but has no freshness row at all.
 * A file in that list is making a claim about data the freshness bookkeeping has
 * never heard of — the page cannot show a snapshot date because there is nothing
 * to show, and that is a defect about the pipeline, not about the markdown.
 *
 * TIMEZONE. `last_ingest_at` is a `timestamptz`; the date is rendered in
 * **America/New_York**, not UTC. An ingest that finishes at 21:00 Eastern is
 * 01:00 UTC the NEXT day, and stamping tomorrow's date on a NYC civic-data page
 * is a small lie that only shows up on evening runs.
 *
 * Usage
 *   node scripts/stamp-methodology-freshness.mjs [--url URL] [--check] [--quiet]
 *
 * URL resolution matches scripts/check-freshness.mjs: --url, then
 * $FRESHNESS_DATABASE_URL, then $BUILD_DATABASE_URL. No default.
 *
 * Exit codes: 0 fine (or wrote the stamps) · 1 `--check` found drift ·
 * 2 could not read the database or the content files.
 */

import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { argv, env, exit } from "node:process";
import { fileURLToPath } from "node:url";

const CONTENT_DIR = fileURLToPath(
  new URL("../src/content/methodology/", import.meta.url),
);

const NY_DATE = new Intl.DateTimeFormat("en-CA", {
  timeZone: "America/New_York",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

/** YYYY-MM-DD in New York, from a Date or an ISO string. */
export function nyDate(v) {
  const d = v instanceof Date ? v : new Date(v);
  if (Number.isNaN(d.getTime())) return null;
  return NY_DATE.format(d);
}

/**
 * Split a markdown file into [frontmatterLines, rest]. Deliberately line-based
 * and dumb: these files are hand-written frontmatter with one `key: value` per
 * line plus `caveats:` list items, and a YAML round-trip would reformat the
 * whole corpus for the sake of one field.
 */
function splitFrontmatter(text) {
  const lines = text.split("\n");
  if (lines[0] !== "---") return null;
  const end = lines.indexOf("---", 1);
  if (end === -1) return null;
  return { head: lines.slice(1, end), rest: lines.slice(end + 1) };
}

function readTopLevel(head, key) {
  const re = new RegExp(`^${key}:\\s*(.*)$`);
  for (const line of head) {
    const m = line.match(re);
    if (m) return m[1].trim().replace(/^["']|["']$/g, "");
  }
  return null;
}

/**
 * Set a top-level scalar key in the frontmatter lines, in place if present.
 * A new key is inserted after `anchor` (or appended before any list key) so the
 * identity block stays together rather than landing after the caveats list.
 */
function setTopLevel(head, key, value, anchor) {
  const line = `${key}: "${value}"`;
  const idx = head.findIndex((l) => new RegExp(`^${key}:`).test(l));
  if (idx !== -1) {
    const changed = head[idx] !== line;
    head[idx] = line;
    return changed;
  }
  const at = anchor ? head.findIndex((l) => new RegExp(`^${anchor}:`).test(l)) : -1;
  if (at !== -1) head.splice(at + 1, 0, line);
  else {
    // Before the first block/list key (a line whose value is empty), else end.
    const block = head.findIndex((l) => /^[A-Za-z_][\w]*:\s*$/.test(l));
    if (block !== -1) head.splice(block, 0, line);
    else head.push(line);
  }
  return true;
}

async function readFreshness(url) {
  const { default: postgres } = await import("postgres");
  const sql = postgres(url, { onnotice: () => {}, max: 2 });
  try {
    const rows = await sql`
      SELECT dataset_slug, last_ingest_at
      FROM app.dataset_freshness
    `;
    return new Map(rows.map((r) => [r.dataset_slug, r.last_ingest_at]));
  } finally {
    await sql.end({ timeout: 5 });
  }
}

async function main() {
  const args = argv.slice(2);
  let url = null;
  let check = false;
  let quiet = false;
  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === "--check") check = true;
    else if (args[i] === "--quiet") quiet = true;
    else if (args[i] === "--url") url = args[++i];
    else {
      console.error(`stamp-methodology-freshness: unknown argument ${args[i]}`);
      return 2;
    }
  }
  url ??= env.FRESHNESS_DATABASE_URL ?? env.BUILD_DATABASE_URL ?? null;
  if (!url) {
    console.error(
      "stamp-methodology-freshness: no database URL. Pass --url, or set " +
        "FRESHNESS_DATABASE_URL / BUILD_DATABASE_URL.",
    );
    return 2;
  }

  let freshness;
  try {
    freshness = await readFreshness(url);
  } catch (e) {
    console.error(`stamp-methodology-freshness: could not read app.dataset_freshness: ${e.message}`);
    return 2;
  }

  const files = readdirSync(CONTENT_DIR).filter((f) => /\.mdx?$/.test(f)).sort();
  const wrote = [];
  const drift = [];
  const uncovered = [];
  const capstones = [];

  for (const file of files) {
    const path = CONTENT_DIR + file;
    const text = readFileSync(path, "utf-8");
    const fm = splitFrontmatter(text);
    if (!fm) {
      console.error(`stamp-methodology-freshness: ${file} has no frontmatter block`);
      return 2;
    }
    const slug = readTopLevel(fm.head, "slug") ?? file.replace(/\.mdx?$/, "");
    // A dataset file is one that makes a claim about a source. socrata_id /
    // nycdb_table alone is NOT enough: `cfb_donations` declares neither (CFB is
    // not a Socrata dataset) yet states both cadences, so keying on the ids
    // filed it as a cap-stone and dropped it out of the coverage report. The
    // cadence fields are the real tell — a cap-stone declares no cadence at all.
    const isDataset =
      readTopLevel(fm.head, "socrata_id") !== null ||
      readTopLevel(fm.head, "nycdb_table") !== null ||
      readTopLevel(fm.head, "official_refresh_cadence") !== null ||
      readTopLevel(fm.head, "our_refresh_cadence") !== null ||
      freshness.has(slug);
    if (!isDataset) {
      capstones.push(file);
      continue;
    }

    const ingest = freshness.get(slug);
    if (ingest == null) {
      uncovered.push({ file, slug });
      continue;
    }
    const want = nyDate(ingest);
    const have = readTopLevel(fm.head, "our_snapshot_date");
    if (have === want) continue;
    if (check) {
      drift.push({ file, have, want });
      continue;
    }
    setTopLevel(fm.head, "our_snapshot_date", want, "our_refresh_cadence");
    writeFileSync(path, ["---", ...fm.head, "---", ...fm.rest].join("\n"));
    wrote.push({ file, have, want });
  }

  if (!quiet) {
    const n = files.length;
    console.log(
      `methodology/: ${n} files — ${capstones.length} cap-stone (no dataset), ` +
        `${n - capstones.length} dataset`,
    );
    console.log(`app.dataset_freshness: ${freshness.size} rows`);
    if (wrote.length > 0) {
      console.log(`\nstamped our_snapshot_date on ${wrote.length}:`);
      for (const w of wrote) console.log(`  ${w.file.padEnd(32)} ${w.have ?? "(none)"} -> ${w.want}`);
    }
    if (uncovered.length > 0) {
      console.log(
        `\nNO FRESHNESS ROW — ${uncovered.length} dataset file(s) cannot carry a ` +
          `snapshot date because app.dataset_freshness has never heard of them:`,
      );
      for (const u of uncovered) console.log(`  ${u.file.padEnd(32)} slug ${u.slug}`);
    }
    if (check) {
      console.log(
        drift.length === 0
          ? "\n--check: every committed our_snapshot_date matches the database."
          : `\n--check: ${drift.length} stamp(s) have drifted from the database:`,
      );
      for (const d of drift) console.log(`  ${d.file.padEnd(32)} committed ${d.have ?? "(none)"}, db says ${d.want}`);
    }
  }

  return check && drift.length > 0 ? 1 : 0;
}

if (import.meta.url === `file://${argv[1]}`) {
  exit(await main());
}
