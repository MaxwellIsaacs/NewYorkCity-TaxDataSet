"""
Pipeline configuration: paths, fiscal year, source URLs, validation rules.
"""

from pathlib import Path

# --- Fiscal Year ---
FISCAL_YEAR = "fy2026"

# --- Paths ---
PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
INTERMEDIATE_DIR = DATA_DIR / "intermediate"
MANUAL_DIR = DATA_DIR / "manual"
OUTPUT_DIR = PROJECT_DIR / "output"
STREETVIEW_DIR = OUTPUT_DIR / "streetview"
VALIDATION_REPORT_PATH = DATA_DIR / "validation_report.txt"

# --- NYC Open Data (Socrata) ---
SOCRATA_BASE = "https://data.cityofnewyork.us/api/views/{dataset_id}/rows.csv?accessType=DOWNLOAD"
SOCRATA_API = "https://data.cityofnewyork.us/resource/{dataset_id}.csv"

# --- Source URLs ---
# PVAD: "Property Valuation and Assessment Data Tax Classes 1,2,3,4"
# Updated March 2026. Contains all tax classes. Uses lowercase field names.
PVAD_DATASET_ID = "8y4t-faws"
# The dataset contains every roll from 2023 on (~11.7M rows). Download and
# process exactly one roll: PVAD_ROLL = (year, period). Period 3 is the final
# roll. stage2 hard-fails if the filtered roll is not a complete citywide file.
PVAD_ROLL = ("2026", "3")
PVAD_URL = (
    SOCRATA_API.format(dataset_id=PVAD_DATASET_ID)
    + "?$where=year='{y}' and period='{p}'&$limit=2000000".format(y=PVAD_ROLL[0], p=PVAD_ROLL[1])
)

# PLUTO from NYC Open Data (Bytes of the Big Apple zip URLs are dead as of 2025)
PLUTO_DATASET_ID = "64uk-42ks"
PLUTO_URL = SOCRATA_BASE.format(dataset_id=PLUTO_DATASET_ID)

# HPD Multiple Dwelling Registrations (building-level, has BoroID/Block/Lot but no unit count)
HPD_REGISTRATION_DATASET_ID = "tesw-yqqr"
HPD_REGISTRATION_URL = SOCRATA_API.format(dataset_id=HPD_REGISTRATION_DATASET_ID)

# HPD Buildings Subject to HPD Jurisdiction: legal unit counts per building
# (legalclassa = class A residential units). Unit-count fallback where PLUTO
# has none.
HPD_BUILDINGS_DATASET_ID = "kj4p-ruqc"
HPD_BUILDINGS_URL = (
    SOCRATA_API.format(dataset_id=HPD_BUILDINGS_DATASET_ID) + "?$limit=500000"
)

# ACRIS Rolling Sales — 5 Excel files from DOF
ACRIS_SALES_BASE_URL = "https://www.nyc.gov/assets/finance/downloads/pdf/rolling_sales/"
ACRIS_SALES_BOROUGH_FILES = {
    "manhattan": "rollingsales_manhattan.xlsx",
    "bronx": "rollingsales_bronx.xlsx",
    "brooklyn": "rollingsales_brooklyn.xlsx",
    "queens": "rollingsales_queens.xlsx",
    "statenisland": "rollingsales_statenisland.xlsx",
}

# DOF Property Abatement Detail (updated Feb 2026)
ABATEMENT_DETAIL_DATASET_ID = "rgyu-ii48"
ABATEMENT_DETAIL_URL = SOCRATA_API.format(dataset_id=ABATEMENT_DETAIL_DATASET_ID)

# DOF Property Exemption Detail (updated Jan 2026)
EXEMPTION_DETAIL_DATASET_ID = "muvi-b6kx"
EXEMPTION_DETAIL_URL = SOCRATA_API.format(dataset_id=EXEMPTION_DETAIL_DATASET_ID)

# J-51 — current and historical share the same Socrata dataset
J51_CURRENT_DATASET_ID = "y7az-s7wc"
J51_CURRENT_URL = SOCRATA_API.format(dataset_id=J51_CURRENT_DATASET_ID)

# 421-a: DOF page (may need manual download)
FOUR21A_URL = "https://www.nyc.gov/site/finance/property/benefits-421a.page"

# ACS 5-Year Estimates
ACS_TABLES = ["B19013", "B03002", "B25064", "B25003"]
ACS_YEAR = "2023"  # 2019-2023 5-year estimates
ACS_API_BASE = "https://api.census.gov/data/{year}/acs/acs5"

