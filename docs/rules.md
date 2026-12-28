# Arca Rules Reference

This document catalogs the active pipeline stages, validation rules, normalization rules, unit tests, and bad-input checks implemented in Arca.

> [!NOTE]
> The rule set has expanded beyond the initial `5 / 8 / 5 / 5 / 5` baseline to include `S1` structural ingestion, `V7a`/`V7b` post-death flags, 2-tier RxNorm drug normalization (`N_DRUG_*`), Globulin/eGFR unit rules (`U3`/`U4`), and `34` automated tests across Phases 1–4.

---

## 1. Pipeline Stages (`S1`–`S5`)

| Stage | Module | Responsibility |
|---|---|---|
| `S1` Ingest | [`src/clinical/ingest.py`](../src/clinical/ingest.py) | Verifies required CSV files and columns, enforces UTF-8 and consistent line endings, loads all columns as `VARCHAR` with `store_rejects=true` (`S1_CSV_STRUCTURAL`), and assigns 1-based `source_row_num`. |
| `S2` Validate | [`src/clinical/validate.py`](../src/clinical/validate.py) | Executes pure DuckDB SQL validation with fixed first-match-wins quarantine precedence (`V1–V5, V8`) and non-quarantining flags (`V6, V7a, V7b`) on literal 10-character dates. |
| `S3` Normalize | [`src/clinical/normalize.py`](../src/clinical/normalize.py), [`src/clinical/drugs.py`](../src/clinical/drugs.py) | Deduplicates rows (`N2` before `U5`), flags semantic duplicates (`N3`), tracks deliberate blanks (`N4`/`N5`), normalizes medications via 2-tier RxNorm + regex, standardizes lab units (`U1–U5`), and computes pre-privacy cohort funnels. |
| `S4` Privacy | [`src/clinical/privacy.py`](../src/clinical/privacy.py) | Computes `age_at_event` and `age_at_as_of` pre-shift, replaces identifiers with domain-separated HMAC-SHA256 tokens (`NULL` preserved for blanks), applies deterministic non-zero per-patient date shifts in `[-180, +180]`, drops PII/cost/geo/demographic columns, and writes `clean.duckdb.tmp`. |
| `S5` Verify & Swap | [`src/clinical/verify.py`](../src/clinical/verify.py), [`src/clinical/report.py`](../src/clinical/report.py) | Asserts `clean_rows == norm_rows`, unique `patient_token`, zero orphan rows, schema allowlist, cohort invariance, and 3-layer PII scans (SQL, report text, 4 MB binary byte scan); writes `output/run_report.md`; atomically swaps `clean.duckdb`; deletes `staging.duckdb`. |

---

## 2. Ingestion & Validation Rules (`S1`, `V1`–`V8`)

Quarantine rules are evaluated in fixed precedence order (first match wins). Non-quarantining flags (`V6`, `V7a`, `V7b`) record audit entries while retaining the row.

| Rule Code | Audit Action | Scope | Description |
|---|---|---|---|
| `S1_CSV_STRUCTURAL` | `REJECT_STRUCTURAL` | All CSVs | Malformed CSV row rejected during strict `read_csv` parsing. |
| `V1_BLANK_KEY` | `QUARANTINE` | All CSVs | Missing required identifier (`Id`, `PATIENT`) or clinical code (`CODE`). |
| `V2_CONFLICTING_PATIENT_ID` | `QUARANTINE` | `patients.csv` | Conflicting duplicate patient `Id` across non-row-number columns. |
| `V3_ORPHAN_PATIENT` | `QUARANTINE` | Child CSVs | Event references a `PATIENT` `Id` absent from `valid_patients`. |
| `V4_INVALID_DATE` | `QUARANTINE` | All CSVs | Blank, malformed, or impossible calendar date/time (e.g., `2025-02-30`). |
| `V5_DATE_OUT_OF_RANGE` | `QUARANTINE` | All CSVs | Required date precedes patient `BIRTHDATE` or exceeds `--as-of`. |
| `V6_DEATHDATE` | `FLAG_NULLIFIED` | `patients.csv` | Invalid, pre-birth, or future `DEATHDATE` nullified while keeping patient. |
| `V6_STOP` | `FLAG_NULLIFIED` | `conditions.csv`, `medications.csv` | Invalid `STOP` or `STOP < START` nullified while keeping event. |
| `V7A_POST_DEATH_START` | `FLAG_KEPT` | Child CSVs | Event `START`/`DATE` occurs after patient post-V6 `DEATHDATE` (kept & flagged; excluded in `v7_sensitivity` funnel). |
| `V7B_POST_DEATH_STOP` | `FLAG_KEPT` | `conditions.csv`, `medications.csv` | Event post-V6 `STOP` occurs after patient post-V6 `DEATHDATE` (kept & flagged). |
| `V8_INVALID_NUMERIC_VALUE` | `QUARANTINE` | `observations.csv` | Blank, non-numeric, or non-finite `VALUE` on a `numeric` observation. |

