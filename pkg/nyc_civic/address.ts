/**
 * Address normalization (search v2, P0). Used on BOTH sides of the match:
 * `normalizeAddress()` for the user's query and the JS index builder, and
 * `normSqlExpr()` for the equivalent expression over a DB column, so a stored
 * "221 MC DONALD AVENUE" and a typed "221 mcdonald ave" collapse to one key.
 *
 * We ABBREVIATE (STREET->ST, AVENUE->AVE, EAST->E) rather than expand, so we
 * never turn "ST NICHOLAS" (Saint) into "STREET NICHOLAS". Matching is word-
 * boundary anchored, so "bridge st" no longer hits "BAINBRIDGE STREET".
 *
 * The two implementations MUST stay in lockstep — same map, same order.
 */

// [whole-word, replacement], applied in order.
const WORD_MAP: ReadonlyArray<readonly [string, string]> = [
  ["STREET", "ST"], ["AVENUE", "AVE"], ["AV", "AVE"], ["BOULEVARD", "BLVD"],
  ["PLACE", "PL"], ["ROAD", "RD"], ["DRIVE", "DR"], ["LANE", "LN"],
  ["COURT", "CT"], ["PARKWAY", "PKWY"], ["TERRACE", "TER"], ["HIGHWAY", "HWY"],
  ["EAST", "E"], ["WEST", "W"], ["NORTH", "N"], ["SOUTH", "S"], ["SAINT", "ST"],
  // Spelled ordinals: HPD files "202 EIGHTH STREET" where renters type "8th".
  ["FIRST", "1"], ["SECOND", "2"], ["THIRD", "3"], ["FOURTH", "4"], ["FIFTH", "5"],
  ["SIXTH", "6"], ["SEVENTH", "7"], ["EIGHTH", "8"], ["NINTH", "9"], ["TENTH", "10"],
  ["ELEVENTH", "11"], ["TWELFTH", "12"], ["THIRTEENTH", "13"], ["FOURTEENTH", "14"],
  ["FIFTEENTH", "15"], ["SIXTEENTH", "16"], ["SEVENTEENTH", "17"], ["EIGHTEENTH", "18"],
  ["NINETEENTH", "19"], ["TWENTIETH", "20"],
];

/** Canonical uppercase address key. */
export function normalizeAddress(raw: string): string {
  let s = (raw || "").toUpperCase().replace(/[^A-Z0-9]+/g, " ").replace(/\s+/g, " ").trim();
  s = s.replace(/\b(\d+)(ST|ND|RD|TH)\b/g, "$1"); // ordinals: 13TH -> 13
  for (const [a, b] of WORD_MAP) s = s.replace(new RegExp("\\b" + a + "\\b", "g"), b);
  s = s.replace(/\bMC ([A-Z])/g, "MC$1"); // MC DONALD -> MCDONALD
  return s.replace(/\s+/g, " ").trim();
}

/**
 * SQL scalar expression that normalizes `col` the same way. Safe to inline in a
 * query (contains no user input). Postgres `\y` = word boundary.
 *
 * WORD_MAP is applied as ONE per-token jsonb lookup, not one regexp_replace per
 * entry: Postgres caches only 32 compiled regexes per backend, and past that
 * every row recompiles every pattern (address_index went from 30s to 10+ min).
 * Same result as the sequential JS replace, since no replacement is itself a key.
 */
export function normSqlExpr(col: string): string {
  let e = `regexp_replace(regexp_replace(upper(${col}),'[^A-Z0-9]+',' ','g'),'\\s+',' ','g')`;
  e = `regexp_replace(${e},'\\y([0-9]+)(ST|ND|RD|TH)\\y','\\1','g')`; // ordinals
  const map = JSON.stringify(Object.fromEntries(WORD_MAP));
  e = `array_to_string(ARRAY(SELECT coalesce('${map}'::jsonb->>w, w) FROM unnest(string_to_array(${e},' ')) WITH ORDINALITY AS t(w, i) ORDER BY i),' ')`;
  e = `regexp_replace(${e},'\\yMC ([A-Z])','MC\\1','g')`;
  return `btrim(regexp_replace(${e},'\\s+',' ','g'))`;
}
