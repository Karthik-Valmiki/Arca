"""Parameterized DuckDB query layer and <10 small-cell suppression guard."""

from __future__ import annotations

import duckdb

from clinical.config import SUPPRESSION_THRESHOLD
from clinical.schemas import (
    AuditSummaryResponse,
    AuditSummaryRow,
    CatalogDiagnosis,
    CatalogLab,
    CatalogResponse,
    CohortQueryRequest,
    CountResponse,
    LabFilter,
    ResearchQuestionResponse,
)

SUPPRESSION_REASON = "Count withheld to protect patient privacy."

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

    diag_codes = req.resolved_diagnosis_codes()
    excl_codes = req.exclude_diagnosis_codes or []
    drugs = req.resolved_drug_ingredients()
    labs = req.resolved_labs()
    apply_event_age = req.age_basis == "event" and (
        req.min_age is not None or req.max_age is not None
    )

    if diag_codes:
        diag_placeholders = ", ".join("?" for _ in diag_codes)
        having_clauses: list[str] = []
        having_params: list[object] = []
        if req.diagnosis_match == "all":
            having_clauses.append("COUNT(DISTINCT TRIM(code)) = ?")
            having_params.append(len(diag_codes))
        diag_having_sql = (
            f"HAVING {' AND '.join(having_clauses)}" if having_clauses else ""
        )

        if apply_event_age and not drugs:
            age_parts: list[str] = []
            age_params: list[object] = []
            if req.min_age is not None:
                age_parts.append("MIN(c.age_at_event) >= ?")
                age_params.append(req.min_age)
            if req.max_age is not None:
                age_parts.append("MIN(c.age_at_event) <= ?")
                age_params.append(req.max_age)
            age_having_sql = " AND ".join(age_parts)
            ctes.append(
                f"""
                _diag_first AS (
                    SELECT patient_token, MIN(start_date) AS first_diag_date
                    FROM conditions
                    WHERE TRIM(code) IN ({diag_placeholders})
                    GROUP BY patient_token
                    {diag_having_sql}
                ),
                diag_patients AS (
                    SELECT df.patient_token, df.first_diag_date
                    FROM _diag_first df
                    JOIN conditions c
                      ON c.patient_token = df.patient_token
                     AND c.start_date = df.first_diag_date
                    WHERE TRIM(c.code) IN ({diag_placeholders})
                    GROUP BY df.patient_token, df.first_diag_date
                    HAVING {age_having_sql}
                )
                """
            )
            params.extend(diag_codes)
            params.extend(having_params)
            params.extend(diag_codes)
            params.extend(age_params)
        else:
            ctes.append(
                f"""
                diag_patients AS (
                    SELECT patient_token, MIN(start_date) AS first_diag_date
                    FROM conditions
                    WHERE TRIM(code) IN ({diag_placeholders})
                    GROUP BY patient_token
                    {diag_having_sql}
                )
                """
            )
            params.extend(diag_codes)
            params.extend(having_params)
        active_tables.append("diag_patients")

    if excl_codes:
        excl_placeholders = ", ".join("?" for _ in excl_codes)
        ctes.append(
            f"""
            excl_diag_patients AS (
                SELECT DISTINCT patient_token
                FROM conditions
                WHERE TRIM(code) IN ({excl_placeholders})
            )
            """
        )
        params.extend(excl_codes)

    if drugs:
        drug_placeholders = ", ".join("?" for _ in drugs)
        after_diag_join = (
            "JOIN diag_patients dp_diag ON m.patient_token = dp_diag.patient_token"
            if req.drug_after_first_diagnosis
            else ""
        )
        after_diag_where = (
            "AND m.start_date > dp_diag.first_diag_date"
            if req.drug_after_first_diagnosis
            else ""
        )
        ctes.append(
            f"""
            _drug_matched AS (
                SELECT
                    m.patient_token,
                    m.start_date,
                    m.age_at_event,
                    TRIM(ing.val) AS matched_ing
                FROM medications m
                {after_diag_join}
                CROSS JOIN UNNEST(m.generic_ingredients) AS ing(val)
                WHERE TRIM(ing.val) IN ({drug_placeholders})
                {after_diag_where}
            )
            """
        )
        params.extend(drugs)

        drug_match_having = ""
        drug_match_params: list[object] = []
        if req.drug_match == "all":
            drug_match_having = "HAVING COUNT(DISTINCT matched_ing) = ?"
            drug_match_params.append(len(drugs))

        if apply_event_age:
            age_parts = []
            age_params = []
            if req.min_age is not None:
                age_parts.append("MIN(dm.age_at_event) >= ?")
                age_params.append(req.min_age)
            if req.max_age is not None:
                age_parts.append("MIN(dm.age_at_event) <= ?")
                age_params.append(req.max_age)
            age_having_sql = " AND ".join(age_parts)
            ctes.append(
                f"""
                _drug_first AS (
                    SELECT patient_token, MIN(start_date) AS first_drug_date
                    FROM _drug_matched
                    GROUP BY patient_token
                    {drug_match_having}
                ),
                drug_patients AS (
                    SELECT df.patient_token, df.first_drug_date
                    FROM _drug_first df
                    JOIN _drug_matched dm
                      ON dm.patient_token = df.patient_token
                     AND dm.start_date = df.first_drug_date
                    GROUP BY df.patient_token, df.first_drug_date
                    HAVING {age_having_sql}
                )
                """
            )
            params.extend(drug_match_params)
            params.extend(age_params)
        else:
            ctes.append(
                f"""
                drug_patients AS (
                    SELECT patient_token, MIN(start_date) AS first_drug_date
                    FROM _drug_matched
                    GROUP BY patient_token
                    {drug_match_having}
                )
                """
            )
            params.extend(drug_match_params)

        ctes.append(
            """
            _drug_events AS (
                SELECT DISTINCT dm.patient_token, dm.start_date AS drug_date
                FROM _drug_matched dm
                JOIN drug_patients dp ON dm.patient_token = dp.patient_token
            )
            """
        )
        active_tables.append("drug_patients")

    for idx, lab in enumerate(labs):
        op_sql = OPERATOR_SQL[lab.operator]
        lab_clauses = [
            "TRIM(o.code) = ?",
            "o.is_numeric = true",
            "o.canonical_value IS NOT NULL",
            f"o.canonical_value {op_sql} ?",
        ]
        lab_params: list[object] = [lab.code, lab.value]

        if lab.unit is not None:
            lab_clauses.append("o.canonical_unit = ?")
            lab_params.append(lab.unit)

        if apply_event_age and not drugs and not diag_codes:
            if req.min_age is not None:
                lab_clauses.append("o.age_at_event >= ?")
                lab_params.append(req.min_age)
            if req.max_age is not None:
                lab_clauses.append("o.age_at_event <= ?")
                lab_params.append(req.max_age)

        joins: list[str] = []
        anchor = (
            "first"
            if (lab.after_first_drug and lab.drug_anchor == "none")
            else lab.drug_anchor
        )
        if anchor == "first":
            joins.append("JOIN drug_patients dp ON o.patient_token = dp.patient_token")
            lab_clauses.append("o.obs_date > dp.first_drug_date")
            if lab.max_days_after_drug is not None:
                lab_clauses.append(
                    "o.obs_date <= CAST(dp.first_drug_date + CAST(? AS INTEGER) AS DATE)"
                )
                lab_params.append(lab.max_days_after_drug)
        elif anchor == "any":
            joins.append("JOIN _drug_events de ON o.patient_token = de.patient_token")
            lab_clauses.append("o.obs_date > de.drug_date")
            if lab.max_days_after_drug is not None:
                lab_clauses.append(
                    "o.obs_date <= CAST(de.drug_date + CAST(? AS INTEGER) AS DATE)"
                )
                lab_params.append(lab.max_days_after_drug)

        if lab.alive_at_obs:
            joins.append(
                "JOIN patients p_alive ON o.patient_token = p_alive.patient_token"
            )
            lab_clauses.append(
                "(p_alive.death_date IS NULL OR o.obs_date <= p_alive.death_date)"
            )

        join_sql = "\n".join(joins)
        where_sql = " AND ".join(lab_clauses)
        tbl_name = f"lab_patients_{idx}"
        ctes.append(
            f"""
            {tbl_name} AS (
                SELECT DISTINCT o.patient_token
                FROM observations o
                {join_sql}
                WHERE {where_sql}
            )
            """
        )
        params.extend(lab_params)
        active_tables.append(tbl_name)

    patient_clauses: list[str] = []
    patient_params: list[object] = []
    if req.age_basis == "as_of":
        if req.min_age is not None:
            patient_clauses.append("age_at_as_of >= ?")
            patient_params.append(req.min_age)
        if req.max_age is not None:
            patient_clauses.append("age_at_as_of <= ?")
            patient_params.append(req.max_age)
    if req.vital_status == "alive":
        patient_clauses.append("death_date IS NULL")
    elif req.vital_status == "deceased":
        patient_clauses.append("death_date IS NOT NULL")

    if patient_clauses:
        ctes.append(
            f"""
            patient_filters AS (
                SELECT patient_token
                FROM patients
                WHERE {' AND '.join(patient_clauses)}
            )
            """
        )
        params.extend(patient_params)
        active_tables.append("patient_filters")

    cte_sql = ",\n".join(ctes)
    base_tbl = active_tables[0]
    joins_sql = "\n".join(
        f"JOIN {tbl} AS j{idx} ON base.patient_token = j{idx}.patient_token"
        for idx, tbl in enumerate(active_tables[1:], start=1)
    )
    excl_where_sql = (
        "WHERE base.patient_token NOT IN (SELECT patient_token FROM excl_diag_patients)"
        if excl_codes
        else ""
    )
    sql = f"""
        WITH {cte_sql}
        SELECT COUNT(DISTINCT base.patient_token)
        FROM {base_tbl} AS base
        {joins_sql}
        {excl_where_sql}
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
    """Return grouped audit counts (masking 1-9) and run_metadata (never row numbers or audit_id)."""
    meta = fetch_run_metadata(cursor)
    rows = cursor.execute(
        """
        SELECT source_file, rule_code, action, COUNT(*) AS cnt
        FROM audit
        GROUP BY source_file, rule_code, action
        ORDER BY source_file, rule_code, action
        """
    ).fetchall()
    masked_label = f"<{SUPPRESSION_THRESHOLD}"
    raw_counts = [int(r[3]) for r in rows]
    summary = [
        AuditSummaryRow(
            source_file=str(r[0]),
            rule_code=str(r[1]),
            action=str(r[2]),
            count=(masked_label if 0 < int(r[3]) < SUPPRESSION_THRESHOLD else int(r[3])),
        )
        for r in rows
    ]
    total = sum(raw_counts)
    masked_sum = sum(c for c in raw_counts if 0 < c < SUPPRESSION_THRESHOLD)
    if 0 < total < SUPPRESSION_THRESHOLD:
        total_out: int | str = masked_label
    elif 0 < masked_sum < SUPPRESSION_THRESHOLD:
        total_out = "Withheld"
    else:
        total_out = total
    return AuditSummaryResponse(
        total_audit_rows=total_out,
        run_metadata=meta,
        summary=summary,
    )


def fetch_catalog(cursor: duckdb.DuckDBPyConnection) -> CatalogResponse:
    """Return distinct diagnoses, drug ingredients, and numeric labs held by >= SUPPRESSION_THRESHOLD patients."""
    diag_rows = cursor.execute(
        """
        SELECT TRIM(code) AS code,
               ANY_VALUE(NULLIF(TRIM(description), '')) AS description
        FROM conditions
        WHERE code IS NOT NULL AND TRIM(code) != ''
        GROUP BY TRIM(code)
        HAVING COUNT(DISTINCT patient_token) >= ?
        ORDER BY description NULLS LAST, code
        """,
        [SUPPRESSION_THRESHOLD],
    ).fetchall()
    diagnoses = [
        CatalogDiagnosis(
            code=str(r[0]),
            description=str(r[1] or r[0]),
        )
        for r in diag_rows
    ]

    drug_rows = cursor.execute(
        """
        SELECT TRIM(ing) AS ing
        FROM medications, UNNEST(generic_ingredients) AS t(ing)
        WHERE ing IS NOT NULL AND TRIM(ing) != ''
        GROUP BY TRIM(ing)
        HAVING COUNT(DISTINCT patient_token) >= ?
        ORDER BY ing
        """,
        [SUPPRESSION_THRESHOLD],
    ).fetchall()
    drugs = [str(r[0]) for r in drug_rows]

    lab_rows = cursor.execute(
        """
        SELECT TRIM(code) AS code,
               ANY_VALUE(NULLIF(TRIM(description), '')) AS description,
               ANY_VALUE(NULLIF(TRIM(canonical_unit), '')) AS unit
        FROM observations
        WHERE is_numeric = true
          AND canonical_value IS NOT NULL
          AND code IS NOT NULL
          AND TRIM(code) != ''
        GROUP BY TRIM(code)
        HAVING COUNT(DISTINCT patient_token) >= ?
        ORDER BY description NULLS LAST, code
        """,
        [SUPPRESSION_THRESHOLD],
    ).fetchall()
    labs = [
        CatalogLab(
            code=str(r[0]),
            description=str(r[1] or r[0]),
            unit=str(r[2]) if r[2] is not None else None,
        )
        for r in lab_rows
    ]

    return CatalogResponse(
        diagnoses=diagnoses,
        drugs=drugs,
        labs=labs,
    )
