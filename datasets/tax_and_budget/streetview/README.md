# Street View images (not committed)

This directory used to hold one Google Street View photo per property in
`../lottery_pairs.json`. Those images are Google content under the Google Maps
Platform Terms of Service. They cannot be released under CC0 and are not
redistributed here. `*.jpg` in this directory is git-ignored.

To fetch them yourself with your own Google Maps Platform key (Street View
Static API enabled, about $0.007 per image, 102 images):

```bash
cd etl/tax_roll
export GOOGLE_STREETVIEW_API_KEY='your-key'
python -m pipeline.fetch_streetview   # needs data/intermediate/core_computed.parquet from stages 1-4
cp output/streetview/pair_*.jpg ../../datasets/tax_and_budget/streetview/
```

Files are named `pair_<pair_id:03d>_<a|b>.jpg`, matching `pair_id` and
`property_a` / `property_b` in `lottery_pairs.json`. Your use of the images is
governed by Google's terms, not this repository's licenses.
