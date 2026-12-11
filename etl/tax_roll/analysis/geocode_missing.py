"""Geocode properties missing lat/lng via the free Census batch geocoder.

Reads core_joined.parquet, finds rows with an address but no coordinates,
submits them in 10K-row batches to geocoding.geo.census.gov (geographies
endpoint, so we get the 2020 census tract for free), and appends results to
data/raw/geocode_cache/geocode_cache.parquet. Stage 3 consumes the cache on
the next run. Safe to re-run: already-cached BBLs are skipped.

Run inside the dev shell:
    nix develop --command .venv/bin/python analysis/geocode_missing.py [--limit N]
"""
import argparse
import io
import sys
import time
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).parent.parent))
from pipeline import config  # noqa: E402

GEOCODER_URL = "https://geocoding.geo.census.gov/geocoder/geographies/addressbatch"
BATCH_SIZE = 10_000
CACHE_DIR = config.RAW_DIR / "geocode_cache"
CACHE_PATH = CACHE_DIR / "geocode_cache.parquet"

BORO_CITY = {1: "New York", 2: "Bronx", 3: "Brooklyn", 4: "Queens", 5: "Staten Island"}


def load_cache() -> pd.DataFrame:
    if CACHE_PATH.exists():
        return pd.read_parquet(CACHE_PATH)
    return pd.DataFrame(columns=["bbl", "latitude", "longitude", "geoid"])


def submit_batch(batch: pd.DataFrame) -> pd.DataFrame:
    """Submit one CSV batch; return bbl, latitude, longitude, geoid rows."""
    buf = io.StringIO()
    for _, r in batch.iterrows():
        # format: id, street, city, state, zip
        street = str(r["full_address"]).replace(",", " ")
        city = BORO_CITY.get(int(r["borough"]), "New York")
        zipc = str(r["zip"] or "")
        buf.write(f'{r["bbl"]},"{street}","{city}",NY,{zipc}\n')

    resp = requests.post(
        GEOCODER_URL,
        files={"addressFile": ("batch.csv", buf.getvalue())},
        data={"benchmark": "Public_AR_Current", "vintage": "Census2020_Current"},
        timeout=600,
    )
    resp.raise_for_status()

    cols = ["bbl", "input_addr", "match", "matchtype", "matched_addr",
            "lnglat", "tigerline", "side", "state_fp", "county_fp",
            "tract", "block"]
    out = pd.read_csv(
        io.StringIO(resp.text), names=cols, dtype=str,
        engine="python", on_bad_lines="skip",
    )
    out = out[out["match"].str.strip() == "Match"].copy()
    if len(out) == 0:
        return pd.DataFrame(columns=["bbl", "latitude", "longitude", "geoid"])

    lnglat = out["lnglat"].str.split(",", expand=True)
    out["longitude"] = pd.to_numeric(lnglat[0], errors="coerce")
    out["latitude"] = pd.to_numeric(lnglat[1], errors="coerce")
    out["geoid"] = (
        out["state_fp"].str.strip().str.zfill(2)
        + out["county_fp"].str.strip().str.zfill(3)
        + out["tract"].str.strip().str.zfill(6)
    )
    out["bbl"] = out["bbl"].str.strip()
    return out[["bbl", "latitude", "longitude", "geoid"]]


SINGLE_URL = "https://geocoding.geo.census.gov/geocoder/geographies/onelineaddress"


def geocode_single(row) -> dict | None:
    """Geocode one address via the onelineaddress endpoint (fallback when the
    batch endpoint is down, or for small runs)."""
    city = BORO_CITY.get(int(row["borough"]), "New York")
    zipc = str(row["zip"] or "")
    address = f'{row["full_address"]}, {city}, NY {zipc}'.strip()
    resp = requests.get(
        SINGLE_URL,
        params={
            "address": address,
            "benchmark": "Public_AR_Current",
            "vintage": "Census2020_Current",
            "format": "json",
        },
        timeout=30,
    )
    resp.raise_for_status()
    matches = resp.json()["result"].get("addressMatches", [])
    if not matches:
        return None
    m = matches[0]
    tracts = m.get("geographies", {}).get("Census Tracts", [])
    geoid = tracts[0]["GEOID"] if tracts else None
    return {
        "bbl": row["bbl"],
        "latitude": m["coordinates"]["y"],
        "longitude": m["coordinates"]["x"],
        "geoid": geoid,
    }


def run_single(todo: pd.DataFrame, cache: pd.DataFrame) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    results, matched = [], 0
    for i, (_, row) in enumerate(todo.iterrows(), 1):
        try:
            hit = geocode_single(row)
        except (requests.RequestException, KeyError, ValueError):
            hit = None
        if hit:
            results.append(hit)
            matched += 1
        if i % 200 == 0 or i == len(todo):
            if results:
                cache = pd.concat([cache, pd.DataFrame(results)], ignore_index=True)
                cache.to_parquet(CACHE_PATH, index=False)
                results = []
            print(f"{i:,}/{len(todo):,} tried, {matched:,} matched; cache {len(cache):,}")
    print(f"Done. Cache: {CACHE_PATH} ({len(cache):,} rows)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None,
                    help="max addresses to geocode this run")
    ap.add_argument("--single", action="store_true",
                    help="use the per-address endpoint (batch endpoint is flaky)")
    args = ap.parse_args()

    core = pd.read_parquet(config.INTERMEDIATE_DIR / "core_joined.parquet")
    cache = load_cache()

    todo = core[
        core["latitude"].isna()
        & core["full_address"].notna() & (core["full_address"].str.strip() != "")
        & ~core["bbl"].isin(cache["bbl"])
    ][["bbl", "full_address", "borough", "zip"]]
    if args.limit:
        todo = todo.head(args.limit)
    print(f"{len(todo):,} addresses to geocode ({len(cache):,} already cached)")

    if args.single:
        run_single(todo, cache)
        return

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    done = 0
    for start in range(0, len(todo), BATCH_SIZE):
        batch = todo.iloc[start:start + BATCH_SIZE]
        t0 = time.time()
        try:
            result = submit_batch(batch)
        except requests.RequestException as e:
            print(f"batch at {start}: FAILED ({e}); continuing")
            continue
        cache = pd.concat([cache, result], ignore_index=True)
        cache.to_parquet(CACHE_PATH, index=False)  # checkpoint every batch
        done += len(batch)
        print(f"{done:,}/{len(todo):,} submitted; {len(result):,} matched "
              f"({time.time() - t0:.0f}s); cache now {len(cache):,}")

    print(f"Done. Cache: {CACHE_PATH} ({len(cache):,} rows)")


if __name__ == "__main__":
    main()
