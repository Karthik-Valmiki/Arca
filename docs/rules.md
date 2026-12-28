# Arca Rules Reference

This document catalogs the active pipeline stages, validation rules, normalization rules, unit tests, and bad-input checks implemented in Arca.

> [!NOTE]
> The rule set has expanded beyond the initial `5 / 8 / 5 / 5 / 5` baseline to include `S1` structural ingestion & ID trimming, `V7a`/`V7b` post-death flags, `V9`/`V10` code and observation-type checks, 2-tier RxNorm drug normalization with brand mapping (`N_DRUG_*`), Globulin/eGFR unit rules (`U3`/`U4`), HbA1c bounds (`U1_HBA1C_OUT_OF_RANGE`), and `40` automated tests across Phases 1–4.

---

## 1. Pipeline Stages (`S1`–`S5`)

| Stage | Module | Responsibility |
|---|---|---|
| `S1` Ingest | [`src/clinical/ingest.py`](../src/clinical/ingest.py) | Verifies required CSV files and columns, enforces UTF-8 and consistent line endings, loads all columns as `VARCHAR` with `store_rejects=true` (`S1_CSV_STRUCTURAL`), trims `patients.Id` and child `PATIENT` keys once, and assigns 1-based `source_row_num`. |
| `S2` Validate | [`src/clinical/validate.py`](../src/clinical/validate.py) | Executes pure DuckDB SQL validation with fixed first-match-wins quarantine precedence (`V1–V5, V8–V10`) and non-quarantining flags (`V6, V7a, V7b`) on literal 10-character dates. |
| `S3` Normalize | [`src/clinical/normalize.py`](../src/clinical/normalize.py), [`src/clinical/drugs.py`](../src/clinical/drugs.py) | Deduplicates rows (`N2` before `U5`), flags semantic duplicates (`N3`), tracks deliberate blanks (`N4`/`N5`), normalizes medications via 2-tier RxNorm + brand mapping + regex, standardizes lab units (`U1–U5`) with `NULL` `canonical_unit` on non-numeric rows and `0 < HbA1c <= 25%` bounds, and computes pre-privacy cohort funnels. |
| `S4` Privacy | [`src/clinical/privacy.py`](../src/clinical/privacy.py) | Resolves the HMAC secret (default `./.arca_secret`), computes `age_at_event` and `age_at_as_of` pre-shift, replaces identifiers with domain-separated HMAC-SHA256 tokens (`NULL` preserved for blanks), applies deterministic non-zero per-patient date shifts in `[-180, +180]`, drops PII/cost/geo/demographic columns, suppresses rare descriptions/text values/non-lexicon drug ingredients (`< 10` patients), and writes `clean.duckdb.tmp`. |
| `S5` Verify & Swap | [`src/clinical/verify.py`](../src/clinical/verify.py), [`src/clinical/report.py`](../src/clinical/report.py) | Asserts `clean_rows == norm_rows`, unique `patient_token`, zero orphan rows, schema allowlist, cohort invariance, and 3-layer PII scans (SQL, report text, 4 MB non-numeric binary byte scan); writes `output/run_report.md` (with `1–9` audit counts masked and no Globulin min/max); atomically swaps `clean.duckdb`; deletes `staging.duckdb`. |

---

## 2. Ingestion & Validation Rules (`S1`, `V1`–`V10`)

Quarantine rules are evaluated in fixed precedence order (first match wins). Non-quarantining flags (`V6`, `V7a`, `V7b`) record audit entries while retaining the row.

