"""S1: Strict CSV ingestion into DuckDB staging with zero silent drops."""

from __future__ import annotations

import csv
import tempfile
from dataclasses import dataclass
from pathlib import Path

import duckdb

from clinical.config import (
    ACTION_REJECT_STRUCTURAL,
    DATASET_SPECS,
    RULE_S1_CSV_STRUCTURAL,
    DatasetSpec,
    quote_literal,
)


class IngestValidationError(ValueError):
    """Raised when an input CSV file is missing or fails header validation."""


@dataclass(frozen=True)
class IngestStats:
    """Per-file S1 ingestion counts."""

    source_file: str
    raw_table: str
    loaded_rows: int
    structural_rejects: int
    raw_data_rows: int


def validate_csv_header(csv_path: Path, spec: DatasetSpec) -> list[str]:
    """Verify the CSV file exists and contains all required column names."""
    if not csv_path.is_file():
        raise IngestValidationError(
            f"Missing required input file: {csv_path}"
        )

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=",", quotechar='"')
        try:
            header = next(reader)
        except StopIteration as exc:
            raise IngestValidationError(
                f"Input file is empty (missing header row): {csv_path}"
            ) from exc

    if not header:
        raise IngestValidationError(
            f"Input file has an empty header row: {csv_path}"
        )

    seen: set[str] = set()
    duplicates: list[str] = []
    for col in header:
        if col in seen:
            duplicates.append(col)
        seen.add(col)
    if duplicates:
        raise IngestValidationError(
            f"Duplicate column names in {spec.filename}: {', '.join(duplicates)}"
        )

    missing = [col for col in spec.required_columns if col not in seen]
    if missing:
        raise IngestValidationError(
            f"Missing required columns in {spec.filename}: {', '.join(missing)}"
        )

    return header


def validate_all_inputs(data_dir: Path) -> dict[str, list[str]]:
    """Fail fast if any required CSV file or required column is missing."""
    if not data_dir.is_dir():
        raise IngestValidationError(f"Data directory does not exist: {data_dir}")

    headers: dict[str, list[str]] = {}
    for spec in DATASET_SPECS:
        csv_path = data_dir / spec.filename
        headers[spec.name] = validate_csv_header(csv_path, spec)
    return headers


def init_audit_table(con: duckdb.DuckDBPyConnection) -> None:
    """Create the persistent audit sequence and table in staging.duckdb."""
    con.execute("CREATE SEQUENCE IF NOT EXISTS audit_id_seq START 1")
    con.execute(
        """
        CREATE TABLE audit (
            audit_id BIGINT,
            source_file VARCHAR,
            source_row_num BIGINT,
            rule_code VARCHAR,
            action VARCHAR,
            column_name VARCHAR,
            reason VARCHAR
        )
        """
    )


def _normalize_crlf_to_temp_if_needed(csv_path: Path) -> tuple[Path, Path | None]:
    """Normalize CRLF line endings to LF in a temporary file when CR bytes are present."""
    chunk_size = 1024 * 1024
    has_cr = False
    with csv_path.open("rb") as src:
        while True:
            chunk = src.read(chunk_size)
            if not chunk:
                break
            if b"\r" in chunk:
                has_cr = True
                break
    if not has_cr:
        return csv_path, None

    tmp = tempfile.NamedTemporaryFile(mode="wb", suffix=".csv", delete=False)
    tmp_path = Path(tmp.name)
    try:
        with tmp, csv_path.open("rb") as src:
            carry_cr = False
            while True:
                chunk = src.read(chunk_size)
                if not chunk:
                    break
                if carry_cr:
                    chunk = b"\r" + chunk
                    carry_cr = False
                if chunk.endswith(b"\r"):
                    carry_cr = True
                    chunk = chunk[:-1]
                tmp.write(chunk.replace(b"\r\n", b"\n"))
            if carry_cr:
                tmp.write(b"\r")
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    return tmp_path, tmp_path


