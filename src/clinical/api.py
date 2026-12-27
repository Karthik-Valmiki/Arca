"""Read-only cohort query service for Arca."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import duckdb
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from clinical.config import API_TITLE
from clinical.query import (
    count_cohort,
    fetch_audit_summary,
    fetch_catalog,
    fetch_health_status,
    run_research_question,
)
from clinical.schemas import (
    AuditSummaryResponse,
    CatalogResponse,
    CohortQueryRequest,
    CountResponse,
    HealthResponse,
    ResearchQuestionResponse,
)
from clinical.ui import SEARCH_PAGE_HTML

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
    """Create the Arca web application."""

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
        title=API_TITLE,
        description=(
            "Privacy-preserving clinical cohort query service. Returns aggregate "
            "patient counts only and withholds small group counts to protect patient privacy."
        ),
        version="0.1.0",
        openapi_tags=[
            {
                "name": "Cohort Queries",
                "description": "Count distinct patients matching clinical criteria.",
            },
            {
                "name": "Service Status",
                "description": "Check dataset readiness and privacy status.",
            },
        ],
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
        "/",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    def search_page() -> HTMLResponse:
        return HTMLResponse(content=SEARCH_PAGE_HTML)

    @app.get(
        "/catalog",
        response_model=CatalogResponse,
        include_in_schema=False,
    )
    def catalog(
        cursor: duckdb.DuckDBPyConnection = Depends(get_cursor),
    ) -> CatalogResponse:
        return fetch_catalog(cursor)

    @app.get(
        "/health",
        response_model=HealthResponse,
        tags=["Service Status"],
        summary="Service readiness check",
    )
    def health(
        cursor: duckdb.DuckDBPyConnection = Depends(get_cursor),
    ) -> HealthResponse:
        """Check whether the clinical dataset is loaded and ready for queries."""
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
        include_in_schema=False,
    )
    def audit_summary(
        cursor: duckdb.DuckDBPyConnection = Depends(get_cursor),
    ) -> AuditSummaryResponse:
        return fetch_audit_summary(cursor)

    @app.post(
        "/query/count",
        response_model=CountResponse,
        tags=["Cohort Queries"],
        summary="Count matching patients",
    )
    def query_count(
        req: CohortQueryRequest,
        cursor: duckdb.DuckDBPyConnection = Depends(get_cursor),
    ) -> CountResponse:
        """Count distinct patients matching the requested clinical criteria.

        When a minimum age is provided, age is evaluated at the patient's first
        matching medication if specified, otherwise at their first matching
        diagnosis, or at the matching lab observation when only a lab filter is used.
        Counts below the privacy threshold are withheld.
        """
        return count_cohort(cursor, req)

    @app.get(
        "/query/research-question",
        response_model=ResearchQuestionResponse,
        tags=["Cohort Queries"],
        summary="Primary diabetes and metformin cohort count",
    )
    def query_research_question(
        cursor: duckdb.DuckDBPyConnection = Depends(get_cursor),
    ) -> ResearchQuestionResponse:
        """Return the distinct patient count for adults (age 18 or older) with
        diabetes (44054006) prescribed metformin who had an HbA1c (4548-4) result
        above 5.7% strictly after their first metformin prescription."""
        return run_research_question(cursor)

    return app
