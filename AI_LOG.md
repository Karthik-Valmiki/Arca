markdown
# AI Usage Log

## 2026-12-27 - Phase 1

I asked AI to put together the initial DuckDB `read_csv` query for data ingestion. It put `preserve_insertion_order = true` directly inside the `read_csv()` function, which threw a Binder Error in DuckDB 2.0.1. I pulled that flag out and ran `SET preserve_insertion_order = true;` at the connection level before calling `read_csv`.

Used AI to configure `store_rejects = true` with the default `auto_detect` behavior. When I ran it against tiny unit-test CSVs with lots of broken rows, the CSV sniffer crashed with an error. I ended up turning off `auto_detect` completely and passing explicit `VARCHAR` column mappings pulled from the validated header row instead.

Had AI draft the `INSERT` query to log reject metadata into the audit table. It treated `error_type` like a normal `VARCHAR`, even though DuckDB stores it as an `ENUM`. While testing edge cases, I also noticed that an unclosed quote at the very end of a file swallows trailing lines. I added an explicit `CAST(error_type AS VARCHAR)`, verified how mid-line quote errors behave, and just documented the EOF quote quirk in the design doc.

## 2026-12-28 - Phase 2

Used AI to run the U3 Globulin conversion from g/dL to g/L. The summary showed `after_max` jumping from 4.0 to 40.0, which looked off. Checking the SQL showed that 12,773 rows labeled as g/L actually had numbers in the 2.0 to 3.5 range (which is the g/dL scale). Rather than guessing and risking corrupting legitimate g/L values, I kept the strict conversion math and added a `U3_GLOBULIN_SCALE_SUSPECT` flag to catch those rows.

## 2026-12-28 - Phase 3

Used AI to help map out the S4 and S5 de-identification logic and the database swap. The initial approach just dropped the raw tables inside `staging.duckdb` and renamed the file, which is risky because deleted database pages can still hold leftover PII bytes on disk. It also shifted dates before calculating `age_at_event` (which messes up leap-year age boundaries) and tried to use an `hmac()` function that DuckDB doesn't actually have. Instead, I wrote the clean tables into a brand-new `clean.duckdb.tmp` file and ran a 4 MB chunked binary scan on the file to be sure no raw PII leaked. I also moved the `age_at_event` calculation before the date shift, and handled the HMAC hashing in Python using `hmac.digest` only on the distinct IDs.