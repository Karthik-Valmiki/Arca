"""S2: Pure DuckDB SQL clinical validation with fixed precedence and zero raw PII in audit."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import duckdb

from clinical.config import (
    ACTION_FLAG_KEPT,
    ACTION_FLAG_NULLIFIED,
    ACTION_QUARANTINE,
    CODE_REGEX,
    CONDITIONS_SPEC,
    DATE_TIMESTAMP_REGEX,
    MEDICATIONS_SPEC,
    OBSERVATIONS_SPEC,
    PATIENTS_SPEC,
    RULE_V1_BLANK_KEY,
    RULE_V2_CONFLICTING_PATIENT_ID,
    RULE_V3_ORPHAN_PATIENT,
    RULE_V4_INVALID_DATE,
    RULE_V5_DATE_OUT_OF_RANGE,
    RULE_V6_DEATHDATE,
    RULE_V6_STOP,
    RULE_V7A_POST_DEATH_START,
    RULE_V7B_POST_DEATH_STOP,
    RULE_V8_INVALID_NUMERIC_VALUE,
    RULE_V9_INVALID_CODE,
    RULE_V10_INVALID_OBS_TYPE,
    DatasetSpec,
    quote_ident,
    quote_literal,
)


@dataclass(frozen=True)
class ValidationStats:
    """Per-file S2 validation counts."""

    source_file: str
    quarantined: int
    valid_rows: int


def _is_blank(col_expr: str) -> str:
    return f"({col_expr} IS NULL OR TRIM({col_expr}) = '')"


def _is_valid_datetime(col_expr: str) -> str:
    return (
        f"({col_expr} IS NOT NULL "
        f"AND regexp_full_match({col_expr}, {quote_literal(DATE_TIMESTAMP_REGEX)}) "
        f"AND TRY_CAST(LEFT({col_expr}, 10) AS DATE) IS NOT NULL "
        f"AND (LENGTH({col_expr}) = 10 OR TRY_CAST(SUBSTRING({col_expr}, 12, 8) AS TIME) IS NOT NULL))"
    )


def _parse_date(col_expr: str) -> str:
    return (
        f"CASE WHEN {_is_valid_datetime(col_expr)} "
        f"THEN TRY_CAST(LEFT({col_expr}, 10) AS DATE) "
        f"ELSE NULL END"
    )


def _insert_audit_rows(
    con: duckdb.DuckDBPyConnection,
    source_table: str,
    source_file: str,
    where_clause: str,
    rule_code_expr: str,
    action: str,
    column_name_expr: str,
    reason_expr: str,
) -> None:
    con.execute(
        f"""
        INSERT INTO audit
        SELECT
            nextval('audit_id_seq'),
            {quote_literal(source_file)},
            source_row_num,
            {rule_code_expr},
            {quote_literal(action)},
            {column_name_expr},
            {reason_expr}
        FROM {source_table}
        WHERE {where_clause}
        ORDER BY source_row_num
        """
    )


def validate_patients(
    con: duckdb.DuckDBPyConnection,
    as_of_date: date,
) -> ValidationStats:
    """Validate raw_patients (V1, V2, V4, V5 quarantine; V6 deathdate flag)."""
    as_of_literal = quote_literal(as_of_date.isoformat())
    desc_rows = con.execute(f"DESCRIBE {PATIENTS_SPEC.raw_table}").fetchall()
    raw_data_cols = [row[0] for row in desc_rows if row[0] != "source_row_num"]
    struct_fields = ", ".join(
        f"{quote_literal(col)}: p.{quote_ident(col)}" for col in raw_data_cols
    )

    birth_parsed = _parse_date('p."BIRTHDATE"')
    death_parsed = _parse_date('p."DEATHDATE"')

    con.execute(
        f"""
        CREATE TEMP TABLE _s2_patients_classified AS
        WITH conflicting_ids AS (
            SELECT p."Id"
            FROM {PATIENTS_SPEC.raw_table} p
            WHERE NOT ({_is_blank('p."Id"')})
            GROUP BY p."Id"
            HAVING COUNT(DISTINCT {{{struct_fields}}}) > 1
        )
        SELECT
            p.*,
            {birth_parsed} AS parsed_birthdate,
            {death_parsed} AS _raw_parsed_deathdate,
            CASE
                WHEN {_is_blank('p."Id"')} THEN {quote_literal(RULE_V1_BLANK_KEY)}
                WHEN c."Id" IS NOT NULL THEN {quote_literal(RULE_V2_CONFLICTING_PATIENT_ID)}
                WHEN {_is_blank('p."BIRTHDATE"')} OR {birth_parsed} IS NULL THEN {quote_literal(RULE_V4_INVALID_DATE)}
                WHEN {birth_parsed} > CAST({as_of_literal} AS DATE) THEN {quote_literal(RULE_V5_DATE_OUT_OF_RANGE)}
                ELSE NULL
            END AS _quarantine_rule,
            CASE
                WHEN {_is_blank('p."Id"')} THEN 'Id'
                WHEN c."Id" IS NOT NULL THEN 'Id'
                WHEN {_is_blank('p."BIRTHDATE"')} OR {birth_parsed} IS NULL THEN 'BIRTHDATE'
                WHEN {birth_parsed} > CAST({as_of_literal} AS DATE) THEN 'BIRTHDATE'
                ELSE NULL
            END AS _quarantine_col,
            CASE
                WHEN {_is_blank('p."Id"')} THEN 'Blank required Id'
                WHEN c."Id" IS NOT NULL THEN 'Conflicting duplicate patient Id'
                WHEN {_is_blank('p."BIRTHDATE"')} OR {birth_parsed} IS NULL THEN 'Blank or invalid BIRTHDATE'
                WHEN {birth_parsed} > CAST({as_of_literal} AS DATE) THEN 'BIRTHDATE exceeds as-of date'
                ELSE NULL
            END AS _quarantine_reason,
            (
                NOT ({_is_blank('p."DEATHDATE"')})
                AND (
                    {death_parsed} IS NULL
                    OR {death_parsed} < {birth_parsed}
                    OR {death_parsed} > CAST({as_of_literal} AS DATE)
                )
            ) AS _v6_deathdate_invalid
        FROM {PATIENTS_SPEC.raw_table} p
        LEFT JOIN conflicting_ids c
            ON p."Id" = c."Id"
        """
    )

    _insert_audit_rows(
        con,
        source_table="_s2_patients_classified",
        source_file=PATIENTS_SPEC.filename,
        where_clause="_quarantine_rule IS NOT NULL",
        rule_code_expr="_quarantine_rule",
        action=ACTION_QUARANTINE,
        column_name_expr="_quarantine_col",
        reason_expr="_quarantine_reason",
    )

    _insert_audit_rows(
        con,
        source_table="_s2_patients_classified",
        source_file=PATIENTS_SPEC.filename,
        where_clause="_quarantine_rule IS NULL AND _v6_deathdate_invalid",
        rule_code_expr=quote_literal(RULE_V6_DEATHDATE),
        action=ACTION_FLAG_NULLIFIED,
        column_name_expr=quote_literal("DEATHDATE"),
        reason_expr=quote_literal("Invalid, pre-birth, or future DEATHDATE nullified"),
    )

    con.execute(
        f"""
        CREATE TABLE {PATIENTS_SPEC.valid_table} AS
        SELECT
            * EXCLUDE (
                _raw_parsed_deathdate,
                _quarantine_rule,
                _quarantine_col,
                _quarantine_reason,
                _v6_deathdate_invalid
            ),
            CASE
                WHEN _v6_deathdate_invalid THEN NULL
                ELSE _raw_parsed_deathdate
            END AS parsed_deathdate
        FROM _s2_patients_classified
        WHERE _quarantine_rule IS NULL
        """
    )

    quarantined, valid_rows = con.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN _quarantine_rule IS NOT NULL THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN _quarantine_rule IS NULL THEN 1 ELSE 0 END), 0)
        FROM _s2_patients_classified
        """
    ).fetchone()

    con.execute("DROP TABLE IF EXISTS _s2_patients_classified")

    # Deduplicated lookup so exact duplicate surviving patients never multiply child rows.
    con.execute(
        f"""
        CREATE TEMP TABLE _s2_valid_patient_lookup AS
        SELECT
            "Id",
            MIN(parsed_birthdate) AS patient_birthdate,
            MIN(parsed_deathdate) AS patient_deathdate
        FROM {PATIENTS_SPEC.valid_table}
        GROUP BY "Id"
        """
    )

    return ValidationStats(
        source_file=PATIENTS_SPEC.filename,
        quarantined=int(quarantined),
        valid_rows=int(valid_rows),
    )


