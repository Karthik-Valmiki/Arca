"""Parameterized DuckDB query layer and <10 small-cell suppression guard."""

from __future__ import annotations

import duckdb

from clinical.config import SUPPRESSION_THRESHOLD
from clinical.schemas import (
    AuditSummaryResponse,
    AuditSummaryRow,
    CohortQueryRequest,
    CountResponse,
    LabFilter,
    ResearchQuestionResponse,
)

SUPPRESSION_REASON = (
    f"Count suppressed for privacy (fewer than {SUPPRESSION_THRESHOLD} matching patients)."
)

OPERATOR_SQL: dict[str, str] = {
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
}

RESEARCH_QUESTION_TEXT = (
    "Count of distinct patients with diabetes (SNOMED 44054006) prescribed metformin "
    "at exact calendar age >= 18 who had HbA1c (LOINC 4548-4) > 5.7% strictly after "
    "their first metformin start_date."
)


def apply_suppression(count: int) -> CountResponse:
    """Enforce identical suppression output for counts < SUPPRESSION_THRESHOLD (including 0)."""
    if count < SUPPRESSION_THRESHOLD:
        return CountResponse(
            suppressed=True,
            patient_count=None,
            reason=SUPPRESSION_REASON,
        )
    return CountResponse(
        suppressed=False,
        patient_count=count,
        reason=None,
    )


def count_cohort(
    cursor: duckdb.DuckDBPyConnection,
    req: CohortQueryRequest,
) -> CountResponse:
    """Execute a 100% parameterized aggregate cohort count against clean.duckdb."""
    ctes: list[str] = []
    params: list[object] = []
    active_tables: list[str] = []

    if req.diagnosis_code is not None:
        if req.min_age is not None and req.drug_ingredient is None:
            ctes.append(
                """
                _diag_first AS (
                    SELECT patient_token, MIN(start_date) AS first_diag_date
                    FROM conditions
                    WHERE TRIM(code) = ?
                    GROUP BY patient_token
                ),
                diag_patients AS (
                    SELECT df.patient_token
                    FROM _diag_first df
                    JOIN conditions c
                      ON c.patient_token = df.patient_token
                     AND c.start_date = df.first_diag_date
                    WHERE TRIM(c.code) = ?
                    GROUP BY df.patient_token
                    HAVING MIN(c.age_at_event) >= ?
                )
                """
            )
            params.extend([req.diagnosis_code, req.diagnosis_code, req.min_age])
        else:
            ctes.append(
                """
                diag_patients AS (
                    SELECT DISTINCT patient_token
                    FROM conditions
                    WHERE TRIM(code) = ?
                )
                """
            )
            params.append(req.diagnosis_code)
        active_tables.append("diag_patients")

    if req.drug_ingredient is not None:
        if req.min_age is not None:
            ctes.append(
                """
                _drug_first AS (
                    SELECT patient_token, MIN(start_date) AS first_drug_date
                    FROM medications
                    WHERE list_contains(generic_ingredients, ?)
                    GROUP BY patient_token
                ),
                drug_patients AS (
                    SELECT df.patient_token, df.first_drug_date
                    FROM _drug_first df
                    JOIN medications m
                      ON m.patient_token = df.patient_token
                     AND m.start_date = df.first_drug_date
                    WHERE list_contains(m.generic_ingredients, ?)
                    GROUP BY df.patient_token, df.first_drug_date
                    HAVING MIN(m.age_at_event) >= ?
                )
                """
            )
            params.extend([req.drug_ingredient, req.drug_ingredient, req.min_age])
        else:
            ctes.append(
                """
                drug_patients AS (
                    SELECT patient_token, MIN(start_date) AS first_drug_date
                    FROM medications
                    WHERE list_contains(generic_ingredients, ?)
                    GROUP BY patient_token
                )
                """
            )
            params.append(req.drug_ingredient)
        active_tables.append("drug_patients")

    if req.lab is not None:
        op_sql = OPERATOR_SQL[req.lab.operator]
        lab_clauses = [
            "TRIM(o.code) = ?",
            "o.is_numeric = true",
            "o.canonical_value IS NOT NULL",
            f"o.canonical_value {op_sql} ?",
        ]
        lab_params: list[object] = [req.lab.code, req.lab.value]

        if req.lab.unit is not None:
            lab_clauses.append("o.canonical_unit = ?")
            lab_params.append(req.lab.unit)

        if req.min_age is not None and req.drug_ingredient is None and req.diagnosis_code is None:
            lab_clauses.append("o.age_at_event >= ?")
            lab_params.append(req.min_age)

        join_drug = ""
        if req.lab.after_first_drug:
            join_drug = "JOIN drug_patients dp ON o.patient_token = dp.patient_token"
            lab_clauses.append("o.obs_date > dp.first_drug_date")

        where_sql = " AND ".join(lab_clauses)
        ctes.append(
            f"""
            lab_patients AS (
                SELECT DISTINCT o.patient_token
                FROM observations o
                {join_drug}
                WHERE {where_sql}
            )
            """
        )
        params.extend(lab_params)
        active_tables.append("lab_patients")

    cte_sql = ",\n".join(ctes)
    base_tbl = active_tables[0]
    joins_sql = "\n".join(
        f"JOIN {tbl} AS j{idx} ON base.patient_token = j{idx}.patient_token"
        for idx, tbl in enumerate(active_tables[1:], start=1)
    )
    sql = f"""
        WITH {cte_sql}
        SELECT COUNT(DISTINCT base.patient_token)
        FROM {base_tbl} AS base
        {joins_sql}
    """
    raw_count = int(cursor.execute(sql, params).fetchone()[0])
    return apply_suppression(raw_count)