# NYC county FIPS codes (state FIPS 36)
NYC_STATE_FIPS = "36"
NYC_COUNTY_FIPS = {
    "bronx": "005",
    "kings": "047",     # Brooklyn
    "new_york": "061",  # Manhattan
    "queens": "081",
    "richmond": "085",  # Staten Island
}

# NTA Boundaries from DCP
NTA_BOUNDARIES_URL = "https://data.cityofnewyork.us/api/geospatial/t4u8-ceg4?method=export&type=GeoJSON"

# --- PVAD Column Mapping ---
# The PVAD on 8y4t-faws uses lowercase column names. Map to our canonical names.
# If column names change in a future year, update this dict.
PVAD_COLUMN_MAP = {
    # source -> canonical
    "parid": "bble",
    "boro": "boro",
    "block": "block",
    "lot": "lot",
    "owner": "owner",
    "bldg_class": "bldg_class",
    "curtaxclass": "taxclass",
    "curacttot": "cur_actual_assessed",
    "curtxbtot": "cur_taxable_assessed",
    "curmkttot": "cur_market_total",
    "curactextot": "cur_exempt_total",
    "housenum_lo": "housenum_lo",
    "housenum_hi": "housenum_hi",
    "street_name": "street_name",
    "zip_code": "zip",
    "units": "units",
    "coop_apts": "coop_apts",
    "coop_num": "coop_num",
    "yrbuilt": "year_built",
    "gross_sqft": "gross_sqft",
    "land_area": "land_area",
    "num_bldgs": "num_bldgs",
    "year": "assessment_year",
    "period": "period",
}

# --- Socrata download limits ---
# The Socrata API has a default limit of 1000 rows. For bulk downloads,
# we use $limit and paginate. The bulk CSV download endpoint has no limit.
SOCRATA_BULK_LIMIT = 50_000  # Rows per API page
SOCRATA_MAX_ROWS = 1_200_000  # Safety cap for PVAD

