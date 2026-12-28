"""S3: Pure DuckDB SQL normalization (N1-N5, 2-tier drugs, U1-U5 units) and cohort funnel."""

from __future__ import annotations

from dataclasses import dataclass

import duckdb

from clinical.config import (
    ACTION_DUPLICATE_REMOVED,
    ACTION_FLAG_KEPT,
    ACTION_NORMALIZED,
    ACTION_QUARANTINE,
    CONDITIONS_SPEC,
    DERIVED_S2_COLUMNS,
    MEDICATIONS_SPEC,
    OBSERVATIONS_SPEC,
    PATIENTS_SPEC,
    RULE_N2_EXACT_DUPLICATE,
    RULE_N3_SEMANTIC_DUPLICATE,
    RULE_U1_HBA1C_BAD_UNIT,
    RULE_U1_HBA1C_CONVERTED,
    RULE_U1_HBA1C_OUT_OF_RANGE,
    RULE_U2_LIVER_BAD_UNIT,
    RULE_U2_UNIT_RELABELED,
    RULE_U3_GLOBULIN_BAD_UNIT,
    RULE_U3_GLOBULIN_CONVERTED,
    RULE_U3_GLOBULIN_RELABELED,
    RULE_U4_EGFR_BAD_UNIT,
    RULE_U4_EGFR_RELABELED,
    RULE_U5_MISSING_UNIT,
    RULE_U5_NON_MODAL_UNIT,
    DatasetSpec,
    quote_ident,
    quote_literal,
)
from clinical.drugs import TIER1_RXNORM, TIER2_REGEX, TIER_UNKNOWN, normalize_drug_pairs


@dataclass(frozen=True)
class NormalizationStats:
    """Per-file S3 normalization counts."""

    source_file: str
    duplicates_removed_s3: int
    quarantined_s3: int
    norm_rows: int


@dataclass(frozen=True)
class BlankSummary:
    """Aggregate deliberate blank counts (N4/N5) across norm_* tables."""

    patients_blank_deathdate: int
    conditions_blank_stop: int
    medications_blank_stop: int
    observations_blank_encounter: int
    observations_non_numeric_blank_units: int
    medications_blank_reasoncode: int
    medications_blank_reasondescription: int


@dataclass(frozen=True)
class DrugSummary:
    """Aggregate 2-tier drug normalization metrics."""

    distinct_pairs_total: int
    distinct_codes_total: int
    tier1_codes: int
    tier2_codes: int
    unknown_codes: int
    tier1_rows: int
    tier2_rows: int
    unknown_rows: int


@dataclass(frozen=True)
class GlobulinStats:
    """Before/after numeric value range for LOINC 10834-0 (Globulin)."""

    before_min: float | None
    before_max: float | None
    before_count: int
    after_min: float | None
    after_max: float | None
    after_unit: str | None
    after_count: int


@dataclass(frozen=True)
class CohortFunnel:
    """Research-question cohort funnel counts."""

    step1_diabetes_patients: int
    step2_with_metformin: int
    step3_adult_at_first_metformin: int
    step4_hba1c_gt_5_7_after_first_metformin: int


@dataclass(frozen=True)
class Phase2SummaryData:
    """All S3 normalization outputs and aggregate analytics."""

    per_file: dict[str, NormalizationStats]
    blanks: BlankSummary
    drugs: DrugSummary
    globulin: GlobulinStats
    cohort_funnel: CohortFunnel
    v7_sensitivity: CohortFunnel


def _append_audit_rows(
    con: duckdb.DuckDBPyConnection,
    source_table: str,
    source_file: str,
    where_clause: str,
    rule_code_expr: str,
    action_expr: str,
    column_name_expr: str,
    reason_expr: str,
) -> None:
    con.execute(
        f"""
        INSERT INTO audit
        SELECT
            COALESCE((SELECT MAX(audit_id) FROM audit), 0)
                + row_number() OVER (ORDER BY source_row_num),
            {quote_literal(source_file)},
            source_row_num,
            {rule_code_expr},
            {action_expr},
            {column_name_expr},
            {reason_expr}
        FROM {source_table}
        WHERE {where_clause}
        ORDER BY source_row_num
        """
    )


