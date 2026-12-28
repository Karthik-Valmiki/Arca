"""Aggregate-only Markdown run report generator (zero PII or raw row values)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from clinical.config import (
    DROPPED_DEMOGRAPHIC_COLUMNS,
    DROPPED_GEO_COLUMNS,
    DROPPED_MED_COST_AND_REASON_COLUMNS,
    DROPPED_PATIENT_COST_COLUMNS,
    RUN_REPORT_TMP_FILENAME,
    SUPPRESSION_THRESHOLD,
)

if TYPE_CHECKING:
    from clinical.pipeline import RunSummary

_RULE_DESCRIPTIONS: dict[str, str] = {
    "S1_CSV_STRUCTURAL": "Malformed CSV row rejected during strict read_csv parsing.",
    "V1_BLANK_KEY": "Missing required identifier or clinical code key.",
    "V2_CONFLICTING_PATIENT_ID": "Conflicting duplicate patient Id across non-row-number columns.",
    "V3_ORPHAN_PATIENT": "Event references a patient Id absent from valid_patients.",
    "V4_INVALID_DATE": "Blank, malformed, or impossible calendar date/time.",
    "V5_DATE_OUT_OF_RANGE": "Required date precedes patient BIRTHDATE or exceeds --as-of.",
    "V6_DEATHDATE": "Invalid, pre-birth, or future DEATHDATE nullified while keeping patient.",
    "V6_STOP": "Invalid STOP or STOP < START nullified while keeping event.",
    "V7A_POST_DEATH_START": "Event START/DATE occurs after patient post-V6 DEATHDATE (kept & flagged).",
    "V7B_POST_DEATH_STOP": "Event post-V6 STOP occurs after patient post-V6 DEATHDATE (kept & flagged).",
    "V8_INVALID_NUMERIC_VALUE": "Blank, non-numeric, or non-finite VALUE on numeric observation.",
    "V9_INVALID_CODE": "CODE does not match ^[A-Za-z0-9.\\-]{1,32}$.",
    "V10_INVALID_OBS_TYPE": "Observation TYPE is not numeric or text.",
    "N2_EXACT_DUPLICATE": "Exact duplicate row across all raw CSV columns removed (lowest line kept).",
    "N3_SEMANTIC_DUPLICATE": "Semantic duplicate event flagged and kept post-N2.",
    "N_DRUG_REGEX_FALLBACK": "Unseen RxNorm code normalized via Tier 2 regex cleaner.",
    "N_DRUG_CODE_DESC_MISMATCH": "RxNorm code disagreed with DESCRIPTION; normalized from DESCRIPTION via Tier 2 regex.",
    "N_DRUG_UNKNOWN": "Tier 2 regex cleaner yielded empty ingredients; set to unknown.",
    "U1_HBA1C_CONVERTED": "Converted HbA1c (4548-4) from mmol/mol to % via NGSP formula.",
    "U1_HBA1C_BAD_UNIT": "HbA1c (4548-4) row non-numeric or missing valid unit (% or mmol/mol).",
    "U1_HBA1C_OUT_OF_RANGE": "HbA1c (4548-4) value <= 0 or > 25 % after conversion.",
    "U2_UNIT_RELABELED": "Relabeled liver enzyme unit from [iU]/L to U/L (1:1).",
    "U2_LIVER_BAD_UNIT": "Unexpected or blank unit for liver enzyme (6768-6, 1742-6, 1920-8).",
    "U3_GLOBULIN_CONVERTED": "Converted Globulin (10834-0) >= 10 from g/L to g/dL (/ 10.0).",
    "U3_GLOBULIN_RELABELED": "Relabeled Globulin (10834-0) < 10 from g/L to g/dL (1:1).",
    "U3_GLOBULIN_BAD_UNIT": "Unexpected or blank unit for Globulin (10834-0).",
    "U4_EGFR_RELABELED": "Relabeled eGFR (33914-3) from mL/min to mL/min/{1.73_m2} (1:1).",
    "U4_EGFR_BAD_UNIT": "Unexpected or blank unit for eGFR (33914-3).",
    "U5_NON_MODAL_UNIT": "Numeric observation with non-modal unit quarantined post-N2.",
    "U5_MISSING_UNIT": "Numeric observation missing unit where code has a modal unit.",
}


def _fmt_num(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"{value:.4g}"


def _fmt_cohort_count(value: int) -> str:
    if value < SUPPRESSION_THRESHOLD:
        return f"<{SUPPRESSION_THRESHOLD}"
    return f"{value:,}"


def _fmt_funnel_pair(all_val: int, v7_val: int) -> tuple[str, str]:
    left = _fmt_cohort_count(all_val)
    if 0 < abs(all_val - v7_val) < SUPPRESSION_THRESHOLD:
        return left, "Withheld"
    return left, _fmt_cohort_count(v7_val)


def render_run_report(summary: RunSummary) -> str:
    """Render an aggregate-only Markdown report with zero PII or individual samples."""
    data_label = Path(summary.data_dir).name or summary.data_dir
    lines: list[str] = [
        "# Arca Run Report",
        "",
        "## 1. Run Metadata",
        "",
        f"- **DuckDB Version**: `{summary.duckdb_version}`",
        f"- **Input Folder**: `{data_label}`",
        f"- **As-Of Date**: `{summary.as_of}`",
        f"- **Elapsed Seconds**: `{summary.elapsed_seconds}`",
        f"- **All Accounting Checks OK**: `{summary.all_accounting_ok}`",
        "",
        "## 2. Per-File Row Accounting",
        "",
        "| Source File | Raw Rows | Structural Rejects | Quarantined (S2) | Quarantined (S3) | Duplicates Removed (S3) | Norm Rows | OK |",
        "|---|---:|---:|---:|---:|---:|---:|:---:|",
    ]
    for f in summary.files:
        lines.append(
            f"| `{f.source_file}` | {f.raw_data_rows:,} | {f.structural_rejects:,} | "
            f"{f.quarantined_s2:,} | {f.quarantined_s3:,} | "
            f"{f.duplicates_removed_s3:,} | {f.norm_rows:,} | `{f.accounting_ok}` |"
        )

    lines.extend(
        [
            "",
            "## 3. Audit Summary",
            "",
            "| Source File | Rule Code | Action | Count | Description |",
            "|---|---|---|---:|---|",
        ]
    )
    if summary.audit_summary:
        for item in summary.audit_summary:
            desc = _RULE_DESCRIPTIONS.get(item.rule_code, "Audit rule event.")
            lines.append(
                f"| `{item.source_file}` | `{item.rule_code}` | `{item.action}` | {item.count:,} | {desc} |"
            )
    else:
        lines.append("| - | - | - | 0 | No audit entries recorded. |")

    b = summary.blanks
    lines.extend(
        [
            "",
            "## 4. Deliberate Blank Handling (`N4` / `N5`)",
            "",
            "| Table / Field | Blank Count | Semantics |",
            "|---|---:|---|",
            f"| `norm_patients.DEATHDATE` | {b.patients_blank_deathdate:,} | Alive (`death_date = NULL`) |",
            f"| `norm_conditions.STOP` | {b.conditions_blank_stop:,} | Ongoing (`stop_date = NULL`) |",
            f"| `norm_medications.STOP` | {b.medications_blank_stop:,} | Ongoing (`stop_date = NULL`) |",
            f"| `norm_observations.ENCOUNTER` | {b.observations_blank_encounter:,} | Kept without encounter |",
            f"| `norm_observations.UNITS` (non-numeric) | {b.observations_non_numeric_blank_units:,} | Kept as non-numeric |",
            f"| `norm_medications.REASONCODE` | {b.medications_blank_reasoncode:,} | Kept in staging (Phase 3 drops) |",
            f"| `norm_medications.REASONDESCRIPTION` | {b.medications_blank_reasondescription:,} | Kept in staging (Phase 3 drops) |",
        ]
    )

    d = summary.drug_summary
    lines.extend(
        [
            "",
            "## 5. Drug Normalization Summary",
            "",
            f"- **Distinct `(CODE, DESCRIPTION)` pairs**: {d.distinct_pairs_total:,}",
            f"- **Distinct RxNorm codes**: {d.distinct_codes_total:,}",
            f"- **Tier 1 (`tier1_rxnorm`)**: {d.tier1_codes:,} codes / {d.tier1_rows:,} rows",
            f"- **Tier 2 (`tier2_regex`)**: {d.tier2_codes:,} codes / {d.tier2_rows:,} rows",
            f"- **Unknown (`unknown`)**: {d.unknown_codes:,} codes / {d.unknown_rows:,} rows",
        ]
    )

    g = summary.globulin
    lines.extend(
        [
            "",
            "## 6. Unit Normalization Summary",
            "",
            "| Metric | Before (`post-N2`) | After (`norm_observations`) |",
            "|---|---:|---:|",
            f"| Globulin (`10834-0`) Row Count | {g.before_count:,} | {g.after_count:,} |",
            f"| Globulin (`10834-0`) Min Value | {_fmt_num(g.before_min)} | {_fmt_num(g.after_min)} (`{g.after_unit or 'N/A'}`) |",
            f"| Globulin (`10834-0`) Max Value | {_fmt_num(g.before_max)} | {_fmt_num(g.after_max)} (`{g.after_unit or 'N/A'}`) |",
            "",
            "> **Globulin (`10834-0`) `U3` Scale Note**: Canonical unit is `g/dL`. Source `g/L` "
            "values `< 10` are relabeled 1:1 to `g/dL` (`U3_GLOBULIN_RELABELED`), and `g/L` values "
            "`>= 10` are divided by 10 to `g/dL` (`U3_GLOBULIN_CONVERTED`).",
            "",
            "> **eGFR (`33914-3`) `U4` Assumption**: Rows labeled `mL/min` are relabeled 1:1 to "
            "`mL/min/{1.73_m2}` and flagged `U4_EGFR_RELABELED` (`FLAG_KEPT`) rather than numerically "
            "rescaled, assuming Synthea emitted BSA-indexed eGFR values under an abbreviated unit label.",
        ]
    )

    cf = summary.cohort_funnel
    v7 = summary.v7_sensitivity
    s1_l, s1_r = _fmt_funnel_pair(cf.step1_diabetes_patients, v7.step1_diabetes_patients)
    s2_l, s2_r = _fmt_funnel_pair(cf.step2_with_metformin, v7.step2_with_metformin)
    s3_l, s3_r = _fmt_funnel_pair(cf.step3_adult_at_first_metformin, v7.step3_adult_at_first_metformin)
    s4_l, s4_r = _fmt_funnel_pair(
        cf.step4_hba1c_gt_5_7_after_first_metformin,
        v7.step4_hba1c_gt_5_7_after_first_metformin,
    )
    lines.extend(
        [
            "",
            "## 7. Research-Question Cohort Funnel & `V7` Sensitivity",
            "",
            "| Cohort Step | All `norm_*` Rows | Excluding `V7A_POST_DEATH_START` |",
            "|---|---:|---:|",
            f"| Step 1: Condition `44054006` (any date) | {s1_l} | {s1_r} |",
            f"| Step 2: + Any `metformin` ingredient | {s2_l} | {s2_r} |",
            f"| Step 3: + Exact age `>= 18` at first metformin | {s3_l} | {s3_r} |",
        f"| Step 4: + HbA1c `4548-4 > 5.7%` strictly after first metformin | {s4_l} | {s4_r} |",
        "",
        "## 8. Privacy & Verification (`S4` / `S5`)",
        "",
        f"- **Dates Shifted**: `{summary.dates_shifted}`",
        f"- **Secret Source**: `{summary.secret_source}`",
        f"- **Cohort Invariance OK**: `{summary.cohort_invariance_ok}`",
        f"- **PII Scan Hits**: `{summary.pii_scan.sql_hits + summary.pii_scan.report_hits + summary.pii_scan.binary_sample_hits}` "
        f"(`sql_hits={summary.pii_scan.sql_hits}`, `report_hits={summary.pii_scan.report_hits}`, "
        f"`binary_sample_hits={summary.pii_scan.binary_sample_hits}`, `schema_ok={summary.pii_scan.schema_ok}`)",
        "- **Dropped Column Categories**:",
        "  - Direct PII & raw dates/keys: `Id`, `SSN`, `DRIVERS`, `PASSPORT`, `PREFIX`, `FIRST`, `LAST`, `SUFFIX`, `MAIDEN`, `ADDRESS`, `BIRTHDATE`, `DEATHDATE`, `START`, `STOP`, `DATE`, `PATIENT`, `ENCOUNTER`, `PAYER`, `VALUE`, `UNITS`, `source_row_num`, raw med `DESCRIPTION`",
        f"  - Demographics: {', '.join(f'`{c}`' for c in DROPPED_DEMOGRAPHIC_COLUMNS)}",
        f"  - Geographic: {', '.join(f'`{c}`' for c in DROPPED_GEO_COLUMNS)}",
        f"  - Patient costs: {', '.join(f'`{c}`' for c in DROPPED_PATIENT_COST_COLUMNS)}",
        f"  - Medication costs & reasons: {', '.join(f'`{c}`' for c in DROPPED_MED_COST_AND_REASON_COLUMNS)}",
        "",
    ]
    )

    return "\n".join(lines)


def write_run_report_tmp(summary: RunSummary, out_dir: Path) -> Path:
    """Write <out_dir>/run_report.md.tmp and return its path."""
    report_path = out_dir / RUN_REPORT_TMP_FILENAME
    report_path.write_text(render_run_report(summary), encoding="utf-8")
    return report_path
