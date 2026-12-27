# Arca

Privacy-preserving clinical cohort platform (`DuckDB` + `Python`) with strict CSV validation, unit/drug normalization, HMAC-SHA256 de-identification, deterministic date shifting, multi-layer PII verification, a minimalist researcher search page, and a read-only `FastAPI` aggregate query service.

## Architecture

![Arca Architecture](assets/dumroo_SVG.svg)

## Prerequisites

- `Python >= 3.11`
- [`uv`](https://docs.astral.sh/uv/)

Install dependencies:

```bash
uv sync
```

## Run the Pipeline (`S1 -> S5`)

Single-command end-to-end execution (writes `clean.duckdb` and `run_report.md` into `./output` and removes `staging.duckdb` / `*.tmp` after verification):

```bash
uv run clinical run --data .
```

Optional flags:

- `--out <dir>`: output directory (default: `./output`)
- `--as-of YYYY-MM-DD`: reference date for future-date validation (default: today's local date)
- `--secret-file <path>`: path to HMAC secret file (overrides auto-generated `<out>/.hmac_secret`; `CLINICAL_HMAC_SECRET` env var takes top precedence)
- `--shift-dates / --no-shift-dates`: deterministic per-patient date shifting (`-180..+180`, never `0`; default: `--shift-dates`)

## Launch the Read-Only Query API

Start the FastAPI server against `output/clean.duckdb` (stop the server before re-running `clinical run` on Windows due to DuckDB file locking):

```bash
uv run clinical serve --db output/clean.duckdb
```

- **Researcher Search Interface**: `http://127.0.0.1:8000/`
- **Swagger UI**: `http://127.0.0.1:8000/docs`
- **Endpoints**:
  - `GET /`
  - `GET /health`
  - `GET /audit/summary`
  - `POST /query/count`
  - `GET /query/research-question`

## Run Tests

Run the full test suite:

```bash
uv run pytest -v
```

Run the `T1-T5` bad-input & suppression suite specifically:

```bash
uv run pytest tests/test_phase4.py -k "bad_input" -v
```