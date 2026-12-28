# Arca Demo Script

Short recording walkthrough covering dataset preparation, the primary research question, the `T1-T5` bad-input suite, and API validation checks.

## 1. Prepare the Dataset and Start the Server

```bash
uv run clinical run --data real_data --as-of 2026-12-28
uv run clinical serve --db output/clean.duckdb
```

Notice that `./.arca_secret` is created outside `output/` (and gitignored), and `output/run_report.md` masks any `1–9` audit counts as `<10`.

## 2. Primary Research Question

- Open `http://127.0.0.1:8000/` in a browser, click **Load primary research question**, then click **Count patients** to see `101 patients match your criteria.` (on `real_data` with `--as-of 2026-12-28`; exact count depends on the dataset).
- Or call the endpoint directly:

```bash
curl http://127.0.0.1:8000/query/research-question
```

Expected: `200 OK` with `"suppressed": false` and `"patient_count": 101` (on `real_data`).

## 3. Pipeline Bad-Input Suite (`T1-T5`) & Audit Reasons

Run the automated bad-input & suppression suite:

```bash
uv run pytest tests/test_phase4.py -k "bad_input" -v
```

Concrete pipeline audit entries (`rule_code`, `action`, `column_name`, `reason`) and API behaviors verified by `T1-T5` (and inspectable via `GET /audit/summary` or `output/run_report.md`):

- **T1 (`48 mmol/mol` HbA1c)**: Kept and converted to `~6.543%` (`> 5.7%`), audited as:
  - `rule_code`: `U1_HBA1C_CONVERTED`, `action`: `NORMALIZED`, `column_name`: `UNITS`, `reason`: `"Converted HbA1c from mmol/mol to %"`
- **T2 (Wrong HbA1c unit `120 mg/dL`)**: Quarantined and excluded from `clean.duckdb`, audited as:
  - `rule_code`: `U1_HBA1C_BAD_UNIT`, `action`: `QUARANTINE`, `column_name`: `UNITS`, `reason`: `"Unexpected or blank unit for HbA1c 4548-4"`
- **T3 (Impossible date `START=2025-02-30`)**: Quarantined and excluded from `clean.duckdb`, audited as:
  - `rule_code`: `V4_INVALID_DATE`, `action`: `QUARANTINE`, `column_name`: `START`, `reason`: `"Blank or invalid START"`
- **T4 (Unknown `PATIENT=P_UNKNOWN_999`)**: Quarantined with zero orphan rows in `clean.duckdb`, audited as:
  - `rule_code`: `V3_ORPHAN_PATIENT`, `action`: `QUARANTINE`, `column_name`: `PATIENT`, `reason`: `"PATIENT not in valid_patients"`
- **T5 (Narrow query matching `1` patient vs `0` or `9` patients)**: Both return the exact same `200` payload (`{"suppressed": true, "patient_count": null, "reason": "Count withheld to protect patient privacy."}`).
- **Additional data-hygiene audit reasons**:
  - Out-of-range HbA1c (`<= 0` or `> 25 %` after conversion): `U1_HBA1C_OUT_OF_RANGE` (`QUARANTINE`, `VALUE`, `"HbA1c value <= 0 or > 25 % after conversion"`)
  - Non-`numeric`/`text` observation `TYPE`: `V10_INVALID_OBS_TYPE` (`QUARANTINE`, `TYPE`, `"Observation TYPE must be numeric or text"`)
  - Malformed `CODE` (not matching `^[A-Za-z0-9.\-]{1,32}$`): `V9_INVALID_CODE` (`QUARANTINE`, `CODE`, `"Invalid CODE format"`)

## 4. API Validation, Audit & Suppression Checks

1. **Operator injection (`422`, input not echoed)**:

```bash
curl -X POST http://127.0.0.1:8000/query/count \
  -H "Content-Type: application/json" \
  -d '{"lab": {"code": "4548-4", "operator": "> 0 OR 1=1", "value": 5.7}}'
```

Expected: `422` with `{"error": "validation_error", "message": "Invalid request payload.", "fields": ["body.lab.operator"]}`.

2. **Unknown extra field (`422`, extra field rejected)**:

```bash
curl -X POST http://127.0.0.1:8000/query/count \
  -H "Content-Type: application/json" \
  -d '{"diagnosis_code": "44054006", "extra_field": "SECRET_XYZ"}'
```

Expected: `422` with `"error": "validation_error"` and no `"SECRET_XYZ"` in the response.

3. **Small-cell suppression (`200`, count withheld)**:

```bash
curl -X POST http://127.0.0.1:8000/query/count \
  -H "Content-Type: application/json" \
  -d '{"lab": {"code": "4548-4", "operator": ">", "value": 99.0}}'
```

Expected: `200` with `{"suppressed": true, "patient_count": null, "reason": "Count withheld to protect patient privacy."}`.

4. **Masked audit summary (`200`, counts `1–9` returned as `"<10"`)**:

```bash
curl http://127.0.0.1:8000/audit/summary
```
