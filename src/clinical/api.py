"""Read-only FastAPI Query API backed by de-identified clean.duckdb."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import duckdb
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from clinical.query import (
    count_cohort,
    fetch_audit_summary,
    fetch_health_status,
    run_research_question,
)
from clinical.schemas import (
    AuditSummaryResponse,
    CohortQueryRequest,
    CountResponse,
    HealthResponse,
    ResearchQuestionResponse,
)

_REQUIRED_TABLES: frozenset[str] = frozenset(
    {
        "patients",
        "conditions",
        "medications",
        "observations",
        "audit",
        "run_metadata",
    }
)


def get_cursor(request: Request) -> Iterator[duckdb.DuckDBPyConnection]:
    """Yield a per-request DuckDB cursor and close it deterministically."""
    cursor = request.app.state.db_conn.cursor()
    try:
        yield cursor
    finally:
        cursor.close()


def create_app(db_path: Path) -> FastAPI:
    """Create the read-only Clinical Query API FastAPI application."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not db_path.is_file():
            raise FileNotFoundError(f"Clean DuckDB database not found: {db_path}")

        conn = duckdb.connect(
            str(db_path),
            read_only=True,
            config={"enable_external_access": "false"},
        )
        try:
            existing = {
                row[0]
                for row in conn.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'main'"
                ).fetchall()
            }
            missing = sorted(_REQUIRED_TABLES - existing)
            if missing:
                raise RuntimeError(
                    f"Database {db_path} is missing required tables: {', '.join(missing)}"
                )
            app.state.db_conn = conn
            yield
        finally:
            conn.close()

    app = FastAPI(
        title="Mini Clinical Data Platform — Read-Only Query API",
        description=(
            "Aggregate-only clinical cohort query API backed by de-identified clean.duckdb. "
            "Enforces strict Pydantic validation, parameterized SQL, < 10 small-cell "
            "suppression, and sanitized error responses."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.exception_handler(RequestValidationError)
    def _handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        fields = [
            ".".join(str(part) for part in err.get("loc", ()))
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": "validation_error",
                "message": "Invalid request payload.",
                "fields": fields,
            },
        )

    @app.exception_handler(StarletteHTTPException)
    def _handle_http_error(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": "http_error",
                "message": "Request failed.",
            },
        )

    @app.exception_handler(Exception)
    def _handle_unexpected_error(
        request: Request, exc: Exception
    ) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error": "internal_error",
                "message": "An unexpected error occurred.",
            },
        )

    @app.get(
        "/health",
        response_model=HealthResponse,
        summary="Health and metadata check",
    )
    def health(
        cursor: duckdb.DuckDBPyConnection = Depends(get_cursor),
    ) -> HealthResponse:
        ready, dates_shifted, as_of = fetch_health_status(cursor)
        return HealthResponse(
            status="ok",
            database_ready=ready,
            dates_shifted=dates_shifted,
            as_of=as_of,
        )

    @app.get(
        "/audit/summary",
        response_model=AuditSummaryResponse,
        summary="Aggregate audit counts and run metadata",
    )
    def audit_summary(
        cursor: duckdb.DuckDBPyConnection = Depends(get_cursor),
    ) -> AuditSummaryResponse:
        return fetch_audit_summary(cursor)

    @app.post(
        "/query/count",
        response_model=CountResponse,
        summary="Aggregate patient count with < 10 suppression",
    )
    def query_count(
        req: CohortQueryRequest,
        cursor: duckdb.DuckDBPyConnection = Depends(get_cursor),
    ) -> CountResponse:
        """Count distinct matching patients.

        `min_age` precedence:
        1. If `drug_ingredient` is provided, `min_age` is evaluated at `first_drug_date`
           (`MIN(start_date)` for that ingredient).
        2. Else if `diagnosis_code` is provided, `min_age` is evaluated at `first_diag_date`
           (`MIN(start_date)` for that diagnosis).
        3. Else (`lab` only), `min_age` is evaluated on the matching observation's `age_at_event`.
        """
        return count_cohort(cursor, req)

    @app.get(
        "/query/research-question",
        response_model=ResearchQuestionResponse,
        summary="Canonical research-question cohort count",
    )
    def query_research_question(
        cursor: duckdb.DuckDBPyConnection = Depends(get_cursor),
    ) -> ResearchQuestionResponse:
        """Return the distinct patient count for diabetes (44054006) + metformin
        at age >= 18 + HbA1c (4548-4) > 5.7% strictly after first metformin start_date."""
        return run_research_question(cursor)

    return app
