# Arca: Architecture, Privacy Defense, Limitations & AI Log

## 1. Architecture & Pipeline Design

Arca uses a two-plane staged ELT design: **DuckDB** (C++ vectorized data plane) executes ingestion, validation, deduplication, unit normalization, joins, and aggregation over ~1.89M rows without row-by-row Python loops, while **Python / Pydantic / FastAPI** handles CLI orchestration, HMAC secret management, regex drug fallback, verification, and API serving.

- **S1-S3 (`staging.duckdb`)**: `read_csv` ingests all columns as `VARCHAR` with `store_rejects=true` (`S1_CSV_STRUCTURAL`) and exact 1-based `source_row_num` tracking. Pure SQL `S2` applies first-match-wins quarantine rules (`V1-V5, V8`) and non-quarantining flags (`V6, V7a, V7b`) using literal 10-character calendar dates. `S3` removes exact duplicates (`N2`) before semantic flagging (`N3`) and modal-unit inference (`U5`), normalizes medications via a committed 161-code RxNorm JSON lookup + regex fallback, and standardizes lab units (`U1-U5`).
- **S4-S5 (`clean.duckdb`)**: Rather than dropping raw columns in `staging.duckdb` (where unallocated pages can retain PII bytes), `S4` attaches a fresh `clean.duckdb.tmp`, computes exact calendar `age_at_event` pre-shift, applies domain-separated HMAC-SHA256 tokens (`NULL` preserved for blanks), shifts non-null dates by a deterministic per-patient offset in `[-180, +180]` excluding `0`, and materializes deterministically ordered clean tables. `S5` verifies exact row accounting, cohort invariance, schema allowlists, SQL/report/4 MB sampled binary spot checks (`0` hits), and atomically swaps `clean.duckdb.tmp` via `os.replace` before deleting staging files.
- **Serving**: FastAPI opens `clean.duckdb` read-only with `enable_external_access=false`, uses plain `def` routes with per-request cursors, enforces `< 10` small-cell suppression (identical output for `0-9`), strips user inputs from `422`/`500` errors, and serves a static researcher search page at `/` alongside Swagger UI at `/docs`.

## 2. Multi-Query Differencing Defense

A single `< 10` suppression threshold cannot stop an attacker from running `count(A)` and `count(A AND NOT B)` when both exceed `10` and subtracting the counts to isolate a single patient. Production defense requires four layers:
1. **Filter & bucket allowlists**: Restrict query predicates, age cutoffs, and lab thresholds to pre-approved discrete buckets (ready to toggle via `STRICT_VALUE_ALLOWLIST` in `config.py`).
2. **Per-user query audit logging**: Record authenticated caller identity, timestamp, normalized filter AST, and matched patient set digest.
3. **Set-difference / overlap checks**: Refuse queries whose matching `patient_token` set differs from any recent query by `1-9` individuals (`0 < |S_new △ S_prev| < 10`).
4. **Per-user privacy / query budgets**: Rate-limit and cap cumulative queries per user window.

**Honest caveat**: Colluding accounts can still coordinate queries to bypass per-user budgets and per-user overlap checks unless cross-user set-difference tracking or calibrated differential privacy noise is enforced. In the current prototype (`STRICT_VALUE_ALLOWLIST = False`), differencing (`HbA1c > 5.69` minus `> 5.7`) remains possible and is intentionally uncoded as permitted by the specification.

## 3. Limits & What Was Left Out

- **CSV EOF unclosed quotes**: Per RFC 4180, an unclosed `"` at EOF swallows trailing lines into one rejected record; mid-line quote errors reject only the affected line.
- **Unit anomalies**: Globulin `10834-0` canonical unit is `g/dL`: source `g/L` rows `< 10` are relabeled 1:1 to `g/dL` (`U3_GLOBULIN_RELABELED`), and `g/L` rows `>= 10` are divided by `10` (`U3_GLOBULIN_CONVERTED`). For eGFR `33914-3`, `mL/min` is relabeled 1:1 to `mL/min/{1.73_m2}` (`U4_EGFR_RELABELED`) assuming BSA-indexed values.
- **Scaling & omissions**: DuckDB is single-writer (swap to PostgreSQL/ClickHouse for live streaming or >50-100 GB). Demographics/geo columns are dropped by default (1-line toggle in `config.py`). A static HTML search page and Swagger UI replace a full SPA; auth, timing-side-channel padding, and differential privacy noise are out of scope.

## 4. AI Usage Log (Summary)

AI assisted with architecture review, DuckDB SQL/Python scaffolding, and pytest case design. Key defects caught and resolved via testing and inspection:
- **DuckDB 2.0.1 quirks (Phase 1)**: `preserve_insertion_order` fails as a `read_csv` argument (`Binder Error`), requiring connection `SET`; `auto_detect` crashes on tiny high-error CSVs, requiring explicit `VARCHAR` schema maps; `error_type` is an `ENUM` requiring `CAST(... AS VARCHAR)`.
- **Clinical & privacy logic (Phases 2-3)**: Caught that dropping raw tables in `staging.duckdb` can leave PII bytes on disk (`clean.duckdb.tmp` + 4 MB binary scan replaced it), `age_at_event` must be computed before date shifting on leap-year birthdays, DuckDB lacks built-in `hmac()`, and Globulin `10834-0` needed `g/dL` canonicalization (`U3_GLOBULIN_RELABELED` for `g/L < 10`, `U3_GLOBULIN_CONVERTED` for `g/L >= 10`).
- **Audit fixes (F1-F5)**: Gated rare `(code, description)` pairs and `/catalog` at `>= 10` patients, scoped name report scans to data-derived strings, masked `< 10` funnel outputs (and `1-9` V7 diffs), balanced binary spot-checks (`50` per category across `Id`, `SSN`, `DRIVERS`, `PASSPORT`, `ADDRESS`, `FIRST`, `LAST`), and canonicalized Globulin `10834-0` to `g/dL`.
- **Researcher UI & `/catalog`**: Added a zero-build search page (`/`) backed by `/catalog` so researchers can build cohort queries without reading OpenAPI JSON or hardcoding codes.