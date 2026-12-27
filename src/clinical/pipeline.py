"""Pipeline orchestrator (S1 Ingest -> S2 Validate -> S3 Normalize -> S4 Privacy -> S5 Verify & Swap)."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import duckdb

from clinical.config import (
    CLEAN_DB_FILENAME,
    CLEAN_DB_TMP_FILENAME,
    DATASET_SPECS,
    RUN_REPORT_FILENAME,
    STAGING_DB_FILENAME,
    SUPPRESSION_THRESHOLD,
)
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
from clinical.privacy import build_clean_staging_db
from clinical.report import write_run_report_tmp
from clinical.validate import ValidationStats, validate_all
from clinical.verify import (
    PiiScanSummary,
    VerificationError,
    atomic_swap_outputs,
    cleanup_temp_and_staging,
    collect_binary_scan_samples,
    compute_clean_cohort_funnel,
    run_binary_byte_scan,
    run_report_pii_scan,
    run_sql_pii_scan,
    verify_clean_accounting_and_integrity,
    verify_clean_schema,
    _populate_raw_pii_temp_table,
)


@dataclass(frozen=True)
class FileSummary:
    """Combined S1-S5 accounting summary for a single source file."""

    source_file: str
    raw_data_rows: int
    structural_rejects: int
    loaded_rows: int
    quarantined_s2: int
    valid_rows: int
    duplicates_removed_s3: int
    quarantined_s3: int
    norm_rows: int
    clean_rows: int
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
    """Complete pipeline run summary (Phases 1-3)."""

    duckdb_version: str
    data_dir: str
    out_dir: str
    clean_db: str
    run_report: str
    as_of: str
    dates_shifted: bool
    secret_source: str
    elapsed_seconds: float
    all_accounting_ok: bool
    cohort_invariance_ok: bool
    pii_scan: PiiScanSummary
    files: list[FileSummary]
    audit_summary: list[AuditGroupCount]
    blanks: BlankSummary
    drug_summary: DrugSummary
    globulin_stats: GlobulinStats
    cohort_funnel: CohortFunnel
    clean_cohort_funnel: CohortFunnel
    v7_sensitivity: CohortFunnel

    @property
    def globulin(self) -> GlobulinStats:
        """Alias used by report renderer."""
        return self.globulin_stats


def _build_file_summaries(
    ingest_stats: dict[str, IngestStats],
    val_stats: dict[str, ValidationStats],
    norm_stats: dict[str, object],
    clean_counts: dict[str, int],
) -> list[FileSummary]:
    files: list[FileSummary] = []
    for spec in DATASET_SPECS:
        ing = ingest_stats[spec.filename]
        val = val_stats[spec.filename]
        norm = norm_stats[spec.filename]
        clean_rows = clean_counts[spec.filename]
        accounting_ok = (
            (ing.raw_data_rows == ing.structural_rejects + ing.loaded_rows)
            and (ing.loaded_rows == val.quarantined + val.valid_rows)
            and (
                val.valid_rows
                == norm.duplicates_removed_s3 + norm.quarantined_s3 + norm.norm_rows
            )
            and (clean_rows == norm.norm_rows)
            and (
                ing.raw_data_rows
                == ing.structural_rejects
                + val.quarantined
                + norm.quarantined_s3
                + norm.duplicates_removed_s3
                + clean_rows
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
                clean_rows=clean_rows,
                accounting_ok=accounting_ok,
            )
        )
    return files


def run_staging_only(
    data_dir: Path,
    out_dir: Path,
    as_of_date: date,
) -> RunSummary:
    """Execute S1 -> S2 -> S3 leaving staging.duckdb on disk (for stage-level tests)."""
    started = time.perf_counter()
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
        ingest_stats = {
            spec.filename: ingest_dataset(con, data_dir, spec, headers[spec.name])
            for spec in DATASET_SPECS
        }
        val_stats = validate_all(con, as_of_date)
        p2 = normalize_all(con)
        norm_counts = {s.filename: p2.per_file[s.filename].norm_rows for s in DATASET_SPECS}
        files = _build_file_summaries(ingest_stats, val_stats, p2.per_file, norm_counts)
        audit_rows = con.execute(
            """
            SELECT source_file, rule_code, action, COUNT(*) AS cnt
            FROM audit
            GROUP BY source_file, rule_code, action
            ORDER BY source_file, rule_code, action
            """
        ).fetchall()
    finally:
        if con is not None:
            con.close()

    elapsed = round(time.perf_counter() - started, 3)
    return RunSummary(
        duckdb_version=duckdb.__version__,
        data_dir=str(data_dir),
        out_dir=str(out_dir),
        clean_db=str(out_dir / CLEAN_DB_FILENAME),
        run_report=str(out_dir / RUN_REPORT_FILENAME),
        as_of=as_of_date.isoformat(),
        dates_shifted=False,
        secret_source="none",
        elapsed_seconds=elapsed,
        all_accounting_ok=all(f.accounting_ok for f in files),
        cohort_invariance_ok=True,
        pii_scan=PiiScanSummary(sql_hits=0, report_hits=0, binary_sample_hits=0, schema_ok=True),
        files=files,
        audit_summary=[
            AuditGroupCount(source_file=r[0], rule_code=r[1], action=r[2], count=int(r[3]))
            for r in audit_rows
        ],
        blanks=p2.blanks,
        drug_summary=p2.drugs,
        globulin_stats=p2.globulin,
        cohort_funnel=p2.cohort_funnel,
        clean_cohort_funnel=p2.cohort_funnel,
        v7_sensitivity=p2.v7_sensitivity,
    )


def run_pipeline(
    data_dir: Path,
    out_dir: Path,
    as_of_date: date,
    secret_file: Path | None = None,
    shift_dates: bool = True,
) -> RunSummary:
    """Execute full S1 -> S2 -> S3 -> S4 -> S5 pipeline with atomic swap."""
    started = time.perf_counter()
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

        ingest_stats = {
            spec.filename: ingest_dataset(con, data_dir, spec, headers[spec.name])
            for spec in DATASET_SPECS
        }
        val_stats = validate_all(con, as_of_date)
        p2 = normalize_all(con)

        # S4: Privacy Transform & fresh clean.duckdb.tmp
        priv = build_clean_staging_db(
            con=con,
            out_dir=out_dir,
            as_of_date=as_of_date,
            duckdb_version=duckdb.__version__,
            secret_file=secret_file,
            shift_dates=shift_dates,
        )

        # S5: Pre-swap verification while clean_out is attached
        norm_counts = {s.filename: p2.per_file[s.filename].norm_rows for s in DATASET_SPECS}
        clean_counts = verify_clean_accounting_and_integrity(con, norm_counts)
        files = _build_file_summaries(ingest_stats, val_stats, p2.per_file, clean_counts)
        all_ok = all(f.accounting_ok for f in files)
        if not all_ok:
            raise VerificationError("Per-file row accounting assertion failed.")

        clean_funnel = compute_clean_cohort_funnel(con)
        cohort_invariance_ok = clean_funnel == p2.cohort_funnel
        if not cohort_invariance_ok:
            def _mask_funnel(f: CohortFunnel) -> dict[str, int | str]:
                return {
                    k: (f"<{SUPPRESSION_THRESHOLD}" if v < SUPPRESSION_THRESHOLD else v)
                    for k, v in asdict(f).items()
                }

            raise VerificationError(
                f"Cohort invariance failed: clean={_mask_funnel(clean_funnel)} != norm={_mask_funnel(p2.cohort_funnel)}"
            )

        _populate_raw_pii_temp_table(con)
        schema_ok = verify_clean_schema(con)
        sql_hits = run_sql_pii_scan(con)

        audit_rows = con.execute(
            """
            SELECT source_file, rule_code, action, COUNT(*) AS cnt
            FROM audit
            GROUP BY source_file, rule_code, action
            ORDER BY source_file, rule_code, action
            """
        ).fetchall()
        audit_summary = [
            AuditGroupCount(source_file=r[0], rule_code=r[1], action=r[2], count=int(r[3]))
            for r in audit_rows
        ]

        elapsed = round(time.perf_counter() - started, 3)
        prelim_pii = PiiScanSummary(
            sql_hits=sql_hits,
            report_hits=0,
            binary_sample_hits=0,
            schema_ok=schema_ok,
        )
        summary = RunSummary(
            duckdb_version=duckdb.__version__,
            data_dir=str(data_dir),
            out_dir=str(out_dir),
            clean_db=str(out_dir / CLEAN_DB_FILENAME),
            run_report=str(out_dir / RUN_REPORT_FILENAME),
            as_of=as_of_date.isoformat(),
            dates_shifted=priv.dates_shifted,
            secret_source=priv.secret_source,
            elapsed_seconds=elapsed,
            all_accounting_ok=all_ok,
            cohort_invariance_ok=cohort_invariance_ok,
            pii_scan=prelim_pii,
            files=files,
            audit_summary=audit_summary,
            blanks=p2.blanks,
            drug_summary=p2.drugs,
            globulin_stats=p2.globulin,
            cohort_funnel=p2.cohort_funnel,
            clean_cohort_funnel=clean_funnel,
            v7_sensitivity=p2.v7_sensitivity,
        )

        # Write run_report.md.tmp and run Check C (token-aware PII scan)
        report_tmp_path = write_run_report_tmp(summary, out_dir)
        report_hits = run_report_pii_scan(con, report_tmp_path)

        # Collect binary byte scan samples before detaching
        samples = collect_binary_scan_samples(con, limit=200)
        con.execute("DROP TABLE IF EXISTS _s5_raw_pii")

        # Flush, detach clean_out, and close staging connection before Check D
        con.execute("CHECKPOINT clean_out")
        con.execute("DETACH clean_out")
        con.close()
        con = None

        clean_tmp_wal = out_dir / f"{CLEAN_DB_TMP_FILENAME}.wal"
        if clean_tmp_wal.exists():
            raise VerificationError(
                f"Unexpected WAL file remained after CHECKPOINT/DETACH: {clean_tmp_wal}"
            )

        binary_hits = run_binary_byte_scan(priv.clean_tmp_path, samples)
        final_pii = PiiScanSummary(
            sql_hits=sql_hits,
            report_hits=report_hits,
            binary_sample_hits=binary_hits,
            schema_ok=schema_ok,
        )
        summary = replace(
            summary,
            pii_scan=final_pii,
            elapsed_seconds=round(time.perf_counter() - started, 3),
        )
        # Re-write report_tmp with final elapsed_seconds & verify once more? Values identical except elapsed_seconds.
        write_run_report_tmp(summary, out_dir)

        atomic_swap_outputs(out_dir)
        return summary
    except Exception:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
            con = None
        cleanup_temp_and_staging(out_dir)
        raise


# Backward-compatible alias for existing tests
run_phase1 = run_pipeline
