"""Tests for validators.py — case-insensitive schema validation."""

import pandas as pd
from pipeline.validators import validate_source


def test_case_insensitive_column_match():
    """Validator should match columns regardless of case."""
    # PVAD has UPPERCASE columns but config expects lowercase
    df = pd.DataFrame({
        "PARID": ["1000010001"],
        "CURTAXCLASS": ["1"],
        "CURACTTOT": ["100000"],
        "CURMKTTOT": ["500000"],
    })
    warnings, errors = validate_source("pvad", df)
    # Should not have missing column errors
    col_errors = [e for e in errors if "Missing expected columns" in e]
    assert len(col_errors) == 0, f"Unexpected column errors: {col_errors}"


def test_key_completeness_case_insensitive():
    """Key field lookup should be case-insensitive."""
    df = pd.DataFrame({
        "PARID": ["1000010001", "2000020002", None],
        "CURTAXCLASS": ["1", "2", "1"],
        "CURACTTOT": ["100000", "200000", "300000"],
        "CURMKTTOT": ["500000", "600000", "700000"],
    })
    warnings, errors = validate_source("pvad", df)
    # PARID completeness is 2/3 = 66.7%, below 99% threshold → error
    key_errors = [e for e in errors if "Key field" in e]
    assert len(key_errors) == 1


def test_numeric_type_check():
    """Numeric columns with non-numeric values should produce warnings."""
    df = pd.DataFrame({
        "PARID": ["1000010001", "2000020002"],
        "CURTAXCLASS": ["1", "2"],
        "CURACTTOT": ["100000", "not_a_number"],
        "CURMKTTOT": ["500000", "600000"],
    })
    warnings, errors = validate_source("pvad", df)
    type_warnings = [w for w in warnings if "numeric parse" in w]
    assert len(type_warnings) > 0


def test_row_count_warning():
    """Row count outside range should produce a warning (not error)."""
    # min_rows for pvad is 900,000 — a 2-row df should warn
    df = pd.DataFrame({
        "PARID": ["1000010001", "2000020002"],
        "CURTAXCLASS": ["1", "2"],
        "CURACTTOT": ["100000", "200000"],
        "CURMKTTOT": ["500000", "600000"],
    })
    warnings, errors = validate_source("pvad", df)
    row_warnings = [w for w in warnings if "Row count" in w]
    assert len(row_warnings) == 1
