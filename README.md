<div align="center">

# Arca

**Offline clinical CSV preparation and read-only aggregate cohort query engine.**

[Setup](#setup) · [Features](#features) · [CLI](#cli) · [API](#api) · [Input Schema](#input-schema) · [Testing](#testing) · [Docs](#docs)

</div>

---

## Features

- **Strict Ingestion (`S1`)** — Enforces UTF-8 encoding, consistent `LF`/`CRLF` line endings, required columns, and `store_rejects=true` structural parsing.
- **Deterministic Validation (`S2`)** — Fixed-precedence DuckDB SQL quarantine (`V1`–`V5`, `V8`–`V10`) and non-quarantining flags (`V6`, `V7a`, `V7b`).
- **Normalization (`S3`)** — Exact deduplication (`N2`) before modal-unit inference (`U5`), 2-tier RxNorm + brand/regex drug mapping, and lab unit standardization (`U1`–`U5`, HbA1c `mmol/mol` → `%`).
- **De-identification (`S4`)** — Domain-separated HMAC-SHA256 tokens (`./.arca_secret`), deterministic non-zero per-patient date shifts (`[-180, +180]` days), column allowlisting, and `< 10` rare-text suppression.
- **Verification & Atomic Swap (`S5`)** — Asserts row accounting, cohort invariance, and 3-layer PII absence before swapping `output/clean.duckdb`.
- **Read-Only Query API** — FastAPI over `read_only=True` DuckDB (`enable_external_access=false`), strict Pydantic schemas (`extra="forbid"`), and identical withheld responses for `0–9` patient matches.

---

## Architecture

![Arca Architecture](assets/dumroo_SVG.svg)

---

## Setup

### 1. Prerequisites

- **Python** `>= 3.11`
- **[uv](https://docs.astral.sh/uv/)**

Install `uv` if needed:

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

### 2. Clone & Install

```bash
git clone https://github.com/Karthik-Valmiki/Arca.git
cd Arca
uv sync --frozen
```

### 3. Prepare a Dataset

Download the sample/test dataset from [Google Drive](https://drive.google.com/drive/folders/1RcuBN6vdCvqpzSTFDEoKEdfSU7zuRAmZ?usp=sharing) (or use your own directory) containing `patients.csv`, `conditions.csv`, `medications.csv`, and `observations.csv`, then point `clinical run` at it:

<img width="1677" height="916" alt="Screenshot 2026-12-28 122046" src="https://github.com/user-attachments/assets/39bd98ff-d352-42d0-a82e-02d8c99aecf9" />


```bash
uv run clinical run --data test_data
```

<img width="1537" height="1080" alt="Screenshot 2026-12-28 122608" src="https://github.com/user-attachments/assets/f3698bde-3e80-4776-9725-4645819c8c25" />

Generated artifacts:
- `output/clean.duckdb` — De-identified, read-only-ready DuckDB database
- `output/run_report.md` — Verification & audit summary (`1–9` counts masked)
- `./.arca_secret` — Auto-generated HMAC secret (used unless `--secret-file` or `CLINICAL_HMAC_SECRET` is set)

### 4. Start the Query Server

> **Windows:** Stop the running server before re-running `clinical run` so `clean.duckdb` is not file-locked.

```bash
uv run clinical serve --db output/clean.duckdb
```

Verify the server is live:

```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/query/research-question
```

Open `http://127.0.0.1:8000/` for the Researcher UI or `http://127.0.0.1:8000/docs` for OpenAPI docs.
<img width="1620" height="954" alt="image" src="https://github.com/user-attachments/assets/46e674a5-7aac-4cef-b537-de4553974533" />


---

## CLI

| Command | Flag | Default | Description |
|---|---|---|---|
| `clinical run` | `--data` | Required | Directory containing the four input CSV files |
| `clinical run` | `--out` | `./output` | Output directory for `clean.duckdb` and `run_report.md` |
| `clinical run` | `--as-of` | Today | Reference date (`YYYY-MM-DD`) for future-date checks and `age_at_as_of` |
| `clinical run` | `--secret-file` | `./.arca_secret` | HMAC secret path (`CLINICAL_HMAC_SECRET` env var overrides) |
| `clinical run` | `--shift-dates` / `--no-shift-dates` | `--shift-dates` | Toggle deterministic non-zero per-patient date shifting |
| `clinical serve` | `--db` | `./output/clean.duckdb` | Path to the prepared DuckDB database |
| `clinical serve` | `--host` | `127.0.0.1` | Bind host |
| `clinical serve` | `--port` | `8000` | Bind port |

---

## API

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Researcher web UI |
| `GET` | `/health` | Readiness status, `dates_shifted`, and dataset `as_of` date |
| `POST` | `/query/count` | Aggregate patient count for `CohortQueryRequest` (`0–9` withheld) |
| `GET` | `/query/research-question` | Diabetes (`44054006`) + `metformin` at age `>= 18` + `HbA1c (4548-4) > 5.7%` strictly after first metformin `start_date` |
| `GET` | `/catalog` | Distinct diagnoses, generic drug ingredients, and numeric labs |
| `GET` | `/audit/summary` | Grouped validation/normalization audit counts (`1–9` masked as `<10`) |
| `GET` | `/docs` | OpenAPI documentation |

Example `POST /query/count`:

```bash
curl -X POST http://127.0.0.1:8000/query/count \
  -H "Content-Type: application/json" \
  -d '{
    "diagnosis_code": "44054006",
    "drug_ingredient": "metformin",
    "min_age": 18,
    "lab": {
      "code": "4548-4",
      "operator": ">",
      "value": 5.7,
      "after_first_drug": true
    }
  }'
```

---

## Input Schema

All four CSVs must be UTF-8 encoded with consistent line endings (`LF` or `CRLF`):

| File | Required Columns |
|---|---|
| `patients.csv` | `Id`, `BIRTHDATE`, `DEATHDATE`, `SSN`, `DRIVERS`, `PASSPORT`, `PREFIX`, `FIRST`, `LAST`, `SUFFIX`, `MAIDEN`, `MARITAL`, `RACE`, `ETHNICITY`, `GENDER`, `BIRTHPLACE`, `ADDRESS`, `CITY`, `STATE`, `COUNTY`, `ZIP`, `LAT`, `LON`, `HEALTHCARE_EXPENSES`, `HEALTHCARE_COVERAGE` |
| `conditions.csv` | `START`, `STOP`, `PATIENT`, `ENCOUNTER`, `CODE`, `DESCRIPTION` |
| `medications.csv` | `START`, `STOP`, `PATIENT`, `PAYER`, `ENCOUNTER`, `CODE`, `DESCRIPTION`, `BASE_COST`, `PAYER_COVERAGE`, `DISPENSES`, `TOTALCOST`, `REASONCODE`, `REASONDESCRIPTION` |
| `observations.csv` | `DATE`, `PATIENT`, `ENCOUNTER`, `CODE`, `DESCRIPTION`, `VALUE`, `UNITS`, `TYPE` |

---

## Testing

```bash
# Full test suite (40 tests)
uv run pytest -v

# T1–T5 bad-input and suppression checks
uv run pytest tests/test_phase4.py -k "bad_input" -v
```

---

## Docs

- [`docs/rules.md`](docs/rules.md) — Pipeline stages (`S1`–`S5`), validation (`V1`–`V10`), normalization (`N1`–`N5`, drugs, `U1`–`U5`), and test coverage
- [`docs/DESIGN_AND_AI_LOG.md`](docs/DESIGN_AND_AI_LOG.md) — Architecture rationale, differencing defenses, and known limitations
- [`docs/DEMO.md`](docs/DEMO.md) — End-to-end demo script and API validation checks
