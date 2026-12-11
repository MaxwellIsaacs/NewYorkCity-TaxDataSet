"""
Stage 1: Download & validate all data sources.

Downloads raw data to data/raw/{source_name}/{fiscal_year}/.
Validates schema, row counts, key completeness, and numeric types.
Writes a validation report to data/validation_report.txt.
"""

from __future__ import annotations

import io
import json
import os
import logging
import time
import zipfile
from pathlib import Path

from . import config
from .validators import ValidationError, validate_source, write_validation_report

logger = logging.getLogger("whopaystaxes.stage1")

# nyc.gov answers 403 to the default python-requests User-Agent.
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; nyc-civic-data-etl)"}


def _existing(dest: Path) -> Path | None:
    """The downloaded file, or its gzipped copy, if present and non-empty."""
    for p in (dest, dest.with_name(dest.name + ".gz")):
        if p.exists() and p.stat().st_size > 0:
            return p
    return None


def _download_to_file(url: str, dest: Path, timeout: int = 60) -> Path:
    """
    Stream download URL to a file on disk with progress logging.
    Retries once on failure. timeout is the connect/read timeout per chunk.
    """
    import requests

    dest.parent.mkdir(parents=True, exist_ok=True)

    for attempt in range(2):
        try:
            logger.info(f"Downloading {url}" + (" (retry)" if attempt else ""))
            resp = requests.get(url, timeout=timeout, stream=True, headers=HEADERS)
            resp.raise_for_status()
            total_size = int(resp.headers.get("content-length", 0))
            downloaded = 0
            last_log = 0
            with open(dest, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):  # 1MB chunks
                    f.write(chunk)
                    downloaded += len(chunk)
                    # Log progress every 50MB
                    if downloaded - last_log >= 50 * 1024 * 1024:
                        if total_size:
                            logger.info(f"  ... {downloaded / 1e6:.0f} MB / {total_size / 1e6:.0f} MB ({downloaded / total_size * 100:.0f}%)")
                        else:
                            logger.info(f"  ... {downloaded / 1e6:.0f} MB downloaded")
                        last_log = downloaded
            final_size = dest.stat().st_size
            logger.info(f"Downloaded {dest.name} ({final_size / 1e6:.1f} MB)")
            return dest
        except (requests.RequestException, IOError) as e:
            if attempt == 0:
                logger.warning(f"Download failed ({e}), retrying in 5s...")
                if dest.exists():
                    dest.unlink()
                time.sleep(5)
            else:
                if dest.exists():
                    dest.unlink()
                raise RuntimeError(f"Download failed after 2 attempts: {url} — {e}") from e
    raise RuntimeError("unreachable")


def _download_to_bytes(url: str, timeout: int = 120) -> bytes:
    """Download URL contents to memory (for small files or ZIPs that need processing)."""
    import requests

    for attempt in range(2):
        try:
            logger.info(f"Downloading {url}" + (" (retry)" if attempt else ""))
            resp = requests.get(url, timeout=timeout, headers=HEADERS)
            resp.raise_for_status()
            logger.info(f"Downloaded {len(resp.content) / 1e6:.1f} MB from {url}")
            return resp.content
        except (requests.RequestException, IOError) as e:
            if attempt == 0:
                logger.warning(f"Download failed ({e}), retrying in 5s...")
                time.sleep(5)
            else:
                raise RuntimeError(f"Download failed after 2 attempts: {url} — {e}") from e
    raise RuntimeError("unreachable")


def _download_csv(source_name: str, source_cfg: dict, dest_dir: Path, force: bool) -> Path:
    """Download a single CSV file from Socrata or similar."""
    filename = source_cfg.get("filename", f"{source_name}.csv")
    dest = dest_dir / filename
    if (found := _existing(dest)) and not force:
        logger.info(f"[{source_name}] Already exists ({found.stat().st_size / 1e6:.1f} MB), skipping: {found}")
        return found
    return _download_to_file(source_cfg["url"], dest)


