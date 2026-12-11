"""Tests for BBL normalization."""

from pipeline.utils import normalize_bbl, normalize_bble


def test_standard_bbl():
    assert normalize_bbl(1, 234, 56) == "1002340056"


def test_leading_zeros():
    assert normalize_bbl(1, 1, 1) == "1000010001"


def test_max_values():
    assert normalize_bbl(5, 99999, 9999) == "5999999999"


def test_string_inputs():
    assert normalize_bbl("1", "00234", "0056") == "1002340056"


def test_bble_10_char():
    assert normalize_bble("1002340056") == "1002340056"


def test_bble_short():
    assert normalize_bble("1234") == "0000001234"


def test_all_boroughs():
    for boro in range(1, 6):
        result = normalize_bbl(boro, 100, 50)
        assert result[0] == str(boro)
        assert len(result) == 10