def _deduplicate_exact(
    con: duckdb.DuckDBPyConnection,
    spec: DatasetSpec,
    dest_temp_table: str,
) -> int:
    """N2: Partition by all raw CSV columns, keep lowest source_row_num, log removed."""
    desc_rows = con.execute(f"DESCRIBE {spec.valid_table}").fetchall()
    raw_cols = [row[0] for row in desc_rows if row[0] not in DERIVED_S2_COLUMNS]
    partition_expr = ", ".join(quote_ident(col) for col in raw_cols)

    ranked_table = f"_s3_n2_ranked_{spec.name}"
    con.execute(
        f"""
        CREATE TEMP TABLE {ranked_table} AS
        SELECT
            *,
            row_number() OVER (
                PARTITION BY {partition_expr}
                ORDER BY source_row_num ASC
            ) AS _n2_rn
        FROM {spec.valid_table}
        """
    )

    _append_audit_rows(
        con,
        source_table=ranked_table,
        source_file=spec.filename,
        where_clause="_n2_rn > 1",
        rule_code_expr=quote_literal(RULE_N2_EXACT_DUPLICATE),
        action_expr=quote_literal(ACTION_DUPLICATE_REMOVED),
        column_name_expr="NULL",
        reason_expr=quote_literal("Exact duplicate of an earlier row"),
    )

    removed_count = int(
        con.execute(
            f"SELECT COUNT(*) FROM {ranked_table} WHERE _n2_rn > 1"
        ).fetchone()[0]
    )

    con.execute(
        f"""
        CREATE TEMP TABLE {dest_temp_table} AS
        SELECT * EXCLUDE (_n2_rn)
        FROM {ranked_table}
        WHERE _n2_rn = 1
        """
    )
    con.execute(f"DROP TABLE IF EXISTS {ranked_table}")
    return removed_count


def _flag_semantic_duplicates(
    con: duckdb.DuckDBPyConnection,
    post_n2_table: str,
    spec: DatasetSpec,
    key_columns: tuple[str, ...],
) -> None:
    """N3: Flag semantic duplicates post-N2 without dropping rows."""
    partition_expr = ", ".join(quote_ident(col) for col in key_columns)
    sem_table = f"_s3_n3_sem_{spec.name}"

    con.execute(
        f"""
        CREATE TEMP TABLE {sem_table} AS
        SELECT
            source_row_num,
            row_number() OVER (
                PARTITION BY {partition_expr}
                ORDER BY source_row_num ASC
            ) AS _n3_rn
        FROM {post_n2_table}
        """
    )

    _append_audit_rows(
        con,
        source_table=sem_table,
        source_file=spec.filename,
        where_clause="_n3_rn > 1",
        rule_code_expr=quote_literal(RULE_N3_SEMANTIC_DUPLICATE),
        action_expr=quote_literal(ACTION_FLAG_KEPT),
        column_name_expr="NULL",
        reason_expr=quote_literal("Semantic duplicate of an earlier row"),
    )
    con.execute(f"DROP TABLE IF EXISTS {sem_table}")


def _normalize_patients(con: duckdb.DuckDBPyConnection) -> NormalizationStats:
    post_n2 = "_s3_post_n2_patients"
    dup_removed = _deduplicate_exact(con, PATIENTS_SPEC, post_n2)

    con.execute(
        f"""
        CREATE TABLE {PATIENTS_SPEC.norm_table} AS
        SELECT
            * EXCLUDE (parsed_birthdate, parsed_deathdate),
            parsed_birthdate AS birth_date,
            parsed_deathdate AS death_date
        FROM {post_n2}
        """
    )
    norm_rows = int(
        con.execute(f"SELECT COUNT(*) FROM {PATIENTS_SPEC.norm_table}").fetchone()[0]
    )
    con.execute(f"DROP TABLE IF EXISTS {post_n2}")

    return NormalizationStats(
        source_file=PATIENTS_SPEC.filename,
        duplicates_removed_s3=dup_removed,
        quarantined_s3=0,
        norm_rows=norm_rows,
    )