---

## 3. Normalization Rules (`N1`–`N5`, Drugs, `U1`–`U5`)

### Row, Date & Blank Normalization (`N1`–`N5`)

| Rule / Code | Audit Action | Description |
|---|---|---|
| `N1` (Literal Date Slicing) | — | Preserves literal 10-character `YYYY-MM-DD` dates across UTC and offset timestamps without timezone conversion. |
| `N2_EXACT_DUPLICATE` | `DUPLICATE_REMOVED` | Exact duplicate row across all raw CSV columns removed (lowest `source_row_num` kept); runs before `U5` modal-unit inference. |
| `N3_SEMANTIC_DUPLICATE` | `FLAG_KEPT` | Semantic duplicate event flagged and kept post-N2. |
| `N4` / `N5` (Deliberate Blanks) | — | Aggregate tracking of expected blanks (`DEATHDATE`, `STOP`, `ENCOUNTER`, non-numeric `UNITS`, `REASONCODE`, `REASONDESCRIPTION`) in `BlankSummary`. |

### 2-Tier Drug Normalization (`medications.csv`)

| Rule Code | Audit Action | Description |
|---|---|---|
| Tier 1 (RxNorm JSON) | — | Exact match against offline 161-code RxNorm lookup when `DESCRIPTION` agrees. |
| `N_DRUG_CODE_DESC_MISMATCH` | `FLAG_KEPT` | RxNorm `CODE` disagreed with `DESCRIPTION`; normalized from `DESCRIPTION` via Tier 2 regex. |
| `N_DRUG_REGEX_FALLBACK` | `FLAG_KEPT` | Unseen RxNorm `CODE` normalized via Tier 2 regex cleaner. |
| `N_DRUG_UNKNOWN` | `FLAG_KEPT` | Tier 2 regex cleaner yielded empty ingredients; set to `unknown`. |

### Lab Unit Normalization (`U1`–`U5`, `observations.csv`)

| Rule Code | Audit Action | Description |
|---|---|---|
| `U1_HBA1C_CONVERTED` | `NORMALIZED` | Converted HbA1c (`4548-4`) from `mmol/mol` to `%` via NGSP formula (`0.09148 * val + 2.152`). |
| `U1_HBA1C_BAD_UNIT` | `QUARANTINE` | HbA1c (`4548-4`) row non-numeric or missing valid unit (`%` or `mmol/mol`). |
| `U2_UNIT_RELABELED` | `NORMALIZED` | Relabeled liver enzyme (`6768-6`, `1742-6`, `1920-8`) unit from `[iU]/L` to `U/L` (1:1). |
| `U2_LIVER_BAD_UNIT` | `QUARANTINE` | Unexpected or blank unit for liver enzyme (`6768-6`, `1742-6`, `1920-8`). |
| `U3_GLOBULIN_CONVERTED` | `NORMALIZED` | Converted Globulin (`10834-0`) `>= 10` from `g/L` to `g/dL` (`/ 10.0`). |
| `U3_GLOBULIN_RELABELED` | `NORMALIZED` | Relabeled Globulin (`10834-0`) `< 10` from `g/L` to `g/dL` (1:1). |
| `U3_GLOBULIN_BAD_UNIT` | `QUARANTINE` | Unexpected or blank unit for Globulin (`10834-0`). |
| `U4_EGFR_RELABELED` | `FLAG_KEPT` | Relabeled eGFR (`33914-3`) from `mL/min` to `mL/min/{1.73_m2}` (1:1). |
| `U4_EGFR_BAD_UNIT` | `QUARANTINE` | Unexpected or blank unit for eGFR (`33914-3`). |
| `U5_NON_MODAL_UNIT` | `QUARANTINE` | Numeric observation with non-modal unit quarantined post-N2. |
| `U5_MISSING_UNIT` | `QUARANTINE` | Numeric observation missing unit where code has a modal unit. |

