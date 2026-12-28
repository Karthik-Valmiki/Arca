"""S5: Verification (row accounting, cohort invariance, multi-layer PII scan) and atomic swap."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import duckdb

from clinical.config import (
    CLEAN_DB_FILENAME,
    CLEAN_DB_TMP_FILENAME,
    CONDITIONS_SPEC,
    DATASET_SPECS,
    DROPPED_CLEAN_RAW_COLUMNS,
    MEDICATIONS_SPEC,
    OBSERVATIONS_SPEC,
    PATIENTS_SPEC,
    RUN_REPORT_FILENAME,
    RUN_REPORT_TMP_FILENAME,
    quote_ident,
)
from clinical.normalize import CohortFunnel


class VerificationError(RuntimeError):
    """Raised when S5 verification or atomic swap fails."""


@dataclass(frozen=True)
class PiiScanSummary:
    """Zero-leakage PII scan results (counts only, never raw strings)."""

    sql_hits: int
    report_hits: int
    binary_sample_hits: int
    schema_ok: bool


@dataclass(frozen=True)
class VerificationResult:
    """S5 verification summary before/after swap."""

    clean_rows: dict[str, int]
    clean_cohort_funnel: CohortFunnel
    cohort_invariance_ok: bool
    pii_scan: PiiScanSummary


_EXPECTED_CLEAN_SCHEMAS: dict[str, tuple[str, ...]] = {
    "patients": (
        "patient_token",
        "ssn_token",
        "drivers_token",
        "passport_token",
        "name_token",
        "address_token",
        "birth_date",
        "death_date",
        "age_at_as_of",
    ),
    "conditions": (
        "patient_token",
        "encounter_token",
        "code",
        "description",
        "start_date",
        "stop_date",
        "age_at_event",
    ),
    "medications": (
        "patient_token",
        "encounter_token",
        "payer_token",
        "code",
        "generic_name",
        "generic_ingredients",
        "drug_norm_tier",
        "start_date",
        "stop_date",
        "age_at_event",
    ),
    "observations": (
        "patient_token",
        "encounter_token",
        "code",
        "description",
        "type",
        "is_numeric",
        "canonical_value",
        "canonical_unit",
        "unit_norm_rule",
        "obs_date",
        "age_at_event",
    ),
}


def verify_clean_accounting_and_integrity(
    con: duckdb.DuckDBPyConnection,
    norm_counts: dict[str, int],
) -> dict[str, int]:
    """Assert exact clean_rows == norm_rows, unique patient_token, and zero orphans."""
    clean_counts: dict[str, int] = {}
    for spec in DATASET_SPECS:
        cnt = int(
            con.execute(f"SELECT COUNT(*) FROM clean_out.{spec.name}").fetchone()[0]
        )
        clean_counts[spec.filename] = cnt
        if cnt != norm_counts[spec.filename]:
            raise VerificationError(
                f"Row count mismatch for {spec.filename}: clean={cnt} != norm={norm_counts[spec.filename]}"
            )

    total_pat, distinct_pat = con.execute(
        "SELECT COUNT(*), COUNT(DISTINCT patient_token) FROM clean_out.patients"
    ).fetchone()
    if total_pat != distinct_pat:
        raise VerificationError(
            f"clean_out.patients has duplicate patient_token values ({total_pat} != {distinct_pat})"
        )

    for child in ("conditions", "medications", "observations"):
        orphans = int(
            con.execute(
                f"""
                SELECT COUNT(*) FROM clean_out.{child} c
                LEFT JOIN clean_out.patients p ON c.patient_token = p.patient_token
                WHERE p.patient_token IS NULL
                """
            ).fetchone()[0]
        )
        if orphans > 0:
            raise VerificationError(
                f"clean_out.{child} contains {orphans} orphan patient_token rows"
            )

    return clean_counts


def compute_clean_cohort_funnel(con: duckdb.DuckDBPyConnection) -> CohortFunnel:
    """Recompute the 4-step cohort funnel directly on clean_out tables."""
    s1, s2, s3, s4 = con.execute(
        """
        WITH step1_diabetes AS (
            SELECT DISTINCT patient_token
            FROM clean_out.conditions
            WHERE TRIM(code) = '44054006'
        ),
        step2_metformin AS (
            SELECT
                s1.patient_token,
                MIN(m.start_date) AS first_met_date
            FROM step1_diabetes s1
            JOIN clean_out.medications m
                ON m.patient_token = s1.patient_token
            WHERE list_contains(m.generic_ingredients, 'metformin')
            GROUP BY s1.patient_token
        ),
        step3_adult AS (
            SELECT
                s2.patient_token,
                s2.first_met_date
            FROM step2_metformin s2
            JOIN clean_out.medications m
                ON m.patient_token = s2.patient_token
               AND m.start_date = s2.first_met_date
            WHERE list_contains(m.generic_ingredients, 'metformin')
            GROUP BY s2.patient_token, s2.first_met_date
            HAVING MIN(m.age_at_event) >= 18
        ),
        step4_hba1c AS (
            SELECT DISTINCT s3.patient_token
            FROM step3_adult s3
            JOIN clean_out.observations o
                ON o.patient_token = s3.patient_token
            WHERE TRIM(o.code) = '4548-4'
              AND o.canonical_unit = '%'
              AND o.canonical_value > 5.7
              AND o.obs_date > s3.first_met_date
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


def _populate_raw_pii_temp_table(con: duckdb.DuckDBPyConnection) -> None:
    """Collect raw PII values from raw_* tables (including quarantined rows) into _s5_raw_pii."""
    con.execute(
        """
        CREATE TEMP TABLE _s5_raw_pii (
            category VARCHAR,
            val VARCHAR,
            match_mode VARCHAR,
            token_only BOOLEAN
        )
        """
    )

    name_expr = (
        "NULLIF(concat_ws(' ', "
        'NULLIF(TRIM("PREFIX"), \'\'), '
        'NULLIF(TRIM("FIRST"), \'\'), '
        'NULLIF(TRIM("LAST"), \'\'), '
        'NULLIF(TRIM("SUFFIX"), \'\')), \'\')'
    )

    con.execute(
        f"""
        INSERT INTO _s5_raw_pii
        WITH raw_entries AS (
            SELECT 'Id' AS category, TRIM("Id") AS val, 'exact' AS match_mode, FALSE AS token_only
            FROM {PATIENTS_SPEC.raw_table} WHERE "Id" IS NOT NULL AND LENGTH(TRIM("Id")) >= 4
            UNION ALL
            SELECT 'Id', TRIM("Id"), 'exact', TRUE
            FROM {PATIENTS_SPEC.raw_table} WHERE "Id" IS NOT NULL AND LENGTH(TRIM("Id")) BETWEEN 1 AND 3
            UNION ALL
            SELECT 'SSN', TRIM("SSN"), 'exact', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "SSN" IS NOT NULL AND LENGTH(TRIM("SSN")) >= 4
            UNION ALL
            SELECT 'SSN', TRIM("SSN"), 'exact', TRUE
            FROM {PATIENTS_SPEC.raw_table} WHERE "SSN" IS NOT NULL AND LENGTH(TRIM("SSN")) BETWEEN 1 AND 3
            UNION ALL
            SELECT 'DRIVERS', TRIM("DRIVERS"), 'exact', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "DRIVERS" IS NOT NULL AND LENGTH(TRIM("DRIVERS")) >= 4
            UNION ALL
            SELECT 'DRIVERS', TRIM("DRIVERS"), 'exact', TRUE
            FROM {PATIENTS_SPEC.raw_table} WHERE "DRIVERS" IS NOT NULL AND LENGTH(TRIM("DRIVERS")) BETWEEN 1 AND 3
            UNION ALL
            SELECT 'PASSPORT', TRIM("PASSPORT"), 'exact', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "PASSPORT" IS NOT NULL AND LENGTH(TRIM("PASSPORT")) >= 4
            UNION ALL
            SELECT 'PASSPORT', TRIM("PASSPORT"), 'exact', TRUE
            FROM {PATIENTS_SPEC.raw_table} WHERE "PASSPORT" IS NOT NULL AND LENGTH(TRIM("PASSPORT")) BETWEEN 1 AND 3
            UNION ALL
            SELECT 'ENCOUNTER', TRIM("ENCOUNTER"), 'exact', FALSE
            FROM {CONDITIONS_SPEC.raw_table} WHERE "ENCOUNTER" IS NOT NULL AND LENGTH(TRIM("ENCOUNTER")) >= 4
            UNION ALL
            SELECT 'ENCOUNTER', TRIM("ENCOUNTER"), 'exact', FALSE
            FROM {MEDICATIONS_SPEC.raw_table} WHERE "ENCOUNTER" IS NOT NULL AND LENGTH(TRIM("ENCOUNTER")) >= 4
            UNION ALL
            SELECT 'ENCOUNTER', TRIM("ENCOUNTER"), 'exact', FALSE
            FROM {OBSERVATIONS_SPEC.raw_table} WHERE "ENCOUNTER" IS NOT NULL AND LENGTH(TRIM("ENCOUNTER")) >= 4
            UNION ALL
            SELECT 'PAYER', TRIM("PAYER"), 'exact', FALSE
            FROM {MEDICATIONS_SPEC.raw_table} WHERE "PAYER" IS NOT NULL AND LENGTH(TRIM("PAYER")) >= 4
            UNION ALL
            SELECT 'FIRST', TRIM("FIRST"), 'lower', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "FIRST" IS NOT NULL AND LENGTH(TRIM("FIRST")) >= 4
            UNION ALL
            SELECT 'LAST', TRIM("LAST"), 'lower', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "LAST" IS NOT NULL AND LENGTH(TRIM("LAST")) >= 4
            UNION ALL
            SELECT 'MAIDEN', TRIM("MAIDEN"), 'lower', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "MAIDEN" IS NOT NULL AND LENGTH(TRIM("MAIDEN")) >= 4
            UNION ALL
            SELECT 'COMBINED_NAME', {name_expr}, 'lower', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE {name_expr} IS NOT NULL AND LENGTH({name_expr}) >= 4
            UNION ALL
            SELECT 'ADDRESS', TRIM("ADDRESS"), 'lower', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "ADDRESS" IS NOT NULL AND LENGTH(TRIM("ADDRESS")) >= 4
            UNION ALL
            SELECT 'BIRTHPLACE', TRIM("BIRTHPLACE"), 'lower', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "BIRTHPLACE" IS NOT NULL AND LENGTH(TRIM("BIRTHPLACE")) >= 4
            UNION ALL
            SELECT 'ZIP', TRIM("ZIP"), 'lower', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "ZIP" IS NOT NULL AND LENGTH(TRIM("ZIP")) >= 4
            UNION ALL
            SELECT 'CITY', TRIM("CITY"), 'lower', FALSE
            FROM {PATIENTS_SPEC.raw_table} WHERE "CITY" IS NOT NULL AND LENGTH(TRIM("CITY")) >= 4
        )
        SELECT DISTINCT category, val, match_mode, token_only
        FROM raw_entries
        """
    )


def verify_clean_schema(con: duckdb.DuckDBPyConnection) -> bool:
    """Assert dropped raw columns are absent and expected clean columns match."""
    for table_name, expected_cols in _EXPECTED_CLEAN_SCHEMAS.items():
        desc = con.execute(f"DESCRIBE clean_out.{table_name}").fetchall()
        actual_cols = tuple(row[0] for row in desc)
        forbidden = [c for c in actual_cols if c in DROPPED_CLEAN_RAW_COLUMNS]
        if forbidden:
            raise VerificationError(
                f"Forbidden raw columns present in clean_out.{table_name}: {forbidden}"
            )
        if actual_cols != expected_cols:
            raise VerificationError(
                f"Schema mismatch in clean_out.{table_name}: expected {expected_cols}, got {actual_cols}"
            )
    return True


def run_sql_pii_scan(con: duckdb.DuckDBPyConnection) -> int:
    """Scan all VARCHAR columns and generic_ingredients in clean_out against _s5_raw_pii."""
    total_hits = 0
    hit_details: list[tuple[str, str, str, int]] = []

    con.execute("CREATE TEMP TABLE _s5_pii_exact AS SELECT DISTINCT category, val, token_only FROM _s5_raw_pii WHERE match_mode = 'exact'")
    con.execute("CREATE TEMP TABLE _s5_pii_lower AS SELECT DISTINCT category, LOWER(val) AS val_lower, token_only FROM _s5_raw_pii WHERE match_mode = 'lower'")

    tables_to_scan = (
        "patients",
        "conditions",
        "medications",
        "observations",
        "audit",
        "run_metadata",
    )

    for table_name in tables_to_scan:
        desc = con.execute(f"DESCRIBE clean_out.{table_name}").fetchall()
        for col_name, col_type, *_ in desc:
            if col_type == "VARCHAR":
                q_col = quote_ident(col_name)
                token_filter = "" if col_name.endswith("_token") else "AND NOT p.token_only"
                exact_rows = con.execute(
                    f"""
                    SELECT p.category, COUNT(*)
                    FROM clean_out.{table_name} t
                    JOIN _s5_pii_exact p
                      ON TRIM(t.{q_col}) = p.val
                    WHERE t.{q_col} IS NOT NULL {token_filter}
                    GROUP BY p.category
                    """
                ).fetchall()
                for cat, cnt in exact_rows:
                    if cnt > 0:
                        hit_details.append((table_name, col_name, cat, int(cnt)))
                        total_hits += int(cnt)

                lower_rows = con.execute(
                    f"""
                    SELECT p.category, COUNT(*)
                    FROM clean_out.{table_name} t
                    JOIN _s5_pii_lower p
                      ON LOWER(TRIM(t.{q_col})) = p.val_lower
                    WHERE t.{q_col} IS NOT NULL {token_filter}
                    GROUP BY p.category
                    """
                ).fetchall()
                for cat, cnt in lower_rows:
                    if cnt > 0:
                        hit_details.append((table_name, col_name, cat, int(cnt)))
                        total_hits += int(cnt)

    # Also scan unnested generic_ingredients on medications.
    ing_exact = con.execute(
        """
        SELECT p.category, COUNT(*)
        FROM (
            SELECT UNNEST(generic_ingredients) AS ing
            FROM clean_out.medications
        ) t
        JOIN _s5_pii_exact p
          ON TRIM(t.ing) = p.val
        WHERE NOT p.token_only
        GROUP BY p.category
        """
    ).fetchall()
    for cat, cnt in ing_exact:
        if cnt > 0:
            hit_details.append(("medications", "generic_ingredients", cat, int(cnt)))
            total_hits += int(cnt)

    ing_lower = con.execute(
        """
        SELECT p.category, COUNT(*)
        FROM (
            SELECT UNNEST(generic_ingredients) AS ing
            FROM clean_out.medications
        ) t
        JOIN _s5_pii_lower p
          ON LOWER(TRIM(t.ing)) = p.val_lower
        WHERE NOT p.token_only
        GROUP BY p.category
        """
    ).fetchall()
    for cat, cnt in ing_lower:
        if cnt > 0:
            hit_details.append(("medications", "generic_ingredients", cat, int(cnt)))
            total_hits += int(cnt)

    con.execute("DROP TABLE IF EXISTS _s5_pii_exact")
    con.execute("DROP TABLE IF EXISTS _s5_pii_lower")

    if total_hits > 0:
        raise VerificationError(
            f"SQL PII scan detected {total_hits} leakage hits: {hit_details}"
        )
    return total_hits


def run_report_pii_scan(
    con: duckdb.DuckDBPyConnection,
    report_tmp_path: Path,
) -> int:
    """Scan full report for high-signal PII and data-derived fields for names/birthplace."""
    report_text = report_tmp_path.read_text(encoding="utf-8")
    report_lower = report_text.lower()
    data_strings = re.findall(
        r"^- \*\*Input Folder\*\*: `([^`]+)`$",
        report_text,
        flags=re.MULTILINE,
    )
    data_text = "\n".join(data_strings)
    data_lower = data_text.lower()

    full_report_cats = frozenset(
        {"Id", "SSN", "DRIVERS", "PASSPORT", "COMBINED_NAME", "ADDRESS", "ZIP"}
    )

    pii_rows = con.execute(
        """
        SELECT DISTINCT category, val
        FROM _s5_raw_pii
        WHERE category IN (
            'Id', 'SSN', 'DRIVERS', 'PASSPORT',
            'FIRST', 'LAST', 'MAIDEN', 'COMBINED_NAME',
            'ADDRESS', 'BIRTHPLACE', 'ZIP'
        )
          AND LENGTH(val) >= 4
        """
    ).fetchall()

    hits_by_cat: dict[str, int] = {}
    for category, val in pii_rows:
        if category in full_report_cats:
            target_text, target_lower = report_text, report_lower
        else:
            if not data_text:
                continue
            target_text, target_lower = data_text, data_lower

        val_lower = val.lower()
        words = re.findall(r"\w+", val_lower)
        if words and not all(w in target_lower for w in words):
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(val)}(?!\w)", re.IGNORECASE)
        matches = len(pattern.findall(target_text))
        if matches > 0:
            hits_by_cat[category] = hits_by_cat.get(category, 0) + matches

    total_hits = sum(hits_by_cat.values())
    if total_hits > 0:
        raise VerificationError(
            f"Report PII scan detected {total_hits} leakage hits by category: {hits_by_cat}"
        )
    return total_hits