def _normalize_conditions(con: duckdb.DuckDBPyConnection) -> NormalizationStats:
    post_n2 = "_s3_post_n2_conditions"
    dup_removed = _deduplicate_exact(con, CONDITIONS_SPEC, post_n2)
    _flag_semantic_duplicates(
        con, post_n2, CONDITIONS_SPEC, ("PATIENT", "CODE", "START", "STOP")
    )

    con.execute(
        f"""
        CREATE TABLE {CONDITIONS_SPEC.norm_table} AS
        SELECT
            * EXCLUDE (parsed_start, parsed_stop),
            parsed_start AS start_date,
            parsed_stop AS stop_date
        FROM {post_n2}
        """
    )
    norm_rows = int(
        con.execute(f"SELECT COUNT(*) FROM {CONDITIONS_SPEC.norm_table}").fetchone()[0]
    )
    con.execute(f"DROP TABLE IF EXISTS {post_n2}")

    return NormalizationStats(
        source_file=CONDITIONS_SPEC.filename,
        duplicates_removed_s3=dup_removed,
        quarantined_s3=0,
        norm_rows=norm_rows,
    )


def _normalize_medications(
    con: duckdb.DuckDBPyConnection,
) -> tuple[NormalizationStats, DrugSummary]:
    post_n2 = "_s3_post_n2_medications"
    dup_removed = _deduplicate_exact(con, MEDICATIONS_SPEC, post_n2)
    _flag_semantic_duplicates(
        con, post_n2, MEDICATIONS_SPEC, ("PATIENT", "CODE", "START", "STOP")
    )

    distinct_pairs = con.execute(
        f'SELECT DISTINCT TRIM("CODE"), "DESCRIPTION" FROM {post_n2}'
    ).fetchall()
    drug_results = normalize_drug_pairs(distinct_pairs)

    con.execute(
        """
        CREATE TEMP TABLE _s3_drug_lookup (
            code_trimmed VARCHAR,
            description VARCHAR,
            generic_name VARCHAR,
            generic_ingredients VARCHAR[],
            drug_norm_tier VARCHAR,
            audit_rule_code VARCHAR
        )
        """
    )
    if drug_results:
        con.executemany(
            "INSERT INTO _s3_drug_lookup VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    res.code_trimmed,
                    res.description,
                    res.generic_name,
                    res.generic_ingredients,
                    res.drug_norm_tier,
                    res.audit_rule_code,
                )
                for res in drug_results
            ],
        )

    con.execute(
        f"""
        CREATE TEMP TABLE _s3_meds_joined AS
        SELECT
            m.* EXCLUDE (parsed_start, parsed_stop),
            m.parsed_start AS start_date,
            m.parsed_stop AS stop_date,
            COALESCE(d.generic_name, 'unknown') AS generic_name,
            COALESCE(d.generic_ingredients, CAST([] AS VARCHAR[])) AS generic_ingredients,
            COALESCE(d.drug_norm_tier, {quote_literal(TIER_UNKNOWN)}) AS drug_norm_tier,
            d.audit_rule_code AS _drug_audit_rule
        FROM {post_n2} m
        LEFT JOIN _s3_drug_lookup d
            ON TRIM(m."CODE") IS NOT DISTINCT FROM d.code_trimmed
            AND m."DESCRIPTION" IS NOT DISTINCT FROM d.description
        """
    )

    _append_audit_rows(
        con,
        source_table="_s3_meds_joined",
        source_file=MEDICATIONS_SPEC.filename,
        where_clause="_drug_audit_rule IS NOT NULL",
        rule_code_expr="_drug_audit_rule",
        action_expr=quote_literal(ACTION_FLAG_KEPT),
        column_name_expr=quote_literal("DESCRIPTION"),
        reason_expr=(
            "CASE WHEN _drug_audit_rule = 'N_DRUG_UNKNOWN' "
            "THEN 'Drug description yielded empty generic ingredients' "
            "WHEN _drug_audit_rule = 'N_DRUG_CODE_DESC_MISMATCH' "
            "THEN 'Medication CODE disagrees with DESCRIPTION; normalized from DESCRIPTION' "
            "ELSE 'Drug normalized via Tier 2 regex fallback' END"
        ),
    )

    con.execute(
        f"""
        CREATE TABLE {MEDICATIONS_SPEC.norm_table} AS
        SELECT * EXCLUDE (_drug_audit_rule)
        FROM _s3_meds_joined
        """
    )

    norm_rows = int(
        con.execute(f"SELECT COUNT(*) FROM {MEDICATIONS_SPEC.norm_table}").fetchone()[0]
    )

    code_tiers: dict[str, str] = {}
    for res in drug_results:
        code_tiers[res.code_trimmed] = res.drug_norm_tier

    tier1_rows, tier2_rows, unknown_rows = con.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE WHEN drug_norm_tier = {quote_literal(TIER1_RXNORM)} THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN drug_norm_tier = {quote_literal(TIER2_REGEX)} THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN drug_norm_tier = {quote_literal(TIER_UNKNOWN)} THEN 1 ELSE 0 END), 0)
        FROM {MEDICATIONS_SPEC.norm_table}
        """
    ).fetchone()

    drug_summary = DrugSummary(
        distinct_pairs_total=len(drug_results),
        distinct_codes_total=len(code_tiers),
        tier1_codes=sum(1 for t in code_tiers.values() if t == TIER1_RXNORM),
        tier2_codes=sum(1 for t in code_tiers.values() if t == TIER2_REGEX),
        unknown_codes=sum(1 for t in code_tiers.values() if t == TIER_UNKNOWN),
        tier1_rows=int(tier1_rows),
        tier2_rows=int(tier2_rows),
        unknown_rows=int(unknown_rows),
    )

    con.execute("DROP TABLE IF EXISTS _s3_meds_joined")
    con.execute("DROP TABLE IF EXISTS _s3_drug_lookup")
    con.execute(f"DROP TABLE IF EXISTS {post_n2}")

    return (
        NormalizationStats(
            source_file=MEDICATIONS_SPEC.filename,
            duplicates_removed_s3=dup_removed,
            quarantined_s3=0,
            norm_rows=norm_rows,
        ),
        drug_summary,
    )


def _normalize_observations(
    con: duckdb.DuckDBPyConnection,
) -> tuple[NormalizationStats, GlobulinStats]:
    post_n2 = "_s3_post_n2_observations"
    dup_removed = _deduplicate_exact(con, OBSERVATIONS_SPEC, post_n2)
    _flag_semantic_duplicates(
        con, post_n2, OBSERVATIONS_SPEC, ("PATIENT", "DATE", "CODE", "VALUE", "UNITS")
    )

    glob_before_min, glob_before_max, glob_before_cnt = con.execute(
        f"""
        SELECT
            MIN(TRY_CAST("VALUE" AS DOUBLE)),
            MAX(TRY_CAST("VALUE" AS DOUBLE)),
            COUNT(*)
        FROM {post_n2}
        WHERE TRIM("CODE") = '10834-0'
          AND COALESCE(LOWER(TRIM("TYPE")) = 'numeric', FALSE)
        """
    ).fetchone()

    # Compute U5 modal unit per unknown numeric code post-N2.
    con.execute(
        f"""
        CREATE TEMP TABLE _s3_u5_modal_units AS
        WITH unit_counts AS (
            SELECT
                TRIM("CODE") AS code_trimmed,
                TRIM("UNITS") AS unit_trimmed,
                COUNT(*) AS cnt
            FROM {post_n2}
            WHERE COALESCE(LOWER(TRIM("TYPE")) = 'numeric', FALSE)
              AND TRIM("CODE") NOT IN ('4548-4', '6768-6', '1742-6', '1920-8', '10834-0', '33914-3')
              AND "UNITS" IS NOT NULL
              AND TRIM("UNITS") != ''
            GROUP BY 1, 2
        ),
        ranked AS (
            SELECT
                code_trimmed,
                unit_trimmed,
                row_number() OVER (
                    PARTITION BY code_trimmed
                    ORDER BY cnt DESC, unit_trimmed ASC
                ) AS rn
            FROM unit_counts
        )
        SELECT code_trimmed, unit_trimmed AS modal_unit
        FROM ranked
        WHERE rn = 1
        """
    )

    con.execute(
        f"""
        CREATE TEMP TABLE _s3_obs_classified AS
        WITH prep AS (
            SELECT
                o.*,
                TRIM(o."CODE") AS _code_t,
                COALESCE(LOWER(TRIM(o."TYPE")) = 'numeric', FALSE) AS _is_num,
                TRY_CAST(o."VALUE" AS DOUBLE) AS _num_val,
                NULLIF(TRIM(o."UNITS"), '') AS _unit_t,
                m.modal_unit AS _modal_unit
            FROM {post_n2} o
            LEFT JOIN _s3_u5_modal_units m
                ON TRIM(o."CODE") = m.code_trimmed
        ),
        prep2 AS (
            SELECT
                prep.*,
                CASE
                    WHEN _code_t = '4548-4' AND _is_num AND LOWER(COALESCE(_unit_t, '')) = 'mmol/mol'
                        THEN 0.09148 * _num_val + 2.152
                    WHEN _code_t = '10834-0' AND _is_num AND _unit_t = 'g/L' AND _num_val >= 10.0
                        THEN _num_val / 10.0
                    WHEN _is_num THEN _num_val
                    ELSE NULL
                END AS _canonical_val
            FROM prep
        )
        SELECT
            prep2.* EXCLUDE (_code_t, _is_num, _num_val, _unit_t, _modal_unit, _canonical_val),
            _is_num AS is_numeric,
            _canonical_val AS canonical_value,
            CASE
                WHEN NOT _is_num THEN NULL
                WHEN _code_t = '4548-4' THEN '%'
                WHEN _code_t IN ('6768-6', '1742-6', '1920-8') THEN 'U/L'
                WHEN _code_t = '10834-0' THEN 'g/dL'
                WHEN _code_t = '33914-3' THEN 'mL/min/{{1.73_m2}}'
                ELSE _modal_unit
            END AS canonical_unit,
            CASE
                WHEN _code_t = '4548-4' AND _is_num AND LOWER(COALESCE(_unit_t, '')) = 'mmol/mol'
                    THEN {quote_literal(RULE_U1_HBA1C_CONVERTED)}
                WHEN _code_t IN ('6768-6', '1742-6', '1920-8') AND _is_num AND _unit_t = '[iU]/L'
                    THEN {quote_literal(RULE_U2_UNIT_RELABELED)}
                WHEN _code_t = '10834-0' AND _is_num AND _unit_t = 'g/L' AND _num_val < 10.0
                    THEN {quote_literal(RULE_U3_GLOBULIN_RELABELED)}
                WHEN _code_t = '10834-0' AND _is_num AND _unit_t = 'g/L' AND _num_val >= 10.0
                    THEN {quote_literal(RULE_U3_GLOBULIN_CONVERTED)}
                WHEN _code_t = '33914-3' AND _is_num AND _unit_t = 'mL/min'
                    THEN {quote_literal(RULE_U4_EGFR_RELABELED)}
                ELSE NULL
            END AS unit_norm_rule,
            CASE
                WHEN _code_t = '4548-4' AND (NOT _is_num OR (_unit_t IS NULL OR (_unit_t != '%' AND LOWER(_unit_t) != 'mmol/mol')))
                    THEN {quote_literal(RULE_U1_HBA1C_BAD_UNIT)}
                WHEN _code_t = '4548-4' AND _is_num AND (_canonical_val <= 0 OR _canonical_val > 25.0)
                    THEN {quote_literal(RULE_U1_HBA1C_OUT_OF_RANGE)}
                WHEN NOT _is_num THEN NULL
                WHEN _code_t IN ('6768-6', '1742-6', '1920-8') AND COALESCE(_unit_t, '') NOT IN ('U/L', '[iU]/L')
                    THEN {quote_literal(RULE_U2_LIVER_BAD_UNIT)}
                WHEN _code_t = '10834-0' AND COALESCE(_unit_t, '') NOT IN ('g/L', 'g/dL')
                    THEN {quote_literal(RULE_U3_GLOBULIN_BAD_UNIT)}
                WHEN _code_t = '33914-3' AND COALESCE(_unit_t, '') NOT IN ('mL/min/{{1.73_m2}}', 'mL/min')
                    THEN {quote_literal(RULE_U4_EGFR_BAD_UNIT)}
                WHEN _code_t NOT IN ('4548-4', '6768-6', '1742-6', '1920-8', '10834-0', '33914-3')
                     AND _modal_unit IS NOT NULL
                     AND _unit_t IS NULL
                    THEN {quote_literal(RULE_U5_MISSING_UNIT)}
                WHEN _code_t NOT IN ('4548-4', '6768-6', '1742-6', '1920-8', '10834-0', '33914-3')
                     AND _modal_unit IS NOT NULL
                     AND _unit_t != _modal_unit
                    THEN {quote_literal(RULE_U5_NON_MODAL_UNIT)}
                ELSE NULL
            END AS _quarantine_rule,
            CASE
                WHEN _code_t = '4548-4' AND NOT _is_num
                    THEN 'Non-numeric HbA1c observation quarantined'
                WHEN _code_t = '4548-4' AND _is_num AND (_unit_t IS NULL OR (_unit_t != '%' AND LOWER(_unit_t) != 'mmol/mol'))
                    THEN 'Unexpected or blank unit for HbA1c 4548-4'
                WHEN _code_t = '4548-4' AND _is_num AND (_canonical_val <= 0 OR _canonical_val > 25.0)
                    THEN 'HbA1c value <= 0 or > 25 % after conversion'
                WHEN _code_t IN ('6768-6', '1742-6', '1920-8')
                    THEN 'Unexpected or blank unit for liver enzyme'
                WHEN _code_t = '10834-0'
                    THEN 'Unexpected or blank unit for Globulin 10834-0'
                WHEN _code_t = '33914-3'
                    THEN 'Unexpected or blank unit for eGFR 33914-3'
                WHEN _modal_unit IS NOT NULL AND _unit_t IS NULL
                    THEN 'Missing unit for numeric observation with modal unit'
                WHEN _modal_unit IS NOT NULL AND _unit_t != _modal_unit
                    THEN 'Non-modal unit for numeric observation'
                ELSE NULL
            END AS _quarantine_reason
        FROM prep2
        """
    )

    _append_audit_rows(
        con,
        source_table="_s3_obs_classified",
        source_file=OBSERVATIONS_SPEC.filename,
        where_clause="_quarantine_rule IS NOT NULL",
        rule_code_expr="_quarantine_rule",
        action_expr=quote_literal(ACTION_QUARANTINE),
        column_name_expr=(
            f"CASE WHEN _quarantine_rule = {quote_literal(RULE_U1_HBA1C_OUT_OF_RANGE)} "
            "THEN 'VALUE' ELSE 'UNITS' END"
        ),
        reason_expr="_quarantine_reason",
    )

    _append_audit_rows(
        con,
        source_table="_s3_obs_classified",
        source_file=OBSERVATIONS_SPEC.filename,
        where_clause="_quarantine_rule IS NULL AND unit_norm_rule IS NOT NULL",
        rule_code_expr="unit_norm_rule",
        action_expr=(
            f"CASE WHEN unit_norm_rule IN ({quote_literal(RULE_U4_EGFR_RELABELED)}, {quote_literal(RULE_U3_GLOBULIN_RELABELED)}) "
            f"THEN {quote_literal(ACTION_FLAG_KEPT)} "
            f"ELSE {quote_literal(ACTION_NORMALIZED)} END"
        ),
        column_name_expr=quote_literal("UNITS"),
        reason_expr=(
            f"CASE "
            f"WHEN unit_norm_rule = {quote_literal(RULE_U1_HBA1C_CONVERTED)} "
            "THEN 'Converted HbA1c from mmol/mol to %' "
            f"WHEN unit_norm_rule = {quote_literal(RULE_U2_UNIT_RELABELED)} "
            "THEN 'Relabeled [iU]/L to U/L' "
            f"WHEN unit_norm_rule = {quote_literal(RULE_U3_GLOBULIN_RELABELED)} "
            "THEN 'Relabeled Globulin < 10 from g/L to g/dL' "
            f"WHEN unit_norm_rule = {quote_literal(RULE_U3_GLOBULIN_CONVERTED)} "
            "THEN 'Converted Globulin >= 10 from g/L to g/dL' "
            f"WHEN unit_norm_rule = {quote_literal(RULE_U4_EGFR_RELABELED)} "
            "THEN 'Relabeled mL/min to mL/min/{1.73_m2}' "
            "ELSE 'Unit normalized' END"
        ),
    )

    con.execute(
        f"""
        CREATE TABLE {OBSERVATIONS_SPEC.norm_table} AS
        SELECT
            * EXCLUDE (parsed_date, _quarantine_rule, _quarantine_reason),
            parsed_date AS obs_date
        FROM _s3_obs_classified
        WHERE _quarantine_rule IS NULL
        """
    )

    quarantined_s3, norm_rows = con.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN _quarantine_rule IS NOT NULL THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN _quarantine_rule IS NULL THEN 1 ELSE 0 END), 0)
        FROM _s3_obs_classified
        """
    ).fetchone()

    glob_after_min, glob_after_max, glob_after_unit, glob_after_cnt = con.execute(
        f"""
        SELECT
            MIN(canonical_value),
            MAX(canonical_value),
            MIN(canonical_unit),
            COUNT(*)
        FROM {OBSERVATIONS_SPEC.norm_table}
        WHERE TRIM("CODE") = '10834-0' AND is_numeric
        """
    ).fetchone()

    con.execute("DROP TABLE IF EXISTS _s3_obs_classified")
    con.execute("DROP TABLE IF EXISTS _s3_u5_modal_units")
    con.execute(f"DROP TABLE IF EXISTS {post_n2}")

    return (
        NormalizationStats(
            source_file=OBSERVATIONS_SPEC.filename,
            duplicates_removed_s3=dup_removed,
            quarantined_s3=int(quarantined_s3),
            norm_rows=int(norm_rows),
        ),
        GlobulinStats(
            before_min=float(glob_before_min) if glob_before_min is not None else None,
            before_max=float(glob_before_max) if glob_before_max is not None else None,
            before_count=int(glob_before_cnt),
            after_min=float(glob_after_min) if glob_after_min is not None else None,
            after_max=float(glob_after_max) if glob_after_max is not None else None,
            after_unit=glob_after_unit,
            after_count=int(glob_after_cnt),
        ),
    )


