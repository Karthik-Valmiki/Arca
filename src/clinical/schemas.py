"""Strict Pydantic v2 request and response schemas for the read-only Clinical Query API."""

from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

import clinical.config as clinical_config

_CODE_RE = re.compile(r"^[A-Za-z0-9.\-]{1,32}$")
_INGREDIENT_RE = re.compile(r"^[a-z0-9 \-]{1,80}$")


class StrictBaseModel(BaseModel):
    """Base model forbidding unknown extra fields."""

    model_config = ConfigDict(extra="forbid")


class LabFilter(StrictBaseModel):
    """Numeric observation filter for cohort count queries."""

    code: str
    operator: Literal[">", ">=", "<", "<="]
    value: float
    unit: str | None = None
    after_first_drug: bool = False

    @field_validator("code")
    @classmethod
    def _validate_code(cls, v: str) -> str:
        cleaned = v.strip()
        if not _CODE_RE.fullmatch(cleaned):
            raise ValueError("Invalid lab code format.")
        return cleaned

    @field_validator("value")
    @classmethod
    def _validate_value(cls, v: float) -> float:
        if not math.isfinite(v) or v < -1e6 or v > 1e6:
            raise ValueError("Lab value must be finite and within [-1e6, 1e6].")
        return v

    @field_validator("unit")
    @classmethod
    def _validate_unit(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned or len(cleaned) > 32:
            raise ValueError("Lab unit must be 1-32 characters when provided.")
        return cleaned


class CohortQueryRequest(StrictBaseModel):
    """Cohort count query filters."""

    diagnosis_code: str | None = None
    drug_ingredient: str | None = None
    lab: LabFilter | None = None
    min_age: int | None = Field(default=None, ge=0, le=130)

    @field_validator("diagnosis_code")
    @classmethod
    def _validate_diagnosis_code(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not _CODE_RE.fullmatch(cleaned):
            raise ValueError("Invalid diagnosis code format.")
        return cleaned

    @field_validator("drug_ingredient")
    @classmethod
    def _validate_drug_ingredient(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().lower()
        if not _INGREDIENT_RE.fullmatch(cleaned):
            raise ValueError("Invalid drug ingredient format.")
        return cleaned

    @model_validator(mode="after")
    def _validate_combinations_and_allowlist(self) -> CohortQueryRequest:
        if self.diagnosis_code is None and self.drug_ingredient is None and self.lab is None:
            raise ValueError(
                "At least one of diagnosis_code, drug_ingredient, or lab must be provided."
            )
        if self.lab is not None and self.lab.after_first_drug and self.drug_ingredient is None:
            raise ValueError(
                "drug_ingredient must be provided when lab.after_first_drug is true."
            )

        if clinical_config.STRICT_VALUE_ALLOWLIST:
            allowlist = clinical_config.QUERY_ALLOWLIST
            if self.min_age is not None and self.min_age not in allowlist["min_ages"]:  # type: ignore[operator]
                raise ValueError("min_age is not in configured allowlist.")
            if self.lab is not None:
                if self.lab.operator not in allowlist["operators"]:  # type: ignore[operator]
                    raise ValueError("lab.operator is not in configured allowlist.")
                lab_thresholds: dict[str, tuple[float, ...]] = allowlist["lab_thresholds"]  # type: ignore[assignment]
                if self.lab.code in lab_thresholds and self.lab.value not in lab_thresholds[self.lab.code]:
                    raise ValueError("lab.value is not in configured allowlist for this lab code.")
        return self


class CountResponse(StrictBaseModel):
    """Aggregate patient count response with small-cell suppression."""

    suppressed: bool
    patient_count: int | None
    reason: str | None = None


class ResearchQuestionResponse(StrictBaseModel):
    """Response for the canonical research-question cohort endpoint."""

    question: str
    filters_applied: dict[str, str | int | float | bool | None]
    result: CountResponse


class AuditSummaryRow(StrictBaseModel):
    """Grouped aggregate audit count row."""

    source_file: str
    rule_code: str
    action: str
    count: int


class AuditSummaryResponse(StrictBaseModel):
    """Aggregate audit and deterministic run metadata response."""

    total_audit_rows: int
    run_metadata: dict[str, str]
    summary: list[AuditSummaryRow]


class HealthResponse(StrictBaseModel):
    """Read-only database health and metadata response."""

    status: Literal["ok"]
    database_ready: bool
    dates_shifted: bool | None
    as_of: str | None
