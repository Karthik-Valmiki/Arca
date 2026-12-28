"""Configuration, schema specifications, and SQL helpers for Arca."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

API_TITLE = "Arca"
STAGING_DB_FILENAME = "staging.duckdb"
CLEAN_DB_FILENAME = "clean.duckdb"
CLEAN_DB_TMP_FILENAME = "clean.duckdb.tmp"
HMAC_SECRET_FILENAME = ".arca_secret"
DEFAULT_SECRET_PATH = Path(".arca_secret")
RUN_REPORT_FILENAME = "run_report.md"
RUN_REPORT_TMP_FILENAME = "run_report.md.tmp"
DEFAULT_OUT_DIR = Path("output")

# Phase 4 API privacy & allowlist configuration (single-line toggleable)
SUPPRESSION_THRESHOLD = 10
STRICT_VALUE_ALLOWLIST = False
QUERY_ALLOWLIST: dict[str, object] = {
    "min_ages": (0, 18, 40, 65),
    "lab_thresholds": {
        "4548-4": (5.7, 6.5, 7.0, 9.0),
    },
    "operators": (">", ">=", "<", "<="),
}

# Explicit Phase 3 drop lists (single-line toggleable)
DROPPED_DEMOGRAPHIC_COLUMNS: tuple[str, ...] = (
    "MARITAL",
    "RACE",
    "ETHNICITY",
    "GENDER",
)
DROPPED_GEO_COLUMNS: tuple[str, ...] = (
    "BIRTHPLACE",
    "CITY",
    "STATE",
    "COUNTY",
    "ZIP",
    "LAT",
    "LON",
)
DROPPED_PATIENT_COST_COLUMNS: tuple[str, ...] = (
    "HEALTHCARE_EXPENSES",
    "HEALTHCARE_COVERAGE",
)
DROPPED_MED_COST_AND_REASON_COLUMNS: tuple[str, ...] = (
    "BASE_COST",
    "PAYER_COVERAGE",
    "DISPENSES",
    "TOTALCOST",
    "REASONCODE",
    "REASONDESCRIPTION",
)
DROPPED_CLEAN_RAW_COLUMNS: frozenset[str] = frozenset(
    {
        "Id",
        "SSN",
        "DRIVERS",
        "PASSPORT",
        "PREFIX",
        "FIRST",
        "LAST",
        "SUFFIX",
        "MAIDEN",
        "ADDRESS",
        "BIRTHDATE",
        "DEATHDATE",
        "START",
        "STOP",
        "DATE",
        "PATIENT",
        "ENCOUNTER",
        "PAYER",
        "VALUE",
        "UNITS",
        "source_row_num",
        *DROPPED_DEMOGRAPHIC_COLUMNS,
        *DROPPED_GEO_COLUMNS,
        *DROPPED_PATIENT_COST_COLUMNS,
        *DROPPED_MED_COST_AND_REASON_COLUMNS,
    }
)

DATE_TIMESTAMP_REGEX = r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2}))?"
CODE_REGEX = r"^[A-Za-z0-9.\-]{1,32}$"

# Audit actions (must match exact allowed set)
ACTION_REJECT_STRUCTURAL = "REJECT_STRUCTURAL"
ACTION_QUARANTINE = "QUARANTINE"
ACTION_DUPLICATE_REMOVED = "DUPLICATE_REMOVED"
ACTION_NORMALIZED = "NORMALIZED"
ACTION_FLAG_NULLIFIED = "FLAG_NULLIFIED"
ACTION_FLAG_KEPT = "FLAG_KEPT"

VALID_AUDIT_ACTIONS = frozenset(
    {
        ACTION_REJECT_STRUCTURAL,
        ACTION_QUARANTINE,
        ACTION_DUPLICATE_REMOVED,
        ACTION_NORMALIZED,
        ACTION_FLAG_NULLIFIED,
        ACTION_FLAG_KEPT,
    }
)

# Phase 1 rule codes (S1 / S2)
RULE_S1_CSV_STRUCTURAL = "S1_CSV_STRUCTURAL"
RULE_V1_BLANK_KEY = "V1_BLANK_KEY"
RULE_V2_CONFLICTING_PATIENT_ID = "V2_CONFLICTING_PATIENT_ID"
RULE_V3_ORPHAN_PATIENT = "V3_ORPHAN_PATIENT"
RULE_V4_INVALID_DATE = "V4_INVALID_DATE"
RULE_V5_DATE_OUT_OF_RANGE = "V5_DATE_OUT_OF_RANGE"
RULE_V6_DEATHDATE = "V6_DEATHDATE"
RULE_V6_STOP = "V6_STOP"
RULE_V7A_POST_DEATH_START = "V7A_POST_DEATH_START"
RULE_V7B_POST_DEATH_STOP = "V7B_POST_DEATH_STOP"
RULE_V8_INVALID_NUMERIC_VALUE = "V8_INVALID_NUMERIC_VALUE"
RULE_V9_INVALID_CODE = "V9_INVALID_CODE"
RULE_V10_INVALID_OBS_TYPE = "V10_INVALID_OBS_TYPE"

# Phase 2 rule codes (S3)
RULE_N2_EXACT_DUPLICATE = "N2_EXACT_DUPLICATE"
RULE_N3_SEMANTIC_DUPLICATE = "N3_SEMANTIC_DUPLICATE"
RULE_N_DRUG_REGEX_FALLBACK = "N_DRUG_REGEX_FALLBACK"
RULE_N_DRUG_CODE_DESC_MISMATCH = "N_DRUG_CODE_DESC_MISMATCH"
RULE_N_DRUG_UNKNOWN = "N_DRUG_UNKNOWN"
RULE_U1_HBA1C_CONVERTED = "U1_HBA1C_CONVERTED"
RULE_U1_HBA1C_BAD_UNIT = "U1_HBA1C_BAD_UNIT"
RULE_U1_HBA1C_OUT_OF_RANGE = "U1_HBA1C_OUT_OF_RANGE"
RULE_U2_UNIT_RELABELED = "U2_UNIT_RELABELED"
RULE_U2_LIVER_BAD_UNIT = "U2_LIVER_BAD_UNIT"
RULE_U3_GLOBULIN_CONVERTED = "U3_GLOBULIN_CONVERTED"
RULE_U3_GLOBULIN_BAD_UNIT = "U3_GLOBULIN_BAD_UNIT"
RULE_U3_GLOBULIN_RELABELED = "U3_GLOBULIN_RELABELED"
RULE_U4_EGFR_RELABELED = "U4_EGFR_RELABELED"
RULE_U4_EGFR_BAD_UNIT = "U4_EGFR_BAD_UNIT"
RULE_U5_NON_MODAL_UNIT = "U5_NON_MODAL_UNIT"
RULE_U5_MISSING_UNIT = "U5_MISSING_UNIT"

DERIVED_S2_COLUMNS: frozenset[str] = frozenset(
    {
        "source_row_num",
        "parsed_birthdate",
        "parsed_deathdate",
        "parsed_start",
        "parsed_stop",
        "parsed_date",
    }
)


@dataclass(frozen=True)
class DatasetSpec:
    """Metadata and required schema for a single clinical CSV input."""

    name: str
    filename: str
    raw_table: str
    valid_table: str
    norm_table: str
    rejects_table: str
    rejects_scan: str
    required_columns: tuple[str, ...]


PATIENTS_SPEC = DatasetSpec(
    name="patients",
    filename="patients.csv",
    raw_table="raw_patients",
    valid_table="valid_patients",
    norm_table="norm_patients",
    rejects_table="rejects_patients",
    rejects_scan="rejects_scans_patients",
    required_columns=(
        "Id",
        "BIRTHDATE",
        "DEATHDATE",
        "SSN",
        "DRIVERS",
        "PASSPORT",
        "PREFIX",
        "FIRST",
        "LAST",
        "SUFFIX",
        "MAIDEN",
        "MARITAL",
        "RACE",
        "ETHNICITY",
        "GENDER",
        "BIRTHPLACE",
        "ADDRESS",
        "CITY",
        "STATE",
        "COUNTY",
        "ZIP",
        "LAT",
        "LON",
        "HEALTHCARE_EXPENSES",
        "HEALTHCARE_COVERAGE",
    ),
)

CONDITIONS_SPEC = DatasetSpec(
    name="conditions",
    filename="conditions.csv",
    raw_table="raw_conditions",
    valid_table="valid_conditions",
    norm_table="norm_conditions",
    rejects_table="rejects_conditions",
    rejects_scan="rejects_scans_conditions",
    required_columns=(
        "START",
        "STOP",
        "PATIENT",
        "ENCOUNTER",
        "CODE",
        "DESCRIPTION",
    ),
)

MEDICATIONS_SPEC = DatasetSpec(
    name="medications",
    filename="medications.csv",
    raw_table="raw_medications",
    valid_table="valid_medications",
    norm_table="norm_medications",
    rejects_table="rejects_medications",
    rejects_scan="rejects_scans_medications",
    required_columns=(
        "START",
        "STOP",
        "PATIENT",
        "PAYER",
        "ENCOUNTER",
        "CODE",
        "DESCRIPTION",
        "BASE_COST",
        "PAYER_COVERAGE",
        "DISPENSES",
        "TOTALCOST",
        "REASONCODE",
        "REASONDESCRIPTION",
    ),
)

OBSERVATIONS_SPEC = DatasetSpec(
    name="observations",
    filename="observations.csv",
    raw_table="raw_observations",
    valid_table="valid_observations",
    norm_table="norm_observations",
    rejects_table="rejects_observations",
    rejects_scan="rejects_scans_observations",
    required_columns=(
        "DATE",
        "PATIENT",
        "ENCOUNTER",
        "CODE",
        "DESCRIPTION",
        "VALUE",
        "UNITS",
        "TYPE",
    ),
)

DATASET_SPECS: tuple[DatasetSpec, ...] = (
    PATIENTS_SPEC,
    CONDITIONS_SPEC,
    MEDICATIONS_SPEC,
    OBSERVATIONS_SPEC,
)


def quote_ident(identifier: str) -> str:
    """Safely double-quote a DuckDB SQL identifier."""
    return '"' + identifier.replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    """Safely single-quote a DuckDB SQL string literal."""
    return "'" + value.replace("'", "''") + "'"