| Rule Code | Audit Action | Scope | Description | Why |
|---|---|---|---|---|
| `S1_CSV_STRUCTURAL` | `REJECT_STRUCTURAL` | All CSVs | Malformed CSV row rejected during strict `read_csv` parsing. | Prevents ragged columns or unescaped quotes from shifting values across fields or aborting ingestion silently. |
| `V1_BLANK_KEY` | `QUARANTINE` | All CSVs | Missing required identifier (`Id`, `PATIENT`) or clinical code (`CODE`). | Rows without a join key or clinical code cannot be linked to a patient or queried reliably. |
| `V2_CONFLICTING_PATIENT_ID` | `QUARANTINE` | `patients.csv` | Conflicting duplicate patient `Id` across non-row-number columns. | Avoids silently picking an arbitrary demographic/birth record when the same `Id` has contradictory patient attributes. |
| `V3_ORPHAN_PATIENT` | `QUARANTINE` | Child CSVs | Event references a `PATIENT` `Id` absent from `valid_patients`. | Enforces referential integrity so every clean event belongs to a valid de-identified patient with a known `birth_date`. |
| `V4_INVALID_DATE` | `QUARANTINE` | All CSVs | Blank, malformed, or impossible calendar date/time (e.g., `2025-02-30`). | Prevents impossible or unparseable dates from breaking age calculations or temporal ordering. |
| `V5_DATE_OUT_OF_RANGE` | `QUARANTINE` | All CSVs | Required date precedes patient `BIRTHDATE` or exceeds `--as-of`. | Rejects biologically impossible pre-birth events and future-dated records beyond the snapshot cutoff. |
| `V6_DEATHDATE` | `FLAG_NULLIFIED` | `patients.csv` | Invalid, pre-birth, or future `DEATHDATE` nullified while keeping patient. | Keeps valid patient and event history while preventing a corrupt `DEATHDATE` from corrupting survival or `V7` checks. |
| `V6_STOP` | `FLAG_NULLIFIED` | `conditions.csv`, `medications.csv` | Invalid `STOP` or `STOP < START` nullified while keeping event. | Preserves valid `START` exposure/diagnosis records instead of discarding an entire event for a corrupt end date. |
| `V7A_POST_DEATH_START` | `FLAG_KEPT` | Child CSVs | Event `START`/`DATE` occurs after patient post-V6 `DEATHDATE` (kept & flagged; excluded in `v7_sensitivity` funnel). | Retains administrative/post-mortem entries (e.g., late lab/billing logs) while allowing sensitivity analysis to exclude them. |
| `V7B_POST_DEATH_STOP` | `FLAG_KEPT` | `conditions.csv`, `medications.csv` | Event post-V6 `STOP` occurs after patient post-V6 `DEATHDATE` (kept & flagged). | Flags end dates recorded after death (e.g., prescription refills closed post-mortem) without losing the exposure record. |
| `V8_INVALID_NUMERIC_VALUE` | `QUARANTINE` | `observations.csv` | Blank, non-numeric, or non-finite `VALUE` on a `numeric` observation. | Prevents `NaN`, `Inf`, or non-numeric strings from corrupting numeric lab thresholds and aggregations. |
| `V9_INVALID_CODE` | `QUARANTINE` | Child CSVs | `CODE` does not match `^[A-Za-z0-9.\-]{1,32}$`. | Blocks free-text PII or malformed strings planted in `CODE` from entering `clean.duckdb` or `/catalog`. |
| `V10_INVALID_OBS_TYPE` | `QUARANTINE` | `observations.csv` | Observation `TYPE` is not `numeric` or `text`. | Audits unexpected observation types instead of silently dropping their `VALUE` as `NULL`. |

---

## 3. Normalization Rules (`N1`–`N5`, Drugs, `U1`–`U5`)

### Row, Date & Blank Normalization (`N1`–`N5`)

| Rule / Code | Audit Action | Description | Why |
|---|---|---|---|
| `N1` (Literal Date Slicing) | — | Preserves literal 10-character `YYYY-MM-DD` dates across UTC and offset timestamps without timezone conversion. | Prevents timezone offsets (e.g. `23:30:00-05:00`) from shifting an event's calendar date across `--as-of` or comparison boundaries. |
| `N2_EXACT_DUPLICATE` | `DUPLICATE_REMOVED` | Exact duplicate row across all raw CSV columns removed (lowest `source_row_num` kept); runs before `U5` modal-unit inference. | Eliminates export duplicates before modal-unit voting so repeated identical rows cannot skew `U5` unit selection. |
| `N3_SEMANTIC_DUPLICATE` | `FLAG_KEPT` | Semantic duplicate event flagged and kept post-N2. | Surfaces repeated clinical entries across distinct encounters for auditability without discarding potentially distinct records. |
| `N4` / `N5` (Deliberate Blanks) | — | Aggregate tracking of expected blanks (`DEATHDATE`, `STOP`, `ENCOUNTER`, non-numeric `UNITS`, `REASONCODE`, `REASONDESCRIPTION`) in `BlankSummary`. | Distinguishes normal clinical blanks (alive patients, ongoing conditions/meds) from missing-data errors. |

