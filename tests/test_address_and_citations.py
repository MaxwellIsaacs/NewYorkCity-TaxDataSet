from nyc_civic import normalize_nyc_address, parse_ny_citation, words_to_int


def test_address_canonical_forms():
    assert normalize_nyc_address("123 Fifth Avenue") == "123 5 AVE"
    assert normalize_nyc_address("45 West 13th Street, Apt 2") == "45 W 13 ST APT 2"


def test_address_idempotent():
    once = normalize_nyc_address("1 Mc Donald Avenue")
    assert normalize_nyc_address(once) == once


def test_citation_parse():
    assert str(parse_ny_citation("RPTL section 421-a(2)(b)")) == "NYS-RPTL §421-a(2)(b)"


def test_words_to_int():
    assert words_to_int("twenty-one") == 21
