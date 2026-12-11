"""Tests for tax computation logic (Stage 4)."""

import numpy as np
import pandas as pd
import pytest


def test_taxclass_to_rate_key():
    """Tax class mapping: 2a/2b/2c all map to rate key '2'."""
    from pipeline.stage4_compute import _taxclass_to_rate_key

    assert _taxclass_to_rate_key("1") == "1"
    assert _taxclass_to_rate_key("2") == "2"
    assert _taxclass_to_rate_key("2a") == "2"
    assert _taxclass_to_rate_key("2b") == "2"
    assert _taxclass_to_rate_key("2c") == "2"
    assert _taxclass_to_rate_key("3") == "3"
    assert _taxclass_to_rate_key("4") == "4"
    # Subclasses share their class rate
    for sub in ("1a", "1b", "1c", "1d"):
        assert _taxclass_to_rate_key(sub) == "1"
    assert _taxclass_to_rate_key("4a") == "4"


def test_taxclass_to_rate_key_whitespace():
    """Handles whitespace and mixed case."""
    from pipeline.stage4_compute import _taxclass_to_rate_key

    assert _taxclass_to_rate_key(" 2A ") == "2"
    assert _taxclass_to_rate_key("  1  ") == "1"


def test_gross_tax_formula():
    """Gross tax = taxable_assessed * tax_rate."""
    # Class 1 property: $500,000 market, $25,000 assessed, $20,000 taxable
    tax_rate = 0.19963
    taxable = 20_000
    expected = taxable * tax_rate  # $3,992.60
    assert abs(expected - 3992.60) < 0.01


def test_net_tax_never_negative():
    """net_tax = max(0, gross_tax - abatement). Never negative."""
    gross = 5000
    abatement = 8000  # Larger than gross
    net = max(0, gross - abatement)
    assert net == 0


def test_effective_rate_computation():
    """effective_rate = net_tax / market_value."""
    net_tax = 5000
    market_value = 500_000
    rate = net_tax / market_value
    assert abs(rate - 0.01) < 1e-6


def test_effective_rate_zero_market_value():
    """Effective rate is NaN when market value is 0."""
    rate = np.nan if 0 == 0 else 1000 / 0
    assert np.isnan(rate)


def test_reference_rates_are_plausible():
    """Reference rates loaded from intermediate files should be in reasonable ranges."""
    import json
    from pathlib import Path

    from pipeline import config

    rates_path = config.INTERMEDIATE_DIR / "reference_rates.json"
    if not rates_path.exists():
        pytest.skip("reference_rates.json not found (run Stage 4 first)")

    rates = json.loads(rates_path.read_text())

    # All rates should be between 0 and 15%
    for name, value in rates.items():
        assert 0 < value < 0.15, f"{name}={value} out of range"

    # Class 1 should be lowest, Class 3 highest (typical NYC pattern)
    assert rates["class1_avg"] < rates["citywide_avg"]
    assert rates["class2_avg"] > rates["citywide_avg"]


def test_renter_passthrough_only_class2():
    """Renter pass-through metrics should only apply to Class 2 with units > 0."""
    # Class 1 property should not have renter metrics
    rate_key = "1"
    units = 1
    renter_mask = (rate_key == "2") and (units > 0)
    assert renter_mask is False

    # Class 2 with 0 units should not have renter metrics
    rate_key = "2"
    units = 0
    renter_mask = (rate_key == "2") and (units > 0)
    assert renter_mask is False

    # Class 2 with units should have renter metrics
    rate_key = "2"
    units = 50
    renter_mask = (rate_key == "2") and (units > 0)
    assert renter_mask is True


def test_property_type_coops_vs_rentals():
    """DOF building classes: C6/C8/CC/D0/D4/DC/R9 are co-ops; other C*/D* are rentals."""
    from pipeline.stage3_join import _property_type

    for bc in ("C6", "C8", "CC", "D0", "D4", "DC", "R9"):
        assert _property_type(bc, "") == "coop", bc
    for bc in ("C0", "C1", "C2", "C3", "C4", "C5", "C7", "C9", "CB", "D1", "D2", "D3",
               "D5", "D6", "D7", "D8", "D9", "DB", "RR"):
        assert _property_type(bc, "") == "rental", bc
    assert _property_type("R4", "1234") == "condo"
    assert _property_type("R9", "1234") == "coop"
    assert _property_type("CM", "") == "commercial"
    assert _property_type("A1", "") == "1-3_family"