### 2-Tier Drug Normalization (`medications.csv`)

| Rule Code | Audit Action | Description | Why |
|---|---|---|---|
| Tier 1 (RxNorm JSON) | — | Exact match against offline 161-code RxNorm lookup when `DESCRIPTION` (after brand mapping) agrees. | Provides deterministic, audited generic ingredient mapping without external network calls. |
| `N_DRUG_CODE_DESC_MISMATCH` | `FLAG_KEPT` | RxNorm `CODE` disagreed with `DESCRIPTION`; normalized from `DESCRIPTION` via brand mapping + Tier 2 regex. | Prevents mislabeled RxNorm codes from assigning the wrong active ingredient (e.g., lisinopril code with atorvastatin text). |
| `N_DRUG_REGEX_FALLBACK` | `FLAG_KEPT` | Unseen RxNorm `CODE` normalized via brand mapping + Tier 2 regex cleaner (`S4` keeps non-lexicon ingredients only if held by `>= 10` patients). | Recovers known ingredients on unseen codes in staging while preventing rare free text from leaking into `clean.duckdb`. |
| `N_DRUG_UNKNOWN` | `FLAG_KEPT` | Tier 2 regex cleaner yielded empty ingredients; set to `unknown`. | Makes unparseable medication strings explicit instead of crashing or retaining raw text. |

### Lab Unit Normalization (`U1`–`U5`, `observations.csv`)

| Rule Code | Audit Action | Description | Why |
|---|---|---|---|
| `U1_HBA1C_CONVERTED` | `NORMALIZED` | Converted HbA1c (`4548-4`) from `mmol/mol` to `%` via NGSP formula (`0.09148 * val + 2.152`). | Aligns IFCC (`mmol/mol`) and NGSP (`%`) HbA1c results onto a single `%` scale for threshold queries. |
| `U1_HBA1C_BAD_UNIT` | `QUARANTINE` | HbA1c (`4548-4`) row non-numeric or missing valid unit (`%` or `mmol/mol`). | Prevents incompatible or ambiguous units (e.g., `mg/dL`) from being compared against `%` HbA1c cutoffs. |
| `U1_HBA1C_OUT_OF_RANGE` | `QUARANTINE` | HbA1c (`4548-4`) value `<= 0` or `> 25 %` after conversion. | Rejects physiologically impossible or mis-scaled HbA1c measurements after unit normalization. |
| `U2_UNIT_RELABELED` | `NORMALIZED` | Relabeled liver enzyme (`6768-6`, `1742-6`, `1920-8`) unit from `[iU]/L` to `U/L` (1:1). | Unifies equivalent UCUM/Synthea unit spellings without altering numeric values. |
| `U2_LIVER_BAD_UNIT` | `QUARANTINE` | Unexpected or blank unit for liver enzyme (`6768-6`, `1742-6`, `1920-8`). | Keeps enzyme queries restricted to compatible activity units (`U/L`). |
| `U3_GLOBULIN_CONVERTED` | `NORMALIZED` | Converted Globulin (`10834-0`) `>= 10` from `g/L` to `g/dL` (`/ 10.0`). | Corrects true `g/L` Globulin values (10x scale) to canonical `g/dL`. |
| `U3_GLOBULIN_RELABELED` | `FLAG_KEPT` | Relabeled Globulin (`10834-0`) `< 10` from `g/L` to `g/dL` (1:1). | Handles Synthea's unit-label anomaly where `< 10` values were already on the `g/dL` scale despite a `g/L` label, while flagging the assumption. |
| `U3_GLOBULIN_BAD_UNIT` | `QUARANTINE` | Unexpected or blank unit for Globulin (`10834-0`). | Prevents unverified units from mixing into `g/dL` Globulin distributions. |
| `U4_EGFR_RELABELED` | `FLAG_KEPT` | Relabeled eGFR (`33914-3`) from `mL/min` to `mL/min/{1.73_m2}` (1:1). | Preserves Synthea eGFR rows emitted with an abbreviated unit label while flagging the BSA-indexed assumption. |
| `U4_EGFR_BAD_UNIT` | `QUARANTINE` | Unexpected or blank unit for eGFR (`33914-3`). | Isolates incompatible eGFR units from clean numeric results. |
| `U5_NON_MODAL_UNIT` | `QUARANTINE` | Numeric observation with non-modal unit quarantined post-N2. | Guarantees every remaining generic lab code has a single consistent `canonical_unit` instead of mixing incomparable units. |
| `U5_MISSING_UNIT` | `QUARANTINE` | Numeric observation missing unit where code has a modal unit. | Prevents unitless values from silently mixing with unit-bearing measurements of the same code. |

