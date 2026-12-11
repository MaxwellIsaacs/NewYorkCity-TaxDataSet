import pytest
from nyc_civic import (BOROUGH_NAMES, is_condo_unit_lot, join_bbl,
                       normalize_bbl, normalize_bble, split_bbl)


def test_join_and_split_roundtrip():
    assert join_bbl(1, 234, 56) == "1002340056"
    assert split_bbl("1002340056") == (1, 234, 56)


@pytest.mark.parametrize("raw", ["1002340056", 1002340056, "1002340056.0", '"1002340056"'])
def test_normalize_bbl_variants(raw):
    assert normalize_bbl(raw) == "1002340056"


def test_normalize_bble_strips_easement_suffix():
    assert normalize_bble("1002340056E") == "1002340056"


def test_borough_aliases_and_errors():
    assert join_bbl("Brooklyn", 1, 1) == "3000010001"
    assert BOROUGH_NAMES[5] == "Staten Island"
    with pytest.raises(ValueError):
        join_bbl(9, 1, 1)


def test_condo_unit_lot():
    assert is_condo_unit_lot("1000941001")
    assert not is_condo_unit_lot("1000940001")
