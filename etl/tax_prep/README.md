# etl/tax_prep

Tooling behind letspaytaxes.nyc: find free tax prep sites and match a taxpayer to local aid. No intake data is stored; everything runs in memory.

```bash
python3 fetch_dcwp_vita_sites.py --out-dir ../../datasets/tax_prep_and_aid   # Socrata 5kqf-fg3n
python3 resource_matcher.py --demo                                           # synthetic profile
python3 resource_matcher.py --form intake.json
```

- `fetch_dcwp_vita_sites.py`: standard library only, retries 5xx, `--from-file` for offline use. The upstream rows date from the 2019 filing season, so confirm hours and status with each provider.
- `resource_matcher.py`: Python port of the TypeScript matcher. Hard filters first (undocumented taxpayers only see resources that serve them, age bounds, English proficiency), then weighted signals for language, borough, dependents, veteran status and disability.
- `datasets/tax_prep_and_aid/resources.json`: 58 curated organizations tagged against 13614-C fields.

The 377-field AcroForm mapping for the IRS Form 13614-C PDF lives in the letspaytaxes app and is not copied here yet.
