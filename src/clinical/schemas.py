"""Request and response schemas for the Arca cohort query service."""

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
    """Lab measurement filter for a cohort query."""

    code: str = Field(
        description="Standard lab test code (for example, 4548-4 for HbA1c).",
    )
    operator: Literal[">", ">=", "<", "<="] = Field(
        description="Comparison operator applied to the numeric lab result.",
    )
    value: float = Field(
        description="Numeric threshold to compare against the lab result.",
    )
    unit: str | None = Field(
        default=None,
        description="Optional measurement unit (for example, %).",
    )
    after_first_drug: bool = Field(
        default=False,
        description="When true, only include lab results recorded strictly after the patient's first prescription of the selected medication.",
    )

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
    """Criteria for counting matching patients in a clinical cohort."""

    diagnosis_code: str | None = Field(
        default=None,
        description="Standard diagnosis code (for example, 44054006 for diabetes).",
    )
    drug_ingredient: str | None = Field(
        default=None,
        description="Generic medication ingredient name (for example, metformin).",
    )
    lab: LabFilter | None = Field(
        default=None,
        description="Optional lab measurement filter.",
    )
    min_age: int | None = Field(
        default=None,
        ge=0,
        le=130,
        description="Optional minimum patient age (0 to 130) at the relevant clinical event.",
    )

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
    """Aggregate patient count result."""

    suppressed: bool = Field(
        description="True when the patient count is withheld to protect privacy.",
    )
    patient_count: int | None = Field(
        description="Number of matching patients, or null when withheld for privacy.",
    )
    reason: str | None = Field(
        default=None,
        description="Plain-language explanation when a count is withheld.",
    )


class ResearchQuestionResponse(StrictBaseModel):
    """Result for the primary diabetes and metformin research question."""

    question: str = Field(
        description="Plain-language description of the cohort question.",
    )
    filters_applied: dict[str, str | int | float | bool | None] = Field(
        description="Cohort criteria applied to compute the count.",
    )
    result: CountResponse = Field(
        description="Matching patient count or privacy notice.",
    )


class AuditSummaryRow(StrictBaseModel):
    """Grouped data quality summary row."""

    source_file: str
    rule_code: str
    action: str
    count: int


class AuditSummaryResponse(StrictBaseModel):
    """Summary of dataset quality checks."""

    total_audit_rows: int
    run_metadata: dict[str, str]
    summary: list[AuditSummaryRow]


class HealthResponse(StrictBaseModel):
    """Service readiness and dataset status."""

    status: Literal["ok"] = Field(
        description="Service availability indicator.",
    )
    database_ready: bool = Field(
        description="True when the clinical dataset is loaded and ready for queries.",
    )
    dates_shifted: bool | None = Field(
        description="Indicates whether event dates have been privacy-shifted.",
    )
    as_of: str | None = Field(
        description="Reference date of the prepared dataset (YYYY-MM-DD).",
    )


class CatalogDiagnosis(StrictBaseModel):
    """Distinct diagnosis option available for cohort filtering."""

    code: str
    description: str


class CatalogLab(StrictBaseModel):
    """Distinct numeric lab option available for cohort filtering."""

    code: str
    description: str
    unit: str | None = None


class CatalogResponse(StrictBaseModel):
    """Available clinical filter options without counts or patient identifiers."""

    diagnoses: list[CatalogDiagnosis]
    drugs: list[str]
    labs: list[CatalogLab]
