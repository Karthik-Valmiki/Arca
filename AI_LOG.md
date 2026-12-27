# AI Usage Log

| Date | Phase | Used AI For | What AI Got Wrong / Risk | What I Changed or Rejected |
|---|---|---|---|---|
 | | | | |
| 2026-12-27 | Phase 1 | Generated Phase 1 ingest prompt with DuckDB `read_csv` flags | Passed `preserve_insertion_order = true` inside `read_csv(...)`, which raised `Binder Error` in DuckDB 2.0.1 | Moved to connection-level `SET preserve_insertion_order = true;` before `read_csv(...)` |
| 2026-12-27 | Phase 1 | Configured `store_rejects = true` with default `auto_detect` | Sniffer crashed (`Error when sniffing file`) on tiny unit-test CSVs with a high ratio of malformed rows | Switched to `auto_detect = false` with explicit `columns = {'col': 'VARCHAR', ...}` derived from the validated header row |
| 2026-12-27 | Phase 1 | Wrote reject metadata insert into `audit` table | `error_type` in DuckDB's rejects table is an `ENUM`, not `VARCHAR`; also confirmed RFC 4180 unclosed quote at EOF swallows trailing lines | Added explicit `CAST(error_type AS VARCHAR)`; tested mid-line malformed quote (`UNQUOTED VALUE`) and documented EOF-quote limit for the design doc |