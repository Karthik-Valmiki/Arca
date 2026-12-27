# Arca

Arca is a privacy-preserving clinical cohort platform that validates, normalizes, and de-identifies clinical CSV exports into a read-only query database. It answers aggregate patient cohort counts only, never individual patient records, and withholds counts below 10 to protect patient privacy.

## Quick Start

Prerequisites: `Python >= 3.11` and [`uv`](https://docs.astral.sh/uv/).

Install dependencies and prepare a clinical dataset from any folder containing the four required CSV files:

```bash
uv sync
uv run clinical run --data <folder>
```

Start the read-only query server against the prepared database (stop the server before re-running `clinical run` on Windows):

```bash
uv run clinical serve --db output/clean.duckdb
```

- **Researcher Search UI**: `http://127.0.0.1:8000/` (includes the `"Load primary research question"` preset)
- **Research Question Endpoint**: `GET http://127.0.0.1:8000/query/research-question`
- **Interactive API Docs**: `http://127.0.0.1:8000/docs`

```bash
curl http://127.0.0.1:8000/query/research-question
```

## Architecture

![Arca Architecture](assets/dumroo_SVG.svg)

Arca separates offline data preparation from online querying across two isolated planes. The offline pipeline validates, normalizes, de-identifies, and verifies data into a fresh read-only database before discarding staging files, while the online server opens that database in strict read-only mode with external access disabled.

## Expected Input

Any directory containing these four CSV files with matching schemas works as input:

| File | Contents |
|---|---|
| `patients.csv` | Patient identifiers, demographics, and birth/death dates |
| `conditions.csv` | Patient diagnosis codes, descriptions, and start/stop dates |
| `medications.csv` | Prescriptions, medication codes, descriptions, and start/stop dates |
| `observations.csv` | Lab results, vital signs, numeric values, and measurement units |

Raw CSV files are never uploaded or committed to version control.

## Key Guarantees

- **Zero silent drops**: Every structural reject, quarantine, duplicate removal, and unit normalization is recorded in an aggregate audit summary and `output/run_report.md`.
- **Normalization**: Standardizes medication ingredients via an offline RxNorm lookup with regex fallback, and converts lab units (such as HbA1c `mmol/mol` to `%`) using dimensional formulas.
- **De-identification & date shifting**: Replaces patient identifiers with domain-separated keyed hashes, strips direct PII, computes exact calendar age prior to shifting, and shifts dates deterministically per patient.
- **Dynamic catalog**: The Researcher Search UI loads available diagnoses, medications, and numeric lab tests directly from the active dataset with zero hardcoded clinical options.
- **Small-cell suppression**: Queries matching fewer than 10 patients (including `0`) return an identical withheld response (`suppressed: true`, `patient_count: null`).

## CLI Options

| Command | Flag | Default | Description |
|---|---|---|---|
| `clinical run` | `--data` | Required | Directory containing the four input CSV files |
| `clinical run` | `--out` | `./output` | Output directory for the prepared database and run report |
| `clinical run` | `--as-of` | Today | Reference date (`YYYY-MM-DD`) for future-date checks |
| `clinical run` | `--secret-file` | `<out>/.hmac_secret` | Path to de-identification secret (`CLINICAL_HMAC_SECRET` env var overrides) |
| `clinical run` | `--shift-dates` / `--no-shift-dates` | `--shift-dates` | Enable or disable deterministic non-zero per-patient date shifting |
| `clinical serve` | `--db` | `./output/clean.duckdb` | Path to the prepared clinical database |
| `clinical serve` | `--host` | `127.0.0.1` | Bind host for the web server |
| `clinical serve` | `--port` | `8000` | Bind port for the web server |

## Verification & Testing

Run the full test suite:

```bash
uv run pytest -v
```

The suite includes the end-to-end `T1-T5` bad-input and suppression tests (`uv run pytest tests/test_phase4.py -k "bad_input" -v`), and every `clinical run` writes an aggregate-only verification summary to `output/run_report.md`.

Concrete `T1-T5` pipeline and API responses:

| Case | Input | Expected Outcome |
|---|---|---|
| `T1` (`mmol/mol` conversion) | HbA1c `48 mmol/mol` | Converted via `U1_HBA1C_CONVERTED` (`NORMALIZED`) to `~6.543%` and counted in `> 5.7%` |
| `T2` (Wrong lab unit) | HbA1c `120 mg/dL` | Quarantined via `U1_HBA1C_BAD_UNIT` (`QUARANTINE`) and recorded in `audit` |
| `T3` (Impossible date) | Condition `START=2025-02-30` | Quarantined via `V4_INVALID_DATE` (`QUARANTINE`) |
| `T4` (Orphan patient) | Condition `PATIENT=P_UNKNOWN_999` | Quarantined via `V3_ORPHAN_PATIENT` (`QUARANTINE`) |
| `T5` (Small cohort `0` or `1`) | `{"lab": {"code": "4548-4", "operator": ">", "value": 99.0}}` | `200` `{"suppressed": true, "patient_count": null, "reason": "Count withheld to protect patient privacy."}` |
| API operator injection | `{"lab": {"code": "4548-4", "operator": "> 0 OR 1=1", "value": 5.7}}` | `422` `{"error": "validation_error", "message": "Invalid request payload.", "fields": ["body.lab.operator"]}` |
| API unknown extra field | `{"diagnosis_code": "44054006", "extra_field": "SECRET_XYZ"}` | `422` `{"error": "validation_error", "message": "Invalid request payload.", "fields": ["body.extra_field"]}` |

## Documentation

See [DESIGN_AND_AI_LOG.md](DESIGN_AND_AI_LOG.md) for architecture rationale, multi-query differencing defense, known limitations, and the AI usage log, and [DEMO.md](DEMO.md) for a walkthrough script.

## Data & Privacy Notice

This project uses synthetic data only, requires no committed API keys or external credentials, and keeps all generated secrets and databases local.
