# etl/tax_law

Model-free graph of New York statutes: provisions from the NYS Senate Open Legislation API v3, plus deterministic cross-references between them.

```bash
# from the repo root
pip install httpx
python3 -m etl.tax_law.build_statute_graph --db out/statutes.sqlite --from-raw-dir saved_json/
NYSENATE_API_KEY=... python3 -m etl.tax_law.build_statute_graph --db out/statutes.sqlite --fetch RPT:421-a RPT:425
```

| File | Role |
| --- | --- |
| `fetch_nysenate.py` | API client: key from env, robots.txt respected, 1 request per second, SHA-256 fetch log |
| `parse_nysenate.py` | Splits a section into subdivisions and paragraphs, each with a canonical cite like `NYS-RPTL §425(2)(b)` |
| `cite.py` | Resolves reference text to a cite: exact, section, external, relative or unresolved |
| `graph.py` | Read-only queries: definitions, term uses, dangling refs, neighbourhoods, full text search |
| `schema.sql` | Public SQLite schema |

Get a free API key from legislation.nysenate.gov. Unresolved and `external` references are kept and labelled, never guessed.
