"""CLI entry point for Arca."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Optional

import typer
import uvicorn

from clinical.api import create_app
from clinical.config import CLEAN_DB_FILENAME, DEFAULT_OUT_DIR, SUPPRESSION_THRESHOLD
from clinical.ingest import IngestValidationError
from clinical.pipeline import run_pipeline
from clinical.privacy import PrivacyError
from clinical.verify import VerificationError

app = typer.Typer(
    no_args_is_help=True,
    help="Arca clinical cohort platform CLI.",
)


@app.callback()
def main() -> None:
    """Arca command group."""


def _parse_as_of(as_of: Optional[str]) -> date:
    if as_of is None:
        return date.today()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
        raise typer.BadParameter(
            f"Invalid --as-of date '{as_of}'; expected YYYY-MM-DD."
        )
    try:
        return date.fromisoformat(as_of)
    except ValueError as exc:
        raise typer.BadParameter(
            f"Impossible calendar date for --as-of: '{as_of}'."
        ) from exc


def _mask_funnel_for_output(payload: dict[str, object]) -> dict[str, object]:
    """Mask cohort counts < SUPPRESSION_THRESHOLD and 1-9 V7 diffs in CLI JSON output."""
    masked_label = f"<{SUPPRESSION_THRESHOLD}"
    cf_raw = payload.get("cohort_funnel")
    for key in ("cohort_funnel", "clean_cohort_funnel", "v7_sensitivity"):
        section = payload.get(key)
        if not isinstance(section, dict):
            continue
        for step_key, val in list(section.items()):
            if (
                key == "v7_sensitivity"
                and isinstance(cf_raw, dict)
                and isinstance(cf_raw.get(step_key), int)
                and isinstance(val, int)
                and 0 < abs(int(cf_raw[step_key]) - val) < SUPPRESSION_THRESHOLD
            ):
                section[step_key] = "Withheld"
            elif isinstance(val, int) and val < SUPPRESSION_THRESHOLD:
                section[step_key] = masked_label
    return payload


@app.command()
def run(
    data: Path = typer.Option(
        ...,
        "--data",
        help="Folder containing patients.csv, conditions.csv, medications.csv, observations.csv.",
    ),
    out: Path = typer.Option(
        DEFAULT_OUT_DIR,
        "--out",
        help="Output directory for the prepared database and run report (defaults to ./output).",
    ),
    as_of: Optional[str] = typer.Option(
        None,
        "--as-of",
        help="As-of date in YYYY-MM-DD format (defaults to today's local date).",
    ),
    secret_file: Optional[Path] = typer.Option(
        None,
        "--secret-file",
        help="Optional path to a file containing the de-identification secret.",
    ),
    shift_dates: bool = typer.Option(
        True,
        "--shift-dates/--no-shift-dates",
        help="Apply deterministic non-zero per-patient date shifting (default: enabled).",
    ),
) -> None:
    """Run the clinical data preparation, de-identification, and verification pipeline."""
    as_of_date = _parse_as_of(as_of)
    try:
        summary = run_pipeline(
            data_dir=data,
            out_dir=out,
            as_of_date=as_of_date,
            secret_file=secret_file,
            shift_dates=shift_dates,
        )
    except (IngestValidationError, PrivacyError, VerificationError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(json.dumps(_mask_funnel_for_output(asdict(summary)), indent=2))
    if not (summary.all_accounting_ok and summary.cohort_invariance_ok):
        raise typer.Exit(code=1)


def _mask_funnel_for_output(payload: dict[str, object]) -> dict[str, object]:
    """Mask cohort counts < SUPPRESSION_THRESHOLD and 1-9 V7 diffs in CLI JSON output."""
    masked_label = f"<{SUPPRESSION_THRESHOLD}"
    cf_raw = payload.get("cohort_funnel")
    for key in ("cohort_funnel", "clean_cohort_funnel", "v7_sensitivity"):
        section = payload.get(key)
        if not isinstance(section, dict):
            continue
        for step_key, val in list(section.items()):
            if (
                key == "v7_sensitivity"
                and isinstance(cf_raw, dict)
                and isinstance(cf_raw.get(step_key), int)
                and isinstance(val, int)
                and 0 < abs(int(cf_raw[step_key]) - val) < SUPPRESSION_THRESHOLD
            ):
                section[step_key] = "Withheld"
            elif isinstance(val, int) and val < SUPPRESSION_THRESHOLD:
                section[step_key] = masked_label
    return payload


@app.command()
def serve(
    db: Path = typer.Option(
        DEFAULT_OUT_DIR / CLEAN_DB_FILENAME,
        "--db",
        help="Path to the prepared clinical database (defaults to ./output/clean.duckdb).",
    ),
    host: str = typer.Option(
        "127.0.0.1",
        "--host",
        help="Bind host for the API server.",
    ),
    port: int = typer.Option(
        8000,
        "--port",
        help="Bind port for the API server.",
    ),
) -> None:
    """Serve the Arca researcher search page and query API."""
    if not db.is_file():
        typer.echo(f"Error: Database file not found: {db}", err=True)
        raise typer.Exit(code=1)
    uvicorn.run(create_app(db), host=host, port=port)