def _compute_blank_summary(con: duckdb.DuckDBPyConnection) -> BlankSummary:
    p_blank_death = con.execute(
        f"""
        SELECT COUNT(*) FROM {PATIENTS_SPEC.norm_table}
        WHERE "DEATHDATE" IS NULL OR TRIM("DEATHDATE") = ''
        """
    ).fetchone()[0]
    c_blank_stop = con.execute(
        f"""
        SELECT COUNT(*) FROM {CONDITIONS_SPEC.norm_table}
        WHERE "STOP" IS NULL OR TRIM("STOP") = ''
        """
    ).fetchone()[0]
    m_blank_stop, m_blank_rc, m_blank_rd = con.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE WHEN "STOP" IS NULL OR TRIM("STOP") = '' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN "REASONCODE" IS NULL OR TRIM("REASONCODE") = '' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN "REASONDESCRIPTION" IS NULL OR TRIM("REASONDESCRIPTION") = '' THEN 1 ELSE 0 END), 0)
        FROM {MEDICATIONS_SPEC.norm_table}
        """
    ).fetchone()
    o_blank_enc, o_nonnum_blank_units = con.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE WHEN "ENCOUNTER" IS NULL OR TRIM("ENCOUNTER") = '' THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN NOT is_numeric AND ("UNITS" IS NULL OR TRIM("UNITS") = '') THEN 1 ELSE 0 END), 0)
        FROM {OBSERVATIONS_SPEC.norm_table}
        """
    ).fetchone()

    return BlankSummary(
        patients_blank_deathdate=int(p_blank_death),
        conditions_blank_stop=int(c_blank_stop),
        medications_blank_stop=int(m_blank_stop),
        observations_blank_encounter=int(o_blank_enc),
        observations_non_numeric_blank_units=int(o_nonnum_blank_units),
        medications_blank_reasoncode=int(m_blank_rc),
        medications_blank_reasondescription=int(m_blank_rd),
    )