def _validate_interval_events(
    con: duckdb.DuckDBPyConnection,
    spec: DatasetSpec,
    as_of_date: date,
) -> ValidationStats:
    """Validate conditions or medications (V1, V3, V4, V5 quarantine; V6, V7a, V7b flags)."""
    as_of_literal = quote_literal(as_of_date.isoformat())
    classified_table = f"_s2_{spec.name}_classified"
    start_parsed = _parse_date('r."START"')
    stop_parsed = _parse_date('r."STOP"')
    code_invalid = f"NOT regexp_full_match(TRIM(r.\"CODE\"), {quote_literal(CODE_REGEX)})"

    con.execute(
        f"""
        CREATE TEMP TABLE {classified_table} AS
        WITH base AS (
            SELECT
                r.*,
                vp."Id" AS _matched_patient_id,
                vp.patient_birthdate AS _patient_birthdate,
                vp.patient_deathdate AS _patient_deathdate,
                {start_parsed} AS parsed_start,
                {stop_parsed} AS _raw_parsed_stop,
                CASE
                    WHEN {_is_blank('r."PATIENT"')} THEN {quote_literal(RULE_V1_BLANK_KEY)}
                    WHEN {_is_blank('r."CODE"')} THEN {quote_literal(RULE_V1_BLANK_KEY)}
                    WHEN vp."Id" IS NULL THEN {quote_literal(RULE_V3_ORPHAN_PATIENT)}
                    WHEN {_is_blank('r."START"')} OR {start_parsed} IS NULL THEN {quote_literal(RULE_V4_INVALID_DATE)}
                    WHEN {start_parsed} < vp.patient_birthdate OR {start_parsed} > CAST({as_of_literal} AS DATE)
                        THEN {quote_literal(RULE_V5_DATE_OUT_OF_RANGE)}
                    WHEN {code_invalid} THEN {quote_literal(RULE_V9_INVALID_CODE)}
                    ELSE NULL
                END AS _quarantine_rule,
                CASE
                    WHEN {_is_blank('r."PATIENT"')} THEN 'PATIENT'
                    WHEN {_is_blank('r."CODE"')} THEN 'CODE'
                    WHEN vp."Id" IS NULL THEN 'PATIENT'
                    WHEN {_is_blank('r."START"')} OR {start_parsed} IS NULL THEN 'START'
                    WHEN {start_parsed} < vp.patient_birthdate OR {start_parsed} > CAST({as_of_literal} AS DATE)
                        THEN 'START'
                    WHEN {code_invalid} THEN 'CODE'
                    ELSE NULL
                END AS _quarantine_col,
                CASE
                    WHEN {_is_blank('r."PATIENT"')} THEN 'Blank required PATIENT'
                    WHEN {_is_blank('r."CODE"')} THEN 'Blank required CODE'
                    WHEN vp."Id" IS NULL THEN 'PATIENT not in valid_patients'
                    WHEN {_is_blank('r."START"')} OR {start_parsed} IS NULL THEN 'Blank or invalid START'
                    WHEN {start_parsed} < vp.patient_birthdate OR {start_parsed} > CAST({as_of_literal} AS DATE)
                        THEN 'START before BIRTHDATE or after as-of date'
                    WHEN {code_invalid} THEN 'Invalid CODE format'
                    ELSE NULL
                END AS _quarantine_reason,
                (
                    NOT ({_is_blank('r."STOP"')})
                    AND ({stop_parsed} IS NULL OR {stop_parsed} < {start_parsed})
                ) AS _v6_stop_invalid
            FROM {spec.raw_table} r
            LEFT JOIN _s2_valid_patient_lookup vp
                ON r."PATIENT" = vp."Id"
        )
        SELECT
            base.* EXCLUDE (_raw_parsed_stop, _matched_patient_id),
            CASE
                WHEN base._v6_stop_invalid THEN NULL
                ELSE base._raw_parsed_stop
            END AS parsed_stop
        FROM base
        """
    )

    _insert_audit_rows(
        con,
        source_table=classified_table,
        source_file=spec.filename,
        where_clause="_quarantine_rule IS NOT NULL",
        rule_code_expr="_quarantine_rule",
        action=ACTION_QUARANTINE,
        column_name_expr="_quarantine_col",
        reason_expr="_quarantine_reason",
    )

    _insert_audit_rows(
        con,
        source_table=classified_table,
        source_file=spec.filename,
        where_clause="_quarantine_rule IS NULL AND _v6_stop_invalid",
        rule_code_expr=quote_literal(RULE_V6_STOP),
        action=ACTION_FLAG_NULLIFIED,
        column_name_expr=quote_literal("STOP"),
        reason_expr=quote_literal("Invalid STOP or STOP before START nullified"),
    )

    _insert_audit_rows(
        con,
        source_table=classified_table,
        source_file=spec.filename,
        where_clause=(
            "_quarantine_rule IS NULL "
            "AND _patient_deathdate IS NOT NULL "
            "AND parsed_start > _patient_deathdate"
        ),
        rule_code_expr=quote_literal(RULE_V7A_POST_DEATH_START),
        action=ACTION_FLAG_KEPT,
        column_name_expr=quote_literal("START"),
        reason_expr=quote_literal("START after patient DEATHDATE"),
    )

    _insert_audit_rows(
        con,
        source_table=classified_table,
        source_file=spec.filename,
        where_clause=(
            "_quarantine_rule IS NULL "
            "AND _patient_deathdate IS NOT NULL "
            "AND parsed_stop IS NOT NULL "
            "AND parsed_stop > _patient_deathdate"
        ),
        rule_code_expr=quote_literal(RULE_V7B_POST_DEATH_STOP),
        action=ACTION_FLAG_KEPT,
        column_name_expr=quote_literal("STOP"),
        reason_expr=quote_literal("STOP after patient DEATHDATE"),
    )

    con.execute(
        f"""
        CREATE TABLE {spec.valid_table} AS
        SELECT
            * EXCLUDE (
                _patient_birthdate,
                _patient_deathdate,
                _quarantine_rule,
                _quarantine_col,
                _quarantine_reason,
                _v6_stop_invalid
            )
        FROM {classified_table}
        WHERE _quarantine_rule IS NULL
        """
    )

    quarantined, valid_rows = con.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE WHEN _quarantine_rule IS NOT NULL THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN _quarantine_rule IS NULL THEN 1 ELSE 0 END), 0)
        FROM {classified_table}
        """
    ).fetchone()

    con.execute(f"DROP TABLE IF EXISTS {classified_table}")

    return ValidationStats(
        source_file=spec.filename,
        quarantined=int(quarantined),
        valid_rows=int(valid_rows),
    )


def validate_observations(
    con: duckdb.DuckDBPyConnection,
    as_of_date: date,
) -> ValidationStats:
    """Validate raw_observations (V1, V3, V4, V5, V8 quarantine; V7a flag)."""
    as_of_literal = quote_literal(as_of_date.isoformat())
    date_parsed = _parse_date('r."DATE"')
    value_col = 'r."VALUE"'
    numeric_invalid = (
        "LOWER(TRIM(r.\"TYPE\")) = 'numeric' AND ("
        f"{_is_blank(value_col)} "
        "OR TRY_CAST(r.\"VALUE\" AS DOUBLE) IS NULL "
        "OR NOT isfinite(TRY_CAST(r.\"VALUE\" AS DOUBLE))"
        ")"
    )
    code_invalid = f"NOT regexp_full_match(TRIM(r.\"CODE\"), {quote_literal(CODE_REGEX)})"
    type_invalid = "LOWER(TRIM(COALESCE(r.\"TYPE\", ''))) NOT IN ('numeric', 'text')"

    con.execute(
        f"""
        CREATE TEMP TABLE _s2_observations_classified AS
        SELECT
            r.*,
            vp.patient_deathdate AS _patient_deathdate,
            {date_parsed} AS parsed_date,
            CASE
                WHEN {_is_blank('r."PATIENT"')} THEN {quote_literal(RULE_V1_BLANK_KEY)}
                WHEN {_is_blank('r."CODE"')} THEN {quote_literal(RULE_V1_BLANK_KEY)}
                WHEN vp."Id" IS NULL THEN {quote_literal(RULE_V3_ORPHAN_PATIENT)}
                WHEN {_is_blank('r."DATE"')} OR {date_parsed} IS NULL THEN {quote_literal(RULE_V4_INVALID_DATE)}
                WHEN {date_parsed} < vp.patient_birthdate OR {date_parsed} > CAST({as_of_literal} AS DATE)
                    THEN {quote_literal(RULE_V5_DATE_OUT_OF_RANGE)}
                WHEN {numeric_invalid} THEN {quote_literal(RULE_V8_INVALID_NUMERIC_VALUE)}
                WHEN {code_invalid} THEN {quote_literal(RULE_V9_INVALID_CODE)}
                WHEN {type_invalid} THEN {quote_literal(RULE_V10_INVALID_OBS_TYPE)}
                ELSE NULL
            END AS _quarantine_rule,
            CASE
                WHEN {_is_blank('r."PATIENT"')} THEN 'PATIENT'
                WHEN {_is_blank('r."CODE"')} THEN 'CODE'
                WHEN vp."Id" IS NULL THEN 'PATIENT'
                WHEN {_is_blank('r."DATE"')} OR {date_parsed} IS NULL THEN 'DATE'
                WHEN {date_parsed} < vp.patient_birthdate OR {date_parsed} > CAST({as_of_literal} AS DATE)
                    THEN 'DATE'
                WHEN {numeric_invalid} THEN 'VALUE'
                WHEN {code_invalid} THEN 'CODE'
                WHEN {type_invalid} THEN 'TYPE'
                ELSE NULL
            END AS _quarantine_col,
            CASE
                WHEN {_is_blank('r."PATIENT"')} THEN 'Blank required PATIENT'
                WHEN {_is_blank('r."CODE"')} THEN 'Blank required CODE'
                WHEN vp."Id" IS NULL THEN 'PATIENT not in valid_patients'
                WHEN {_is_blank('r."DATE"')} OR {date_parsed} IS NULL THEN 'Blank or invalid DATE'
                WHEN {date_parsed} < vp.patient_birthdate OR {date_parsed} > CAST({as_of_literal} AS DATE)
                    THEN 'DATE before BIRTHDATE or after as-of date'
                WHEN {numeric_invalid} THEN 'Blank, non-numeric, or non-finite VALUE for numeric observation'
                WHEN {code_invalid} THEN 'Invalid CODE format'
                WHEN {type_invalid} THEN 'Observation TYPE must be numeric or text'
                ELSE NULL
            END AS _quarantine_reason
        FROM {OBSERVATIONS_SPEC.raw_table} r
        LEFT JOIN _s2_valid_patient_lookup vp
            ON r."PATIENT" = vp."Id"
        """
    )

    _insert_audit_rows(
        con,
        source_table="_s2_observations_classified",
        source_file=OBSERVATIONS_SPEC.filename,
        where_clause="_quarantine_rule IS NOT NULL",
        rule_code_expr="_quarantine_rule",
        action=ACTION_QUARANTINE,
        column_name_expr="_quarantine_col",
        reason_expr="_quarantine_reason",
    )

    _insert_audit_rows(
        con,
        source_table="_s2_observations_classified",
        source_file=OBSERVATIONS_SPEC.filename,
        where_clause=(
            "_quarantine_rule IS NULL "
            "AND _patient_deathdate IS NOT NULL "
            "AND parsed_date > _patient_deathdate"
        ),
        rule_code_expr=quote_literal(RULE_V7A_POST_DEATH_START),
        action=ACTION_FLAG_KEPT,
        column_name_expr=quote_literal("DATE"),
        reason_expr=quote_literal("Observation DATE after patient DEATHDATE"),
    )

    con.execute(
        f"""
        CREATE TABLE {OBSERVATIONS_SPEC.valid_table} AS
        SELECT
            * EXCLUDE (
                _patient_deathdate,
                _quarantine_rule,
                _quarantine_col,
                _quarantine_reason
            )
        FROM _s2_observations_classified
        WHERE _quarantine_rule IS NULL
        """
    )

    quarantined, valid_rows = con.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN _quarantine_rule IS NOT NULL THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN _quarantine_rule IS NULL THEN 1 ELSE 0 END), 0)
        FROM _s2_observations_classified
        """
    ).fetchone()

    con.execute("DROP TABLE IF EXISTS _s2_observations_classified")

    return ValidationStats(
        source_file=OBSERVATIONS_SPEC.filename,
        quarantined=int(quarantined),
        valid_rows=int(valid_rows),
    )


def validate_all(
    con: duckdb.DuckDBPyConnection,
    as_of_date: date,
) -> dict[str, ValidationStats]:
    """Run S2 validation across all 4 staged datasets in dependency order."""
    results: dict[str, ValidationStats] = {}
    results[PATIENTS_SPEC.filename] = validate_patients(con, as_of_date)
    results[CONDITIONS_SPEC.filename] = _validate_interval_events(
        con, CONDITIONS_SPEC, as_of_date
    )
    results[MEDICATIONS_SPEC.filename] = _validate_interval_events(
        con, MEDICATIONS_SPEC, as_of_date
    )
    results[OBSERVATIONS_SPEC.filename] = validate_observations(con, as_of_date)
    con.execute("DROP TABLE IF EXISTS _s2_valid_patient_lookup")
    return results