def build_research_question_request() -> CohortQueryRequest:
    """Canonical CohortQueryRequest for the primary clinical research question."""
    return CohortQueryRequest(
        diagnosis_code="44054006",
        drug_ingredient="metformin",
        min_age=18,
        lab=LabFilter(
            code="4548-4",
            operator=">",
            value=5.7,
            unit="%",
            after_first_drug=True,
        ),
    )


def run_research_question(cursor: duckdb.DuckDBPyConnection) -> ResearchQuestionResponse:
    """Execute the primary research question query without any hardcoded counts."""
    req = build_research_question_request()
    result = count_cohort(cursor, req)
    assert req.lab is not None
    return ResearchQuestionResponse(
        question=RESEARCH_QUESTION_TEXT,
        filters_applied={
            "diagnosis_code": req.diagnosis_code,
            "drug_ingredient": req.drug_ingredient,
            "min_age": req.min_age,
            "lab_code": req.lab.code,
            "lab_operator": req.lab.operator,
            "lab_value": req.lab.value,
            "lab_unit": req.lab.unit,
            "lab_after_first_drug": req.lab.after_first_drug,
        },
        result=result,
    )


def fetch_run_metadata(cursor: duckdb.DuckDBPyConnection) -> dict[str, str]:
    """Read key-value deterministic run_metadata from clean.duckdb."""
    rows = cursor.execute("SELECT key, value FROM run_metadata ORDER BY key").fetchall()
    return {str(k): str(v) for k, v in rows}


def fetch_health_status(cursor: duckdb.DuckDBPyConnection) -> tuple[bool, bool | None, str | None]:
    """Verify read-only DB responsiveness and extract dates_shifted/as_of."""
    cursor.execute("SELECT 1").fetchone()
    meta = fetch_run_metadata(cursor)
    shifted_raw = meta.get("dates_shifted")
    dates_shifted: bool | None = None
    if shifted_raw == "true":
        dates_shifted = True
    elif shifted_raw == "false":
        dates_shifted = False
    return True, dates_shifted, meta.get("as_of")


def fetch_audit_summary(cursor: duckdb.DuckDBPyConnection) -> AuditSummaryResponse:
    """Return grouped audit counts and run_metadata (never row numbers or audit_id)."""
    meta = fetch_run_metadata(cursor)
    rows = cursor.execute(
        """
        SELECT source_file, rule_code, action, COUNT(*) AS cnt
        FROM audit
        GROUP BY source_file, rule_code, action
        ORDER BY source_file, rule_code, action
        """
    ).fetchall()
    summary = [
        AuditSummaryRow(
            source_file=str(r[0]),
            rule_code=str(r[1]),
            action=str(r[2]),
            count=int(r[3]),
        )
        for r in rows
    ]
    total = sum(item.count for item in summary)
    return AuditSummaryResponse(
        total_audit_rows=total,
        run_metadata=meta,
        summary=summary,
    )
