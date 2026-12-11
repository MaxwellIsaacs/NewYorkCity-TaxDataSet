#!/usr/bin/env python3
"""
Fetch Google Street View Static API images for curated lottery pairs.

Reads curated_pairs.csv and core_computed.parquet, then downloads a Street View
image for each property (A and B) in every pair.

Usage:
    python -m pipeline.fetch_streetview
    # or standalone:
    python pipeline/fetch_streetview.py

Requires:
    GOOGLE_STREETVIEW_API_KEY environment variable
"""

import os
import sys
import time
from pathlib import Path

import pandas as pd
import requests

# Handle running as standalone script or as module
try:
    from pipeline import config
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from pipeline import config


STREETVIEW_API_URL = (
    "https://maps.googleapis.com/maps/api/streetview"
    "?size=600x400&location={lat},{lng}&key={api_key}"
)

# Rate limit: max 10 requests/second
REQUEST_DELAY = 0.1

# Cost per Street View Static API request
COST_PER_REQUEST = 0.007


def main():
    # --- Check API key ---
    api_key = os.environ.get("GOOGLE_STREETVIEW_API_KEY")
    if not api_key:
        print(
            "ERROR: GOOGLE_STREETVIEW_API_KEY environment variable is not set.\n"
            "Set it with:\n"
            "  export GOOGLE_STREETVIEW_API_KEY='your-api-key-here'\n"
            "Get a key at https://console.cloud.google.com/apis/credentials"
        )
        sys.exit(1)

    # --- Load curated pairs ---
    pairs_path = config.MANUAL_DIR / "curated_pairs.csv"
    if not pairs_path.exists():
        print(f"ERROR: Curated pairs file not found: {pairs_path}")
        sys.exit(1)

    pairs = pd.read_csv(pairs_path, dtype=str)
    pairs["pair_id"] = pairs["pair_id"].astype(int)
    print(f"Loaded {len(pairs)} curated pairs from {pairs_path}")

    # --- Load core_computed for lat/lng lookup ---
    core_path = config.INTERMEDIATE_DIR / "core_computed.parquet"
    if not core_path.exists():
        print(f"ERROR: core_computed.parquet not found: {core_path}")
        sys.exit(1)

    core = pd.read_parquet(core_path, columns=["bbl", "latitude", "longitude"])
    core = core.set_index("bbl")
    print(f"Loaded {len(core):,} properties from {core_path}")

    # --- Create output directory ---
    out_dir = config.STREETVIEW_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    # --- Build list of (pair_id, label, bbl, output_path) tasks ---
    tasks = []
    for _, row in pairs.iterrows():
        pair_id = row["pair_id"]
        for label, bbl_col in [("a", "bbl_a"), ("b", "bbl_b")]:
            bbl = str(row[bbl_col]).strip()
            filename = f"pair_{pair_id:03d}_{label}.jpg"
            out_path = out_dir / filename
            tasks.append((pair_id, label, bbl, out_path))

    # --- Fetch images ---
    fetched = 0
    skipped = 0
    failures = []

    for pair_id, label, bbl, out_path in tasks:
        # Skip if already exists (idempotent)
        if out_path.exists():
            skipped += 1
            continue

        # Look up coordinates
        if bbl not in core.index:
            msg = f"Pair {pair_id}{label}: BBL {bbl} not found in core_computed"
            print(f"  WARNING: {msg}")
            failures.append(msg)
            continue

        prop = core.loc[bbl]
        lat = prop["latitude"]
        lng = prop["longitude"]

        if pd.isna(lat) or pd.isna(lng):
            msg = f"Pair {pair_id}{label}: BBL {bbl} has no lat/lng"
            print(f"  WARNING: {msg}")
            failures.append(msg)
            continue

        url = STREETVIEW_API_URL.format(lat=lat, lng=lng, api_key=api_key)

        try:
            resp = requests.get(url, timeout=30)
            resp.raise_for_status()

            # Save whatever the API returns (including "no imagery" gray images)
            out_path.write_bytes(resp.content)
            fetched += 1
            print(f"  Fetched pair_{pair_id:03d}_{label}.jpg  ({lat:.6f}, {lng:.6f})")

        except requests.RequestException as e:
            msg = f"Pair {pair_id}{label}: HTTP error for BBL {bbl}: {e}"
            print(f"  WARNING: {msg}")
            failures.append(msg)

        # Rate limit
        time.sleep(REQUEST_DELAY)

    # --- Summary ---
    total_tasks = len(tasks)
    cost = fetched * COST_PER_REQUEST

    print()
    print("=" * 60)
    print("Street View Fetch Summary")
    print("=" * 60)
    print(f"  Total pairs:          {len(pairs)}")
    print(f"  Total images needed:  {total_tasks}")
    print(f"  Fetched (new):        {fetched}")
    print(f"  Skipped (existed):    {skipped}")
    print(f"  Failures:             {len(failures)}")
    print(f"  Estimated API cost:   ${cost:.2f}")
    print(f"  Output directory:     {out_dir}")
    print("=" * 60)

    if failures:
        print()
        print("Failures:")
        for f in failures:
            print(f"  - {f}")


if __name__ == "__main__":
    main()
