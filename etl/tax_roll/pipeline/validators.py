"""
Validation functions for downloaded source data.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd

from . import config

logger = logging.getLogger("whopaystaxes.validators")


class ValidationError(Exception):
    """Hard validation failure — pipeline must stop."""
    pass


def validate_source(name: str, df: pd.DataFrame) -> tuple[list[str], list[str]]:
    """
    Run validation rules for a named source against a DataFrame.

    Returns (warnings, errors).
    - warnings: non-fatal issues (row counts outside range, etc.)
    - errors: fatal issues (missing columns, key completeness below threshold)
    Callers decide whether to raise on errors.
    """
    import pandas as pd

    source_cfg = config.SOURCES.get(name)
    if source_cfg is None:
        raise ValueError(f"Unknown source: {name}")

    warnings = []
    errors = []
    row_count = len(df)

    # 1. Schema check — HARD FAIL if expected columns missing
    #    Case-insensitive: Socrata bulk CSV uses UPPERCASE, API uses lowercase,
    #    PLUTO uses CamelCase, etc.
    expected_cols = source_cfg.get("expected_columns", [])
    if expected_cols:
        actual_lower = {c.lower(): c for c in df.columns}
        missing = [c for c in expected_cols if c.lower() not in actual_lower]
        if missing:
            errors.append(
                f"[{name}] HARD FAIL: Missing expected columns: {missing}. "
                f"Available columns: {sorted(df.columns.tolist())}"
            )

    # 2. Row count sanity — WARN if outside range
    min_rows = source_cfg.get("min_rows", 0)
    max_rows = source_cfg.get("max_rows", float("inf"))
    if row_count < min_rows:
        warnings.append(f"[{name}] Row count {row_count:,} below minimum {min_rows:,}")
    elif row_count > max_rows:
        warnings.append(f"[{name}] Row count {row_count:,} above maximum {max_rows:,}")
    else:
        logger.info(f"[{name}] Row count OK: {row_count:,}")

    # 3. Key completeness — HARD FAIL if below threshold
    #    Resolve key_field case-insensitively against actual columns
    key_field = source_cfg.get("key_field")
    threshold = source_cfg.get("key_completeness_threshold", 0.99)
    if key_field:
        actual_lower = {c.lower(): c for c in df.columns}
        resolved_key = actual_lower.get(key_field.lower())
        if resolved_key:
            non_null_pct = df[resolved_key].notna().mean()
            if non_null_pct < threshold:
                errors.append(
                    f"[{name}] HARD FAIL: Key field '{resolved_key}' completeness "
                    f"{non_null_pct:.4%} below threshold {threshold:.2%}"
                )
            else:
                logger.info(f"[{name}] Key '{resolved_key}' completeness: {non_null_pct:.4%}")

    # 4. Type check — log and count rows where numeric fields fail to parse
    #    Resolve column names case-insensitively
    numeric_cols = source_cfg.get("numeric_columns", [])
    actual_lower = {c.lower(): c for c in df.columns}
    quarantined_total = 0
    for col in numeric_cols:
        resolved_col = actual_lower.get(col.lower())
        if resolved_col is None:
            continue
        numeric_vals = pd.to_numeric(df[resolved_col], errors="coerce")
        bad_count = int(numeric_vals.isna().sum() - df[resolved_col].isna().sum())
        if bad_count > 0:
            pct = bad_count / row_count * 100
            msg = f"[{name}] Type check: {bad_count:,} rows ({pct:.2f}%) in '{col}' failed numeric parse"
            warnings.append(msg)
            quarantined_total += bad_count

    if quarantined_total > 0:
        warnings.append(f"[{name}] Total quarantined rows (non-numeric in numeric fields): {quarantined_total:,}")

    status = "PASSED" if not errors else "FAILED"
    logger.info(f"[{name}] Validation {status} — {row_count:,} rows, {len(warnings)} warnings, {len(errors)} errors")
    return warnings, errors


def write_validation_report(
    results: dict[str, tuple[list[str], list[str]]],
    report_path: Path | None = None,
) -> Path:
    """
    Write a validation report summarizing all source validation results.

    results: dict mapping source name -> (warnings, errors)
    """
    if report_path is None:
        report_path = config.VALIDATION_REPORT_PATH

    report_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"VALIDATION REPORT — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "=" * 70,
        "",
    ]

    total_warnings = 0
    total_errors = 0

    for source_name, (warns, errs) in sorted(results.items()):
        total_warnings += len(warns)
        total_errors += len(errs)
        status = "FAIL" if errs else ("WARN" if warns else "OK")
        lines.append(f"[{status}] {source_name}")

        for e in errs:
            lines.append(f"  ERROR: {e}")
        for w in warns:
            lines.append(f"  WARN:  {w}")
        if not errs and not warns:
            lines.append("  All checks passed.")
        lines.append("")

    lines.append("=" * 70)
    lines.append(f"SUMMARY: {total_errors} errors, {total_warnings} warnings")
    if total_errors > 0:
        lines.append("RESULT: FAILED — pipeline should NOT proceed past Stage 1")
    else:
        lines.append("RESULT: PASSED — safe to proceed to Stage 2")

    report_text = "\n".join(lines) + "\n"
    report_path.write_text(report_text)
    logger.info(f"Validation report written to {report_path}")
    return report_path