def _download_socrata_paged(source_name: str, source_cfg: dict, dest_dir: Path, force: bool) -> Path:
    """Download a filtered Socrata query page by page into one CSV.

    A single unpaged request for a ~1M-row slice of a 11.7M-row dataset can
    stall past the read timeout before the first byte arrives. Pages are
    ordered by the row id so they are disjoint and complete.
    """
    import csv
    import requests

    filename = source_cfg.get("filename", f"{source_name}.csv")
    dest = dest_dir / filename
    if (found := _existing(dest)) and not force:
        logger.info(f"[{source_name}] Already exists ({found.stat().st_size / 1e6:.1f} MB), skipping: {found}")
        return found

    page_size = config.SOCRATA_BULK_LIMIT
    select = ",".join(source_cfg["select"])
    tmp = dest.with_suffix(".part")
    total = 0
    offset = 0
    with open(tmp, "w", newline="") as out:
        writer = None
        while True:
            params = {
                "$select": select,
                "$where": source_cfg["where"],
                "$order": ":id",
                "$limit": str(page_size),
                "$offset": str(offset),
            }
            for attempt in range(4):
                try:
                    resp = requests.get(source_cfg["url"], params=params, timeout=600, headers=HEADERS)
                    resp.raise_for_status()
                    break
                except requests.RequestException as e:
                    if attempt == 3:
                        raise RuntimeError(f"[{source_name}] page at offset {offset} failed: {e}") from e
                    logger.warning(f"[{source_name}] page at offset {offset} failed ({e}), retrying")
                    time.sleep(10 * (attempt + 1))
            rows = list(csv.reader(io.StringIO(resp.text)))
            header, body = rows[0], rows[1:]
            if writer is None:
                writer = csv.writer(out)
                writer.writerow(header)
            writer.writerows(body)
            total += len(body)
            logger.info(f"[{source_name}] offset {offset:,}: {len(body):,} rows (total {total:,})")
            if len(body) < page_size:
                break
            offset += page_size
    tmp.replace(dest)
    logger.info(f"[{source_name}] Downloaded {total:,} rows to {dest}")
    return dest


def _download_csv_zip(source_name: str, source_cfg: dict, dest_dir: Path, force: bool) -> Path:
    """Download a ZIP containing CSV(s), extract the main CSV."""
    filename = source_cfg.get("filename", f"{source_name}.csv")
    dest = dest_dir / filename
    zip_dest = dest_dir / f"{source_name}.zip"

    if (found := _existing(dest)) and not force:
        logger.info(f"[{source_name}] Already exists ({found.stat().st_size / 1e6:.1f} MB), skipping: {found}")
        return found

    _download_to_file(source_cfg["url"], zip_dest)

    # Extract — find the main CSV inside
    with zipfile.ZipFile(zip_dest) as zf:
        csv_files = [f for f in zf.namelist() if f.lower().endswith(".csv")]
        if not csv_files:
            raise RuntimeError(f"[{source_name}] No CSV found in ZIP. Contents: {zf.namelist()}")
        # Pick the largest CSV (the main data file)
        csv_file = max(csv_files, key=lambda f: zf.getinfo(f).file_size)
        logger.info(f"[{source_name}] Extracting {csv_file} from ZIP ({zf.getinfo(csv_file).file_size / 1e6:.1f} MB)")
        zf.extract(csv_file, dest_dir)
        extracted = dest_dir / csv_file
        if extracted.resolve() != dest.resolve():
            import shutil
            shutil.move(str(extracted), str(dest))
            # Clean up any empty subdirectories left from extraction
            for parent in extracted.parents:
                if parent == dest_dir:
                    break
                try:
                    parent.rmdir()
                except OSError:
                    break

    return dest


def _download_xlsx_multi(source_name: str, source_cfg: dict, dest_dir: Path, force: bool) -> list[Path]:
    """Download multiple XLSX files (one per borough for ACRIS sales)."""
    borough_files = source_cfg["borough_files"]
    base_url = source_cfg["url"]
    paths = []
    for borough_key, filename in borough_files.items():
        dest = dest_dir / filename
        if dest.exists() and dest.stat().st_size > 0 and not force:
            logger.info(f"[{source_name}/{borough_key}] Already exists, skipping: {dest}")
            paths.append(dest)
            continue
        url = base_url + filename
        _download_to_file(url, dest)
        paths.append(dest)
    return paths