---

## 4. Unit & Integration Test Suite (`tests/`)

Run the full suite with `uv run pytest -v`:

| Test File | Tests | Coverage |
|---|---|---|
| [`tests/test_phase1.py`](../tests/test_phase1.py) | 6 | Missing file/column fail-fast, structural CSV rejects (`S1`) & `source_row_num`, `S2` validation precedence (`V1–V8`), trimmed patient IDs (`"P1"` vs `" P1"` identical/conflicting), CLI JSON output & DB recreation. |
| [`tests/test_phase2.py`](../tests/test_phase2.py) | 8 | `N1–N3` & `N2` before `U5`, 2-tier drug normalization & mismatch fallback, brand-name mapping before mismatch, `U1–U5` unit rules, `U3` Globulin branches, HbA1c bounds & non-numeric/text `TYPE` audit, cohort funnel leap-year & `V7b` regression. |
| [`tests/test_phase3.py`](../tests/test_phase3.py) | 4 | HMAC determinism/domain separation/nulls/schema, date shifting & cohort invariance, `S5` rollback & Windows lock handling, secret env/auto-generation at `./.arca_secret`. |
| [`tests/test_phase4.py`](../tests/test_phase4.py) | 22 | `T1–T5` bad-input & suppression suite, research-question filters, strict Pydantic allowlists & sanitized errors, health/audit/concurrency, Researcher UI & OpenAPI hygiene, `F1–F6` privacy hardening, PII false-positive & free-text blocking checks, audit `1–9` masking & Globulin min/max removal, encoding/line-ending rejection, `Q1–Q3` cohort query semantics. |

---

## 5. Bad-Input & API Security Tests (`T1`–`T5` + API Checks)

Run the bad-input suite with `uv run pytest tests/test_phase4.py -k "bad_input" -v`:

| Case | Input | Expected Outcome |
|---|---|---|
| `T1` (`mmol/mol` conversion) | HbA1c `48 mmol/mol` | Converted via `U1_HBA1C_CONVERTED` (`NORMALIZED`) to `~6.543%` (`Converted HbA1c from mmol/mol to %`) and counted in `> 5.7%`. |
| `T2` (Wrong lab unit) | HbA1c `120 mg/dL` | Quarantined via `U1_HBA1C_BAD_UNIT` (`QUARANTINE`, `Unexpected or blank unit for HbA1c 4548-4`) and recorded in `audit`. |
| `T3` (Impossible date) | Condition `START=2025-02-30` | Quarantined via `V4_INVALID_DATE` (`QUARANTINE`, `Blank or invalid START`) and excluded from clean tables. |
| `T4` (Orphan patient) | Condition `PATIENT=P_UNKNOWN_999` | Quarantined via `V3_ORPHAN_PATIENT` (`QUARANTINE`, `PATIENT not in valid_patients`) with zero orphan rows in `clean.duckdb`. |
| `T5` (Small cohort `0`, `1`, `9`) | `{"lab": {"code": "4548-4", "operator": ">", "value": 99.0}}` | `200` `{"suppressed": true, "patient_count": null, "reason": "Count withheld to protect patient privacy."}` (identical for `0–9`). |
| API operator injection | `{"lab": {"code": "4548-4", "operator": "> 0 OR 1=1", "value": 5.7}}` | `422` `{"error": "validation_error", "message": "Invalid request payload.", "fields": ["body.lab.operator"]}` (input not echoed). |
| API unknown extra field | `{"diagnosis_code": "44054006", "extra_field": "SECRET_XYZ"}` | `422` `{"error": "validation_error", "message": "Invalid request payload.", "fields": ["body.extra_field"]}` (extra value not echoed). |
| Encoding / line endings | Latin-1 CSV or mixed CRLF/LF line endings | `clinical run` exits `1` and preserves any existing `clean.duckdb`. |
