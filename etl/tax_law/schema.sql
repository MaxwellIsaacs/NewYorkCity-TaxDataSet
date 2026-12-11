-- Public SQLite schema for the model-free NY statutory provision & cross-reference graph.
-- Excludes private LLM run/finding/review tables by design.

CREATE TABLE IF NOT EXISTS meta(
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS provision(
  id INTEGER PRIMARY KEY,
  cite TEXT UNIQUE NOT NULL,
  source TEXT NOT NULL,                -- nysenate | amlegal | rcny
  parent_id INTEGER REFERENCES provision(id),
  wave INTEGER DEFAULT 1,
  priority REAL DEFAULT 0,
  centrality REAL DEFAULT 0,
  heading TEXT,
  text TEXT NOT NULL,
  text_norm TEXT NOT NULL,
  source_url TEXT,
  source_version TEXT,
  retrieved_at TEXT,
  raw_sha256 TEXT,
  tokens INTEGER,
  status TEXT NOT NULL DEFAULT 'unread'  -- container | unread | read | stale | repealed
);
CREATE INDEX IF NOT EXISTS provision_status ON provision(status, priority DESC, id);

CREATE TABLE IF NOT EXISTS provision_version(
  id INTEGER PRIMARY KEY,
  provision_id INTEGER REFERENCES provision(id),
  text_sha256 TEXT,
  text TEXT,
  retrieved_at TEXT
);

CREATE TABLE IF NOT EXISTS provision_note(
  provision_id INTEGER REFERENCES provision(id),
  kind TEXT,
  text TEXT
);

CREATE TABLE IF NOT EXISTS term(
  id INTEGER PRIMARY KEY,
  label TEXT,
  norm_label TEXT UNIQUE,
  canonical_id INTEGER REFERENCES term(id)
);

CREATE TABLE IF NOT EXISTS term_alias(
  alias TEXT PRIMARY KEY,
  term_id INTEGER REFERENCES term(id),
  state TEXT DEFAULT 'proposed'
);

CREATE TABLE IF NOT EXISTS definition(
  id INTEGER PRIMARY KEY,
  term_id INTEGER REFERENCES term(id),
  provision_id INTEGER REFERENCES provision(id),
  quote TEXT,
  scope TEXT,
  verified INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS term_use(
  id INTEGER PRIMARY KEY,
  term_id INTEGER REFERENCES term(id),
  provision_id INTEGER REFERENCES provision(id),
  quote TEXT,
  verified INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS exemption(
  id INTEGER PRIMARY KEY,
  provision_id INTEGER REFERENCES provision(id),
  name TEXT,
  beneficiary TEXT,
  conditions_json TEXT,
  quote TEXT,
  verified INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS threshold(
  id INTEGER PRIMARY KEY,
  provision_id INTEGER REFERENCES provision(id),
  name TEXT,
  kind TEXT,
  value_num REAL,
  unit TEXT,
  comparator TEXT,
  quote TEXT,
  verified INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS xref(
  id INTEGER PRIMARY KEY,
  from_provision_id INTEGER REFERENCES provision(id),
  to_cite TEXT,
  to_provision_id INTEGER REFERENCES provision(id),
  kind TEXT,
  quote TEXT,
  verified INTEGER DEFAULT 1,
  resolution TEXT                      -- exact | section | external | relative | unresolved
);

CREATE TABLE IF NOT EXISTS interaction(
  id INTEGER PRIMARY KEY,
  a_provision_id INTEGER,
  b_provision_id INTEGER,
  relation TEXT,
  note TEXT,
  quote_a TEXT,
  quote_b TEXT,
  created_run_id INTEGER
);

CREATE TABLE IF NOT EXISTS claim(
  id INTEGER PRIMARY KEY,
  provision_id INTEGER REFERENCES provision(id),
  kind TEXT,
  kind_raw TEXT,
  statement TEXT,
  quote TEXT,
  run_id INTEGER,
  verified INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS change(
  id INTEGER PRIMARY KEY,
  provision_id INTEGER,
  kind TEXT,
  detected_at TEXT,
  old_sha TEXT,
  new_sha TEXT
);

CREATE TABLE IF NOT EXISTS fetch_log(
  url TEXT PRIMARY KEY,
  etag TEXT,
  sha256 TEXT,
  fetched_at TEXT,
  status INTEGER
);

CREATE TABLE IF NOT EXISTS watchlist(
  cite_prefix TEXT PRIMARY KEY,
  app TEXT,
  weight REAL DEFAULT 10,
  note TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS provision_fts USING fts5(
  cite,
  heading,
  text_norm,
  content='provision',
  content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS provision_ai AFTER INSERT ON provision BEGIN
  INSERT INTO provision_fts(rowid, cite, heading, text_norm)
  VALUES (new.id, new.cite, new.heading, new.text_norm);
END;

CREATE TRIGGER IF NOT EXISTS provision_ad AFTER DELETE ON provision BEGIN
  INSERT INTO provision_fts(provision_fts, rowid, cite, heading, text_norm)
  VALUES ('delete', old.id, old.cite, old.heading, old.text_norm);
END;

CREATE TRIGGER IF NOT EXISTS provision_au AFTER UPDATE OF text_norm, heading, cite ON provision BEGIN
  INSERT INTO provision_fts(provision_fts, rowid, cite, heading, text_norm)
  VALUES ('delete', old.id, old.cite, old.heading, old.text_norm);
  INSERT INTO provision_fts(rowid, cite, heading, text_norm)
  VALUES (new.id, new.cite, new.heading, new.text_norm);
END;