def _download_geojson(source_name: str, source_cfg: dict, dest_dir: Path, force: bool) -> Path:
    """Download a GeoJSON file."""
    filename = source_cfg.get("filename", f"{source_name}.geojson")
    dest = dest_dir / filename
    if dest.exists() and dest.stat().st_size > 0 and not force:
        logger.info(f"[{source_name}] Already exists, skipping: {dest}")
        return dest
    return _download_to_file(source_cfg["url"], dest)


def _download_acs(source_name: str, source_cfg: dict, dest_dir: Path, force: bool) -> Path:
    """Download ACS census data via the Census API, one table at a time."""
    import requests

    dest = dest_dir / "acs_combined.csv"
    if dest.exists() and not force:
        logger.info(f"[{source_name}] Already exists, skipping: {dest}")
        return dest

    import pandas as pd

    all_frames = []
    base_url = config.ACS_API_BASE.format(year=config.ACS_YEAR)
    county_list = ",".join(config.NYC_COUNTY_FIPS.values())

    for table_name, table_cfg in config.ACS_VARIABLES.items():
        variables = table_cfg["variables"]
        var_str = ",".join(variables)
        url = f"{base_url}?get=NAME,{var_str}&for=tract:*&in=state:{config.NYC_STATE_FIPS}&in=county:{county_list}"
        # The Census API now redirects keyless requests to missing_key.html.
        if os.environ.get("CENSUS_API_KEY"):
            url += f"&key={os.environ['CENSUS_API_KEY']}"
        logger.info(f"[{source_name}] Fetching ACS table {table_name}")

        for attempt in range(2):
            try:
                resp = requests.get(url, timeout=120)
                resp.raise_for_status()
                break
            except (requests.RequestException, IOError) as e:
                if attempt == 0:
                    logger.warning(f"ACS API request failed ({e}), retrying in 5s...")
                    time.sleep(5)
                else:
                    raise RuntimeError(f"ACS API failed after 2 attempts for {table_name}: {e}") from e

        data = resp.json()
        headers = data[0]
        rows = data[1:]
        df = pd.DataFrame(rows, columns=headers)

        # Build a tract identifier matching PLUTO's CT2020 format
        # CT2020 in PLUTO is typically a 6-digit tract code (no state/county prefix)
        if "tract" in df.columns:
            df["tract"] = df["tract"].astype(str)

        # Build a full GEOID for joining: state + county + tract
        if "state" in df.columns and "county" in df.columns and "tract" in df.columns:
            df["geoid"] = df["state"] + df["county"] + df["tract"]

        # Rename variables to friendly names
        rename_map = table_cfg.get("rename", {})
        df = df.rename(columns=rename_map)

        # Convert numeric columns
        for col in rename_map.values():
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        all_frames.append(df)

    # Merge all ACS tables on geoid
    if not all_frames:
        raise RuntimeError(f"[{source_name}] No ACS data fetched")

    merged = all_frames[0]
    for frame in all_frames[1:]:
        # Keep only new value columns + the join key to avoid duplication
        value_cols = [c for c in frame.columns
                      if c not in merged.columns and c != "geoid"]
        if not value_cols:
            continue
        merge_cols = ["geoid"] + value_cols
        merged = merged.merge(frame[merge_cols], on="geoid", how="outer")

    merged.to_csv(dest, index=False)
    logger.info(f"[{source_name}] Saved combined ACS data: {len(merged)} tracts to {dest}")
    return dest