def collect_binary_scan_samples(
    con: duckdb.DuckDBPyConnection,
    per_category_limit: int = 50,
) -> list[tuple[str, bytes]]:
    """Collect up to per_category_limit distinct raw PII byte patterns (len >= 6) per category."""
    rows = con.execute(
        """
        WITH distinct_pii AS (
            SELECT DISTINCT category, val
            FROM _s5_raw_pii
            WHERE category IN ('Id', 'SSN', 'DRIVERS', 'PASSPORT', 'ADDRESS')
              AND LENGTH(val) >= 6
        ),
        ranked AS (
            SELECT
                category,
                val,
                ROW_NUMBER() OVER (PARTITION BY category ORDER BY val) AS rn
            FROM distinct_pii
        )
        SELECT category, val
        FROM ranked
        WHERE rn <= ?
        ORDER BY category, val
        """,
        [per_category_limit],
    ).fetchall()
    return [(cat, val.encode("utf-8")) for cat, val in rows]


def run_binary_byte_scan(
    clean_tmp_path: Path,
    samples: list[tuple[str, bytes]],
    chunk_size: int = 4 * 1024 * 1024,
    overlap: int = 256,
) -> int:
    """Stream-read clean.duckdb.tmp in 4MB chunks and count any raw UTF-8 PII byte matches."""
    if not samples:
        return 0

    hits_by_cat: dict[str, int] = {}
    tail = b""
    with clean_tmp_path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            window = tail + chunk
            for cat, needle in samples:
                if needle in window:
                    hits_by_cat[cat] = hits_by_cat.get(cat, 0) + 1
            tail = window[-overlap:] if len(window) >= overlap else window

    total_hits = sum(hits_by_cat.values())
    if total_hits > 0:
        raise VerificationError(
            f"Binary byte scan detected {total_hits} sample PII hits by category: {hits_by_cat}"
        )
    return total_hits