---

## 4. Unit & Integration Test Suite (`tests/`)

Run the full suite with `uv run pytest -v`:

| Test File | Tests | Coverage |
|---|---|---|
| [`tests/test_phase1.py`](../tests/test_phase1.py) | 5 | Missing file/column fail-fast, structural CSV rejects (`S1`) & `source_row_num`, `S2` validation precedence (`V1–V8`), CLI JSON output & DB recreation. |
| [`tests/test_phase2.py`](../tests/test_phase2.py) | 6 | `N1–N3` & `N2` before `U5`, 2-tier drug normalization & mismatch fallback, `U1–U5` unit rules, `U3` Globulin branches, cohort funnel leap-year & `V7b` regression. |
| [`tests/test_phase3.py`](../tests/test_phase3.py) | 4 | HMAC determinism/domain separation/nulls/schema, date shifting & cohort invariance, `S5` rollback & Windows lock handling, secret env/auto-generation. |
| [`tests/test_phase4.py`](../tests/test_phase4.py) | 19 | `T1–T5` bad-input & suppression suite, research-question filters, strict Pydantic allowlists & sanitized errors, health/audit/concurrency, Researcher UI & OpenAPI hygiene, `F1–F6` privacy hardening, encoding/line-ending rejection, `Q1–Q3` cohort query semantics. |

---

## 5. Bad-Input & API Security Tests (`T1`–`T5` + API Checks)

Run the bad-input suite with `uv run pytest tests/test_phase4.py -k "bad_input" -v`:

| Case | Input | Expected Outcome |
|---|---|---|
| `T1` (`mmol/mol` conversion) | HbA1c `48 mmol/mol` | Converted via `U1_HBA1C_CONVERTED` (`NORMALIZED`) to `~6.543%` and counted in `> 5.7%`. |
| `T2` (Wrong lab unit) | HbA1c `120 mg/dL` | Quarantined via `U1_HBA1C_BAD_UNIT` (`QUARANTINE`) and recorded in `audit`. |
| `T3` (Impossible date) | Condition `START=2025-02-30` | Quarantined via `V4_INVALID_DATE` (`QUARANTINE`) and excluded from clean tables. |
| `T4` (Orphan patient) | Condition `PATIENT=P_UNKNOWN_999` | Quarantined via `V3_ORPHAN_PATIENT` (`QUARANTINE`) with zero orphan rows in `clean.duckdb`. |
| `T5` (Small cohort `0`, `1`, `9`) | `{"lab": {"code": "4548-4", "operator": ">", "value": 99.0}}` | `200` `{"suppressed": true, "patient_count": null, "reason": "Count withheld to protect patient privacy."}` (identical for `0–9`). |
| API operator injection | `{"lab": {"code": "4548-4", "operator": "> 0 OR 1=1", "value": 5.7}}` | `422` `{"error": "validation_error", "message": "Invalid request payload.", "fields": ["body.lab.operator"]}` (input not echoed). |
| API unknown extra field | `{"diagnosis_code": "44054006", "extra_field": "SECRET_XYZ"}` | `422` `{"error": "validation_error", "message": "Invalid request payload.", "fields": ["body.extra_field"]}` (extra value not echoed). |
| Encoding / line endings | Latin-1 CSV or mixed CRLF/LF line endings | `clinical run` exits `1` and preserves any existing `clean.duckdb`. |
