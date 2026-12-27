# AI Usage Log

## 2026-12-27 - Phase 1

Generated initial DuckDB `read_csv` ingestion boilerplate using AI. Code review caught `preserve_insertion_order = true` passed as a function argument, which raises a Binder Error in DuckDB 2.0.1. Moved it to a connection-level `SET preserve_insertion_order = true;` statement prior to ingestion.

Used AI to scaffold `store_rejects = true` with default `auto_detect` enabled. Unit tests with small, high-error-ratio CSVs triggered sniffer crashes. Disabled `auto_detect` and enforced an explicit `VARCHAR` schema map derived from the validated header row.

Drafted the reject-logging `INSERT` statement for the `audit` table with AI. Adjusted `error_type` handling with an explicit `CAST(error_type AS VARCHAR)` since DuckDB stores it as an `ENUM`. Edge-case testing also confirmed that unclosed EOF quotes swallow trailing lines, so I verified mid-line quote failures and documented the EOF limitation in the design doc.

## 2026-12-28 - Phase 2

Used AI to draft the U3 Globulin `g/dL` to `g/L` unit conversion. Post-run validation flagged `after_max` jumping from `4.0` to `40.0`. Querying the underlying rows showed 12,773 records labeled `g/L` contained values in the `2.0` to `3.5` range (matching `g/dL` clinical scale). Preserved strict dimensional conversion to avoid corrupting valid `g/L` records and added a `U3_GLOBULIN_SCALE_SUSPECT` flag for downstream review.

## 2026-12-28 - Phase 3

Used AI to explore options for S4/S5 de-identification and the atomic swap. Rejected the initial pattern of dropping raw tables inside `staging.duckdb` and renaming the file, as unallocated database pages can retain raw PII bytes on disk. Also caught two logic issues in the generated SQL: shifting dates before computing `age_at_event` breaks leap-year boundaries, and DuckDB lacks a built-in `hmac()` function. Instead, materialized clean tables into a fresh attached `clean.duckdb.tmp` file verified with a 4 MB chunked binary PII scan, computed `age_at_event` pre-shift, and moved HMAC hashing to Python's `hmac.digest` over distinct identifiers only.

## 2026-12-28 - Phase 4

Used AI to scaffold Pydantic v2 strict schemas (`extra="forbid"`), parameterized DuckDB cohort CTEs, and FastAPI lifecycle/exception handlers. Verified in DuckDB 2.0.1 that `config={"enable_external_access": "false"}` works cleanly on `read_only=True` connections and propagates to `.cursor()`. Added `httpx` to dev dependencies for Starlette/FastAPI `TestClient` and used plain `def` route handlers so synchronous DuckDB queries execute in FastAPI's worker threadpool without blocking the asyncio loop.

## 2026-12-28
AI Hallucinated and it came up with exposing lot of internal details to the user, so made a strict review to remove those unnecessary fields from the response and abstracted interanl details clearly

