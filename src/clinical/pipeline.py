"""Pipeline orchestrator (S1 Ingest -> S2 Validate -> S3 Normalize -> Report)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb

from clinical.config import DATASET_SPECS, STAGING_DB_FILENAME
from clinical.ingest import (
    IngestStats,
    ingest_dataset,
    init_audit_table,
    validate_all_inputs,
)
from clinical.normalize import (
    BlankSummary,
    CohortFunnel,
    DrugSummary,
    GlobulinStats,
    normalize_all,
)
from clinical.report import write_run_report
from clinical.validate import ValidationStats, validate_all


@dataclass(frozen=True)
class FileSummary:
    """Combined S1 + S2 + S3 accounting summary for a single source file."""

    source_file: str
    raw_data_rows: int
    structural_rejects: int
    loaded_rows: int
    quarantined_s2: int
    valid_rows: int
    duplicates_removed_s3: int
    quarantined_s3: int
    norm_rows: int
    accounting_ok: bool

    @property
    def quarantined(self) -> int:
        """Backward-compatible alias for S2 quarantine count."""
        return self.quarantined_s2


@dataclass(frozen=True)
class AuditGroupCount:
    """Aggregated audit row count grouped by (source_file, rule_code, action)."""

    source_file: str
    rule_code: str
    action: str
    count: int


@dataclass(frozen=True)
class RunSummary:
    """Complete pipeline run summary (Phases 1-2)."""

    duckdb_version: str
    data_dir: str
    out_dir: str
    staging_db: str
    run_report: str
    as_of: str
    elapsed_seconds: float
    all_accounting_ok: bool
    files: list[FileSummary]
    audit_summary: list[AuditGroupCount]
    blanks: BlankSummary
    drug_summary: DrugSummary
    globulin_stats: GlobulinStats
    cohort_funnel: CohortFunnel
    v7_sensitivity: CohortFunnel

    @property
    def globulin(self) -> GlobulinStats:
        """Alias used by report renderer."""
        return self.globulin_stats


def run_phase1(
    data_dir: Path,
    out_dir: Path,
    as_of_date: date,
) -> RunSummary:
    """Execute S1 ingest -> S2 validate -> S3 normalize -> run_report.md."""
    started = time.perf_counter()

    # Fail fast before creating/touching staging.duckdb if inputs are invalid.
    headers = validate_all_inputs(data_dir)

    out_dir.mkdir(parents=True, exist_ok=True)
    staging_db = out_dir / STAGING_DB_FILENAME
    wal_path = out_dir / f"{STAGING_DB_FILENAME}.wal"
    for artifact in (staging_db, wal_path):
        if artifact.exists():
            artifact.unlink()

    con: duckdb.DuckDBPyConnection | None = None
    try:
        con = duckdb.connect(str(staging_db))
        init_audit_table(con)

        ingest_stats: dict[str, IngestStats] = {}
        for spec in DATASET_SPECS:
            ingest_stats[spec.filename] = ingest_dataset(
                con=con,
                data_dir=data_dir,
                spec=spec,
                header=headers[spec.name],
            )

        val_stats: dict[str, ValidationStats] = validate_all(con, as_of_date)
        p2 = normalize_all(con)

        files: list[FileSummary] = []
        for spec in DATASET_SPECS:
            ing = ingest_stats[spec.filename]
            val = val_stats[spec.filename]
            norm = p2.per_file[spec.filename]
            accounting_ok = (
                (ing.raw_data_rows == ing.structural_rejects + ing.loaded_rows)
                and (ing.loaded_rows == val.quarantined + val.valid_rows)
                and (
                    val.valid_rows
                    == norm.duplicates_removed_s3 + norm.quarantined_s3 + norm.norm_rows
                )
                and (
                    ing.raw_data_rows
                    == ing.structural_rejects
                    + val.quarantined
                    + norm.quarantined_s3
                    + norm.duplicates_removed_s3
                    + norm.norm_rows
                )
            )
            files.append(
                FileSummary(
                    source_file=spec.filename,
                    raw_data_rows=ing.raw_data_rows,
                    structural_rejects=ing.structural_rejects,
                    loaded_rows=ing.loaded_rows,
                    quarantined_s2=val.quarantined,
                    valid_rows=val.valid_rows,
                    duplicates_removed_s3=norm.duplicates_removed_s3,
                    quarantined_s3=norm.quarantined_s3,
                    norm_rows=norm.norm_rows,
                    accounting_ok=accounting_ok,
                )
            )

        audit_rows = con.execute(
            """
            SELECT source_file, rule_code, action, COUNT(*) AS cnt
            FROM audit
            GROUP BY source_file, rule_code, action
            ORDER BY source_file, rule_code, action
            """
        ).fetchall()
        audit_summary = [
            AuditGroupCount(
                source_file=row[0],
                rule_code=row[1],
                action=row[2],
                count=int(row[3]),
            )
            for row in audit_rows
        ]
    finally:
        if con is not None:
            con.close()

    elapsed = round(time.perf_counter() - started, 3)
    all_ok = all(item.accounting_ok for item in files)

    report_path = out_dir / "run_report.md"
    summary = RunSummary(
        duckdb_version=duckdb.__version__,
        data_dir=str(data_dir),
        out_dir=str(out_dir),
        staging_db=str(staging_db),
        run_report=str(report_path),
        as_of=as_of_date.isoformat(),
        elapsed_seconds=elapsed,
        all_accounting_ok=all_ok,
        files=files,
        audit_summary=audit_summary,
        blanks=p2.blanks,
        drug_summary=p2.drugs,
        globulin_stats=p2.globulin,
        cohort_funnel=p2.cohort_funnel,
        v7_sensitivity=p2.v7_sensitivity,
    )
    write_run_report(summary, out_dir)
    return summary