def _compute_cohort_funnel(
    con: duckdb.DuckDBPyConnection,
    exclude_v7a_post_death: bool,
) -> CohortFunnel:
    med_filter = ""
    obs_filter = ""
    if exclude_v7a_post_death:
        med_filter = """
            AND m.source_row_num NOT IN (
                SELECT source_row_num FROM audit
                WHERE source_file = 'medications.csv'
                  AND rule_code = 'V7A_POST_DEATH_START'
            )
        """
        obs_filter = """
            AND o.source_row_num NOT IN (
                SELECT source_row_num FROM audit
                WHERE source_file = 'observations.csv'
                  AND rule_code = 'V7A_POST_DEATH_START'
            )
        """

    s1, s2, s3, s4 = con.execute(
        f"""
        WITH step1_diabetes AS (
            SELECT DISTINCT "PATIENT" AS patient_id
            FROM {CONDITIONS_SPEC.norm_table}
            WHERE TRIM("CODE") = '44054006'
        ),
        step2_metformin AS (
            SELECT
                s1.patient_id,
                MIN(m.start_date) AS first_met_date
            FROM step1_diabetes s1
            JOIN {MEDICATIONS_SPEC.norm_table} m
                ON m."PATIENT" = s1.patient_id
            WHERE list_contains(m.generic_ingredients, 'metformin')
                {med_filter}
            GROUP BY s1.patient_id
        ),
        step3_adult AS (
            SELECT
                s2.patient_id,
                s2.first_met_date
            FROM step2_metformin s2
            JOIN {PATIENTS_SPEC.norm_table} p
                ON p."Id" = s2.patient_id
            WHERE (
                date_diff('year', p.birth_date, s2.first_met_date)
                - CASE
                    WHEN month(s2.first_met_date) < month(p.birth_date)
                      OR (month(s2.first_met_date) = month(p.birth_date)
                          AND day(s2.first_met_date) < day(p.birth_date))
                    THEN 1 ELSE 0
                  END
            ) >= 18
        ),
        step4_hba1c AS (
            SELECT DISTINCT s3.patient_id
            FROM step3_adult s3
            JOIN {OBSERVATIONS_SPEC.norm_table} o
                ON o."PATIENT" = s3.patient_id
            WHERE TRIM(o."CODE") = '4548-4'
              AND o.canonical_unit = '%'
              AND o.canonical_value > 5.7
              AND o.obs_date > s3.first_met_date
              {obs_filter}
        )
        SELECT
            (SELECT COUNT(*) FROM step1_diabetes),
            (SELECT COUNT(*) FROM step2_metformin),
            (SELECT COUNT(*) FROM step3_adult),
            (SELECT COUNT(*) FROM step4_hba1c)
        """
    ).fetchone()

    return CohortFunnel(
        step1_diabetes_patients=int(s1),
        step2_with_metformin=int(s2),
        step3_adult_at_first_metformin=int(s3),
        step4_hba1c_gt_5_7_after_first_metformin=int(s4),
    )


def normalize_all(con: duckdb.DuckDBPyConnection) -> Phase2SummaryData:
    """Run S3 normalization across all 4 validated datasets and compute analytics."""
    per_file: dict[str, NormalizationStats] = {}
    per_file[PATIENTS_SPEC.filename] = _normalize_patients(con)
    per_file[CONDITIONS_SPEC.filename] = _normalize_conditions(con)
    med_stats, drug_summary = _normalize_medications(con)
    per_file[MEDICATIONS_SPEC.filename] = med_stats
    obs_stats, globulin_stats = _normalize_observations(con)
    per_file[OBSERVATIONS_SPEC.filename] = obs_stats

    blanks = _compute_blank_summary(con)
    cohort_funnel = _compute_cohort_funnel(con, exclude_v7a_post_death=False)
    v7_sensitivity = _compute_cohort_funnel(con, exclude_v7a_post_death=True)

    return Phase2SummaryData(
        per_file=per_file,
        blanks=blanks,
        drugs=drug_summary,
        globulin=globulin_stats,
        cohort_funnel=cohort_funnel,
        v7_sensitivity=v7_sensitivity,
    )
