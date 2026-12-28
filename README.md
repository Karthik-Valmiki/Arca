<div align="center">

# Arca

**Privacy-preserving clinical cohort preparation and aggregate query engine.**

[Quick Start](#quick-start) · [Architecture](#architecture) · [CLI](#cli-reference) · [Rules](docs/rules.md) · [Design & AI Log](docs/DESIGN_AND_AI_LOG.md)

</div>

---

Arca validates, normalizes, and de-identifies clinical CSV exports into a read-only DuckDB database, and serves aggregate patient cohort counts over HTTP. Individual records are never exposed, and cohorts smaller than `10` patients are suppressed.

## Prerequisites

- **Python** `>= 3.11`
- **[uv](https://docs.astral.sh/uv/)** (manages the virtual environment and locked dependencies in `uv.lock`)

Install `uv` if you do not have it:

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

## Quick Start

Clone the repository and install dependencies:

```bash
git clone https://github.com/Karthik-Valmiki/Arca.git
cd Arca
uv sync --frozen
```

Prepare a clinical dataset from any directory containing the four required CSV files:


<img width="1677" height="916" alt="Screenshot 2026-12-28 122046" src="https://github.com/user-attachments/assets/df0dc2ef-fca5-406c-9b50-b18dca1fe261" />


```bash
uv run clinical run --data <data-dir>
```
<img width="1537" height="1080" alt="Screenshot 2026-12-28 122608" src="https://github.com/user-attachments/assets/f3698bde-3e80-4776-9725-4645819c8c25" />


Start the read-only query server (on Windows, stop the server before re-running `clinical run`):

```bash
uv run clinical serve --db output/clean.duckdb
```

Endpoints:

- **Researcher UI**: `http://127.0.0.1:8000/`
- **Primary Research Question**: `GET http://127.0.0.1:8000/query/research-question`
- **API Docs**: `http://127.0.0.1:8000/docs`

```bash
curl http://127.0.0.1:8000/query/research-question
```

## Architecture

![Arca Architecture](assets/dumroo_SVG.svg)

Arca isolates offline data preparation from online querying:

- **Offline ELT (`S1`–`S5`)**: Trims patient IDs and ingests CSVs as `VARCHAR` (`S1`), applies fixed-precedence validation (`S2`), deduplicates and normalizes drugs/units (`S3`), de-identifies identifiers via domain-separated HMAC-SHA256 (secret at `./.arca_secret`) with deterministic per-patient date shifting and suppression of rare free text (`S4`), and verifies row accounting, cohort invariance, and 3-layer PII absence before masking `1–9` audit counts and atomically swapping `clean.duckdb` (`S5`).
- **Online Query Plane**: Opens `clean.duckdb` in `read_only` mode with `enable_external_access=false`, enforces strict Pydantic input schemas (`STRICT_VALUE_ALLOWLIST` is `False` by default in `config.py`), masks `1–9` audit counts, and returns identical withheld responses for `0–9` patient matches.

## Expected Input

Input directories must contain four UTF-8 CSV files with consistent line endings (`LF` or `CRLF`):

| File | Contents |
|---|---|
| `patients.csv` | Patient identifiers, demographics, and `BIRTHDATE` / `DEATHDATE` |
| `conditions.csv` | Diagnosis codes, descriptions, and `START` / `STOP` dates |
| `medications.csv` | Prescriptions, RxNorm codes, descriptions, and `START` / `STOP` dates |
| `observations.csv` | Lab results, vital signs, numeric values, and measurement units |

## CLI Reference

| Command | Flag | Default | Description |
|---|---|---|---|
| `clinical run` | `--data` | Required | Directory containing the four input CSV files |
| `clinical run` | `--out` | `./output` | Output directory for `clean.duckdb` and `run_report.md` |
| `clinical run` | `--as-of` | Today | Reference date (`YYYY-MM-DD`) for future-date checks |
| `clinical run` | `--secret-file` | `./.arca_secret` | HMAC secret path (`CLINICAL_HMAC_SECRET` overrides; outside `output/`) |
| `clinical run` | `--shift-dates` / `--no-shift-dates` | `--shift-dates` | Toggle deterministic non-zero per-patient date shifting |
| `clinical serve` | `--db` | `./output/clean.duckdb` | Path to the prepared read-only database |
| `clinical serve` | `--host` | `127.0.0.1` | Bind host |
| `clinical serve` | `--port` | `8000` | Bind port |

## Testing

```bash
# Full suite (40 tests)
uv run pytest -v

# T1-T5 bad-input and suppression suite
uv run pytest tests/test_phase4.py -k "bad_input" -v
```

## Documentation

- [`docs/rules.md`](docs/rules.md) — Pipeline stages (`S1`–`S5`), validation (`V1`–`V8`), normalization (`N1`–`N5`, drugs, `U1`–`U5`), unit tests, and bad-input checks
- [`docs/DESIGN_AND_AI_LOG.md`](docs/DESIGN_AND_AI_LOG.md) — Architecture rationale, differencing defense, known limitations, and AI usage log
- [`docs/DEMO.md`](docs/DEMO.md) — End-to-end demo script and API validation checks

## Data & Privacy

Arca is built for synthetic or authorized local clinical datasets, requires no external credentials, and keeps all generated secrets and databases local.