def ingest_dataset(
    con: duckdb.DuckDBPyConnection,
    data_dir: Path,
    spec: DatasetSpec,
    header: list[str],
) -> IngestStats:
    """Load a single CSV as all-text into raw_* and log structural rejects."""
    csv_path = data_dir / spec.filename
    stage_table = f"_s1_stage_{spec.name}"
    dedup_rej_table = f"_s1_rej_{spec.name}"

    columns_map = ", ".join(
        f"{quote_literal(col)}: 'VARCHAR'" for col in header
    )

    # Preserve file order during parallel CSV reading so row_number() aligns with line order.
    con.execute("SET preserve_insertion_order = true")

    read_path, temp_csv_path = _normalize_crlf_to_temp_if_needed(csv_path)
    try:
        con.execute(
            f"""
            CREATE TEMP TABLE {stage_table} AS
            SELECT
                row_number() OVER () AS _loaded_seq,
                *
            FROM read_csv(
                {quote_literal(read_path.resolve().as_posix())},
                header = true,
                auto_detect = false,
                columns = {{{columns_map}}},
                delim = ',',
                quote = '"',
                escape = '"',
                new_line = '\\n',
                comment = '',
                all_varchar = true,
                strict_mode = true,
                store_rejects = true,
                rejects_limit = 0,
                rejects_table = {quote_literal(spec.rejects_table)},
                rejects_scan = {quote_literal(spec.rejects_scan)}
            )
            """
        )
    finally:
        if temp_csv_path is not None and temp_csv_path.exists():
            temp_csv_path.unlink()

    loaded_rows = int(
        con.execute(f"SELECT COUNT(*) FROM {stage_table}").fetchone()[0]
    )

    # Deduplicate structural errors per distinct (scan_id, file_id, line).
    # NEVER persist csv_line, error_message, raw_value, or patient identifiers.
    con.execute(
        f"""
        CREATE TEMP TABLE {dedup_rej_table} AS
        SELECT
            scan_id,
            file_id,
            CAST(line AS BIGINT) AS line,
            FIRST(column_name ORDER BY column_idx NULLS LAST) AS column_name,
            CAST(FIRST(error_type ORDER BY column_idx NULLS LAST) AS VARCHAR) AS reason
        FROM {spec.rejects_table}
        GROUP BY scan_id, file_id, line
        """
    )

    structural_rejects = int(
        con.execute(f"SELECT COUNT(*) FROM {dedup_rej_table}").fetchone()[0]
    )

    key_col = "Id" if spec.name == "patients" else "PATIENT"
    q_key = f'"{key_col}"'

    if structural_rejects > 0:
        con.execute(
            f"""
            INSERT INTO audit
            SELECT
                nextval('audit_id_seq'),
                {quote_literal(spec.filename)},
                line,
                {quote_literal(RULE_S1_CSV_STRUCTURAL)},
                {quote_literal(ACTION_REJECT_STRUCTURAL)},
                column_name,
                reason
            FROM {dedup_rej_table}
            ORDER BY line
            """
        )

        # Map each accepted row's 1-based sequence index to its exact 1-based CSV line
        # by skipping all distinct rejected line numbers prior to it.
        con.execute(
            f"""
            CREATE TABLE {spec.raw_table} AS
            WITH distinct_rej AS (
                SELECT DISTINCT line
                FROM {dedup_rej_table}
            ),
            ranked_rej AS (
                SELECT
                    line,
                    row_number() OVER (ORDER BY line) AS rej_rank
                FROM distinct_rej
            ),
            thresholds AS (
                SELECT
                    (line - 1 - rej_rank) AS threshold,
                    MAX(rej_rank) AS cum_rejects
                FROM ranked_rej
                GROUP BY threshold
            )
            SELECT
                CAST(t._loaded_seq + 1 + COALESCE(th.cum_rejects, 0) AS BIGINT) AS source_row_num,
                t.* EXCLUDE (_loaded_seq) REPLACE (TRIM(t.{q_key}) AS {q_key})
            FROM {stage_table} t
            ASOF LEFT JOIN thresholds th
                ON (t._loaded_seq - 1) >= th.threshold
            """
        )
    else:
        con.execute(
            f"""
            CREATE TABLE {spec.raw_table} AS
            SELECT
                CAST(_loaded_seq + 1 AS BIGINT) AS source_row_num,
                * EXCLUDE (_loaded_seq) REPLACE (TRIM({q_key}) AS {q_key})
            FROM {stage_table}
            """
        )

    con.execute(f"DROP TABLE IF EXISTS {dedup_rej_table}")
    con.execute(f"DROP TABLE IF EXISTS {stage_table}")

    return IngestStats(
        source_file=spec.filename,
        raw_table=spec.raw_table,
        loaded_rows=loaded_rows,
        structural_rejects=structural_rejects,
        raw_data_rows=loaded_rows + structural_rejects,
    )