def _load_for_validation(source_name: str, source_cfg: dict, dest_dir: Path):
    """Load a downloaded source into a DataFrame for validation."""
    import pandas as pd

    fmt = source_cfg["format"]

    if fmt in ("csv", "socrata_paged"):
        path = _existing(dest_dir / source_cfg.get("filename", f"{source_name}.csv"))
        return pd.read_csv(path, dtype=str, low_memory=False)

    elif fmt == "csv_zip":
        path = dest_dir / source_cfg.get("filename", f"{source_name}.csv")
        return pd.read_csv(path, dtype=str, low_memory=False)

    elif fmt == "xlsx_multi":
        frames = []
        for borough_key, filename in source_cfg["borough_files"].items():
            path = dest_dir / filename
            # ACRIS Excel files have 4 title/description rows before the real header
            df = pd.read_excel(path, dtype=str, engine="openpyxl", header=4)
            frames.append(df)
        return pd.concat(frames, ignore_index=True)

    elif fmt == "api":
        path = dest_dir / "acs_combined.csv"
        return pd.read_csv(path, dtype=str, low_memory=False)

    elif fmt == "geojson":
        path = dest_dir / source_cfg.get("filename", f"{source_name}.geojson")
        import geopandas as gpd
        return gpd.read_file(path)

    else:
        raise ValueError(f"Unknown format '{fmt}' for source '{source_name}'")


def run(fiscal_year: str = config.FISCAL_YEAR, force: bool = False):
    """Download and validate all sources."""
    logger.info(f"Stage 1: Download & validate — {fiscal_year}")

    validation_results: dict[str, tuple[list[str], list[str]]] = {}
    has_hard_failure = False

    for source_name, source_cfg in config.SOURCES.items():
        dest_dir = config.RAW_DIR / source_name / fiscal_year
        dest_dir.mkdir(parents=True, exist_ok=True)
        fmt = source_cfg["format"]

        # --- Download ---
        try:
            if fmt == "csv":
                _download_csv(source_name, source_cfg, dest_dir, force)
            elif fmt == "socrata_paged":
                _download_socrata_paged(source_name, source_cfg, dest_dir, force)
            elif fmt == "csv_zip":
                _download_csv_zip(source_name, source_cfg, dest_dir, force)
            elif fmt == "xlsx_multi":
                _download_xlsx_multi(source_name, source_cfg, dest_dir, force)
            elif fmt == "api":
                _download_acs(source_name, source_cfg, dest_dir, force)
            elif fmt == "geojson":
                _download_geojson(source_name, source_cfg, dest_dir, force)
            else:
                logger.warning(f"[{source_name}] Unknown format '{fmt}', skipping download")
                continue
        except Exception as e:
            if source_cfg.get("optional"):
                logger.warning(f"[{source_name}] Optional source unavailable, continuing: {e}")
                validation_results[source_name] = ([f"Optional source not downloaded: {e}"], [])
                continue
            logger.error(f"[{source_name}] Download failed: {e}")
            validation_results[source_name] = ([], [f"Download failed: {e}"])
            has_hard_failure = True
            continue

        # --- Load and Validate ---
        try:
            df = _load_for_validation(source_name, source_cfg, dest_dir)

            # Log column headers prominently for PVAD
            if source_name == "pvad":
                logger.info("=" * 70)
                logger.info(f"PVAD COLUMNS ({len(df.columns)} total):")
                for i, col in enumerate(df.columns):
                    logger.info(f"  [{i:3d}] {col}")
                logger.info("=" * 70)
                rolls = df.groupby(["year", "period"]).size()
                logger.info(f"PVAD (year, period) row counts:\n{rolls.to_string()}")

            warnings, errors = validate_source(source_name, df)
            validation_results[source_name] = (warnings, errors)
            if errors:
                has_hard_failure = True
                for e in errors:
                    logger.error(e)
            for w in warnings:
                logger.warning(w)

        except Exception as e:
            logger.error(f"[{source_name}] Validation failed: {e}")
            validation_results[source_name] = ([], [f"Validation load failed: {e}"])
            has_hard_failure = True

    # --- Write Validation Report ---
    report_path = write_validation_report(validation_results)

    if has_hard_failure:
        raise ValidationError(
            f"Stage 1 validation had hard failures. "
            f"See report: {report_path}"
        )

    logger.info("Stage 1 complete — all downloads and validations passed")