# --- Source Registry ---
SOURCES = {
    "pvad": {
        "url": PVAD_URL,
        "format": "csv",
        "filename": "pvad.csv",
        "expected_columns": [
            "parid", "curtaxclass", "curacttot", "curmkttot",
        ],
        "numeric_columns": ["curacttot", "curmkttot", "curtxbtot"],
        "min_rows": 900_000,
        "max_rows": 2_000_000,
        "key_field": "parid",
        "key_completeness_threshold": 0.99,
    },
    "pluto": {
        "url": PLUTO_URL,
        "format": "csv",
        "filename": "pluto.csv",
        "expected_columns": [
            # NYC Open Data bulk CSV uses mixed case; validator is case-insensitive
            "BBL", "UnitsRes", "UnitsTotal", "ResArea", "ComArea", "BldgArea",
            "Latitude", "Longitude", "YearBuilt", "CondoNo", "BldgClass",
            "Address", "ZipCode", "Borough", "CD", "CT2020", "NTA2020", "CB2020",
        ],
        "numeric_columns": ["UnitsRes", "UnitsTotal", "ResArea", "Latitude", "Longitude"],
        "min_rows": 750_000,
        "max_rows": 950_000,
        "key_field": "BBL",
        "key_completeness_threshold": 0.99,
    },
    "hpd": {
        "url": SOCRATA_BASE.format(dataset_id=HPD_REGISTRATION_DATASET_ID),
        "format": "csv",
        "filename": "hpd_registrations.csv",
        "expected_columns": [
            "boroid", "block", "lot", "buildingid",
        ],
        "numeric_columns": ["boroid", "block", "lot"],
        "min_rows": 100_000,
        "max_rows": 500_000,
        "key_field": "boroid",
        "key_completeness_threshold": 0.95,
    },
    "hpd_buildings": {
        "url": HPD_BUILDINGS_URL,
        "format": "csv",
        "filename": "hpd_buildings.csv",
        "expected_columns": [
            "boroid", "block", "lot", "buildingid", "legalclassa",
        ],
        "numeric_columns": ["boroid", "block", "lot", "legalclassa"],
        "min_rows": 300_000,
        "max_rows": 600_000,
        "key_field": "boroid",
        "key_completeness_threshold": 0.95,
    },
    "acris_sales": {
        "url": ACRIS_SALES_BASE_URL,
        "format": "xlsx_multi",
        "borough_files": ACRIS_SALES_BOROUGH_FILES,
        "expected_columns": [
            "BOROUGH", "BLOCK", "LOT", "SALE PRICE", "SALE DATE",
        ],
        "numeric_columns": ["BOROUGH", "BLOCK", "LOT", "SALE PRICE"],
        "min_rows": 5_000,
        "max_rows": 120_000,
        "key_field": "BOROUGH",
        "key_completeness_threshold": 0.95,
    },
    "abatement_detail": {
        "url": SOCRATA_BASE.format(dataset_id=ABATEMENT_DETAIL_DATASET_ID),
        "format": "csv",
        "filename": "abatement_detail.csv",
        "expected_columns": [
            "parid", "tccode", "appliedabt",
        ],
        "numeric_columns": ["appliedabt"],
        "min_rows": 50_000,
        "max_rows": 4_000_000,
        "key_field": "parid",
        "key_completeness_threshold": 0.95,
    },
    "exemption_detail": {
        "url": SOCRATA_BASE.format(dataset_id=EXEMPTION_DETAIL_DATASET_ID),
        "format": "csv",
        "filename": "exemption_detail.csv",
        "expected_columns": [
            "parid", "exmp_code", "curexmptot",
        ],
        "numeric_columns": ["curexmptot"],
        "min_rows": 50_000,
        "max_rows": 4_000_000,
        "key_field": "parid",
        "key_completeness_threshold": 0.95,
    },
    "j51_current": {
        "url": SOCRATA_BASE.format(dataset_id=J51_CURRENT_DATASET_ID),
        "format": "csv",
        "filename": "j51_current.csv",
        "expected_columns": [],
        "numeric_columns": [],
        "min_rows": 1_000,
        "max_rows": 500_000,
        "key_field": None,
        "key_completeness_threshold": 0.90,
    },
    "acs": {
        "url": ACS_API_BASE.format(year=ACS_YEAR),
        "format": "api",
        "tables": ACS_TABLES,
        "expected_columns": [],
        "numeric_columns": [],
        "min_rows": 2_000,
        "max_rows": 5_000,
        "key_field": "tract",
        "key_completeness_threshold": 0.95,
    },
    "nta_boundaries": {
        "url": NTA_BOUNDARIES_URL,
        "format": "geojson",
        "filename": "nta_boundaries.geojson",
        "expected_columns": [],
        "numeric_columns": [],
        "min_rows": 180,
        "max_rows": 300,
        "key_field": None,
        "key_completeness_threshold": 0.90,
    },
}

# --- ACS Variable Mapping ---
ACS_VARIABLES = {
    "B19013": {
        "variables": ["B19013_001E"],
        "rename": {"B19013_001E": "median_household_income"},
    },
    "B25064": {
        "variables": ["B25064_001E"],
        "rename": {"B25064_001E": "median_gross_rent"},
    },
    "B25003": {
        "variables": ["B25003_001E", "B25003_003E"],
        "rename": {
            "B25003_001E": "total_occupied_units",
            "B25003_003E": "renter_occupied_units",
        },
    },
    "B03002": {
        "variables": [
            "B03002_001E",  # total
            "B03002_003E",  # white alone, not hispanic
            "B03002_004E",  # black alone, not hispanic
            "B03002_006E",  # asian alone, not hispanic
            "B03002_012E",  # hispanic or latino
        ],
        "rename": {
            "B03002_001E": "total_pop",
            "B03002_003E": "white_nh",
            "B03002_004E": "black_nh",
            "B03002_006E": "asian_nh",
            "B03002_012E": "hispanic",
        },
    },
}

# --- Tax Class Mapping ---
TAXCLASS_TO_RATE_KEY = {
    "1": "1",
    "2": "2",
    "2a": "2",
    "2b": "2",
    "2c": "2",
    "3": "3",
    "4": "4",
}

# --- Building Class to Property Type ---
PROPERTY_TYPE_MAP = {
    "1-3_family": ["A0", "A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9",
                    "B1", "B2", "B3", "S0", "S1", "S2", "S3", "S4", "S5", "S9"],
    "condo": ["R0", "R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9",
              "RR"],
    "rental": ["C0", "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9",
               "D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9"],
    "utility": ["U0", "U1", "U2", "U3", "U4", "U5", "U6", "U7", "U8", "U9"],
}
# Class 4 commercial covers everything else not mapped above
