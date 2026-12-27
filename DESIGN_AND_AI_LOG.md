# Arca: Design, Limits, and AI Log

## Design

Arca uses a two-plane staged ELT architecture: **DuckDB** (vectorized C++ data plane) executes ingestion, validation, deduplication, unit normalization, joins, and aggregation, while **Python / Pydantic / FastAPI** handles CLI orchestration, HMAC secret management, regex drug fallback, verification, and API serving.

- **S1–S3 (`staging.duckdb`)**: `read_csv` ingests all columns as `VARCHAR` with `store_rejects=true` (`S1_CSV_STRUCTURAL`) and 1-based `source_row_num` tracking. Pure SQL `S2` applies first-match-wins quarantine rules (`V1–V5, V8`) and non-quarantining flags (`V6, V7a, V7b`) on literal 10-character dates. `S3` removes exact duplicates (`N2`) before semantic flagging (`N3`) and modal-unit inference (`U5`), normalizes medications via a 161-code RxNorm JSON lookup + regex fallback, and standardizes lab units (`U1–U5`).
- **S4–S5 (`clean.duckdb`)**: `S4` attaches a fresh `clean.duckdb.tmp`, computes `age_at_event` pre-shift, applies domain-separated HMAC-SHA256 tokens (`NULL` preserved for blanks), shifts non-null dates by a deterministic per-patient offset in `[-180, +180]` excluding `0`, and materializes clean tables. `S5` verifies row accounting, cohort invariance, schema allowlists, and SQL/report/4 MB binary spot checks, then atomically swaps `clean.duckdb.tmp` via `os.replace` and deletes staging files.
- **Serving**: FastAPI opens `clean.duckdb` read-only with `enable_external_access=false`, enforces `< 10` small-cell suppression (identical output for `0–9`), and strips user inputs from `422`/`500` errors.

## Own Feature

Added a zero-build static researcher search page at `/` backed by `/catalog` (alongside `/docs`). The idea came from needing researchers to build cohort queries interactively without reading OpenAPI JSON or hardcoding clinical codes.

## Limits & What Was Left Out

- **Binary scan scope**: The 4 MB binary byte scan is a sample (`50` distinct values per category across `Id`, `SSN`, `DRIVERS`, `PASSPORT`, `ADDRESS`); `FIRST` and `LAST` names are not in it.
- **Input & text constraints**: UTF-8 encoding and consistent line endings are required. Free-text drug names are stored as given. Per RFC 4180, an unclosed `"` at EOF swallows trailing lines into one rejected record.
- **Unit anomalies**: Globulin `10834-0` canonicalizes to `g/dL` (`g/L < 10` relabeled 1:1; `>= 10` divided by `10`); eGFR `33914-3` `mL/min` is relabeled 1:1 to `mL/min/{1.73_m2}`.
- **What was left out & why**: Multi-query differencing defense (`STRICT_VALUE_ALLOWLIST`, per-user audit logs, set-difference checks, privacy budgets), auth, timing padding, and differential privacy noise were left out as out of scope for the prototype. DuckDB is single-writer (swap to PostgreSQL/ClickHouse for >50–100 GB or streaming). Demographics/geo columns are dropped by default (1-line toggle in `config.py`).

## AI Usage Log

- **Used for**: Architecture review, DuckDB `read_csv` and SQL boilerplate, unit conversion drafts, Pydantic v2 strict schemas, FastAPI lifecycle/exception handlers, and pytest cases.
- **What AI got wrong**: Passed `preserve_insertion_order` to `read_csv` (Binder Error in DuckDB 2.0.1); enabled `auto_detect` (crashed on tiny high-error CSVs); omitted `CAST(error_type AS VARCHAR)` on DuckDB's `ENUM`; suggested dropping raw tables inside `staging.duckdb` (unallocated pages can retain PII); shifted dates before `age_at_event` (breaks leap years); assumed DuckDB has `hmac()`; exposed internal details in error responses.
- **What I changed or rejected**: Moved `preserve_insertion_order` to connection `SET`; disabled `auto_detect` with explicit `VARCHAR` schemas; materialized into a fresh `clean.duckdb.tmp` with a 4 MB binary scan; computed `age_at_event` pre-shift; moved HMAC to Python's `hmac.digest`; stripped internal details from API errors; and canonicalized Globulin `10834-0` to `g/dL` (`U3_GLOBULIN_RELABELED` / `U3_GLOBULIN_CONVERTED`).