def cleanup_temp_and_staging(out_dir: Path) -> None:
    """Remove staging.duckdb*, clean.duckdb.tmp*, and run_report.md.tmp."""
    for path in out_dir.glob("clean.duckdb.tmp*"):
        if path.is_file():
            path.unlink()
    for name in (
        RUN_REPORT_TMP_FILENAME,
        "staging.duckdb",
        "staging.duckdb.wal",
    ):
        target = out_dir / name
        if target.is_file():
            target.unlink()


def atomic_swap_outputs(out_dir: Path) -> None:
    """Atomically swap run_report.md.tmp and clean.duckdb.tmp into place."""
    report_tmp = out_dir / RUN_REPORT_TMP_FILENAME
    report_final = out_dir / RUN_REPORT_FILENAME
    clean_tmp = out_dir / CLEAN_DB_TMP_FILENAME
    clean_final = out_dir / CLEAN_DB_FILENAME
    clean_wal = out_dir / f"{CLEAN_DB_FILENAME}.wal"

    try:
        os.replace(clean_tmp, clean_final)
    except PermissionError as exc:
        cleanup_temp_and_staging(out_dir)
        raise VerificationError(
            f"Cannot replace {clean_final} because it is locked by another process "
            "(e.g. a running API server). Stop that process and retry."
        ) from exc
    os.replace(report_tmp, report_final)

    if clean_wal.is_file():
        clean_wal.unlink()
    cleanup_temp_and_staging(out_dir)
