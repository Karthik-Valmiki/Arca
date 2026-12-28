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
    drug_anchor: Literal["none", "first", "any"] = Field(
        default="none",
        description="Optional medication timing anchor: none, strictly after first matching prescription, or strictly after any matching prescription.",
    )
    max_days_after_drug: int | None = Field(
        default=None,
        ge=1,
        le=3650,
        description="Optional maximum number of days after the selected medication date (1 to 3650).",
    )
    alive_at_obs: bool = Field(
        default=False,
        description="When true, require the patient to have no recorded death before the lab observation date.",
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

    @model_validator(mode="after")
    def _validate_lab_timing(self) -> LabFilter:
        if self.after_first_drug and self.drug_anchor == "none":
            self.drug_anchor = "first"
        if self.max_days_after_drug is not None and self.drug_anchor == "none":
            raise ValueError(
                "drug_anchor must be 'first' or 'any' when max_days_after_drug is set."
            )
        return self


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


class CohortQueryRequest(StrictBaseModel):
    """Criteria for counting matching patients in a clinical cohort."""

    diagnosis_code: str | None = Field(
        default=None,
        description="Standard diagnosis code (for example, 44054006 for diabetes).",
    )
    diagnosis_codes: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=20,
        description="Optional list of 1 to 20 diagnosis codes.",
    )
    diagnosis_match: Literal["any", "all"] = Field(
        default="any",
        description="Whether patients must match any listed diagnosis or all listed diagnoses.",
    )
    exclude_diagnosis_codes: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=20,
        description="Optional list of 1 to 20 diagnosis codes to exclude.",
    )
    drug_ingredient: str | None = Field(
        default=None,
        description="Generic medication ingredient name (for example, metformin).",
    )
    drug_ingredients: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=10,
        description="Optional list of 1 to 10 generic medication ingredients.",
    )
    drug_match: Literal["any", "all"] = Field(
        default="any",
        description="Whether patients must match any listed medication or all listed medications.",
    )
    drug_after_first_diagnosis: bool = Field(
        default=False,
        description="When true, require the qualifying medication start date to be strictly after the first matching diagnosis date.",
    )
    lab: LabFilter | None = Field(
        default=None,
        description="Optional lab measurement filter.",
    )
    labs: list[LabFilter] | None = Field(
        default=None,
        min_length=1,
        max_length=10,
        description="Optional list of 1 to 10 lab measurement filters.",
    )
    min_age: int | None = Field(
        default=None,
        ge=0,
        le=130,
        description="Optional minimum patient age (0 to 130).",
    )
    max_age: int | None = Field(
        default=None,
        ge=0,
        le=130,
        description="Optional maximum patient age (0 to 130).",
    )
    age_basis: Literal["event", "as_of"] = Field(
        default="event",
        description="Whether age bounds apply at the first relevant event or at the dataset reference date.",
    )
    vital_status: Literal["any", "alive", "deceased"] = Field(
        default="any",
        description="Optional vital status filter: any, alive, or deceased.",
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

    @field_validator("diagnosis_codes", "exclude_diagnosis_codes")
    @classmethod
    def _validate_code_list(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        cleaned_list: list[str] = []
        for item in v:
            cleaned = item.strip()
            if not _CODE_RE.fullmatch(cleaned):
                raise ValueError("Invalid diagnosis code format.")
            cleaned_list.append(cleaned)
        return _dedupe_preserve_order(cleaned_list)

    @field_validator("drug_ingredient")
    @classmethod
    def _validate_drug_ingredient(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().lower()
        if not _INGREDIENT_RE.fullmatch(cleaned):
            raise ValueError("Invalid drug ingredient format.")
        return cleaned

    @field_validator("drug_ingredients")
    @classmethod
    def _validate_drug_list(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        cleaned_list: list[str] = []
        for item in v:
            cleaned = item.strip().lower()
            if not _INGREDIENT_RE.fullmatch(cleaned):
                raise ValueError("Invalid drug ingredient format.")
            cleaned_list.append(cleaned)
        return _dedupe_preserve_order(cleaned_list)

    def resolved_diagnosis_codes(self) -> list[str]:
        """Return deduplicated diagnosis codes combining singular and plural fields."""
        items: list[str] = []
        if self.diagnosis_code is not None:
            items.append(self.diagnosis_code)
        if self.diagnosis_codes is not None:
            items.extend(self.diagnosis_codes)
        return _dedupe_preserve_order(items)

    def resolved_drug_ingredients(self) -> list[str]:
        """Return deduplicated drug ingredients combining singular and plural fields."""
        items: list[str] = []
        if self.drug_ingredient is not None:
            items.append(self.drug_ingredient)
        if self.drug_ingredients is not None:
            items.extend(self.drug_ingredients)
        return _dedupe_preserve_order(items)

    def resolved_labs(self) -> list[LabFilter]:
        """Return all lab filters combining singular and plural fields."""
        items: list[LabFilter] = []
        if self.lab is not None:
            items.append(self.lab)
        if self.labs is not None:
            items.extend(self.labs)
        return items

    @model_validator(mode="after")
    def _validate_combinations_and_allowlist(self) -> CohortQueryRequest:
        diag_codes = self.resolved_diagnosis_codes()
        drugs = self.resolved_drug_ingredients()
        lab_list = self.resolved_labs()

        if not diag_codes and not drugs and not lab_list:
            raise ValueError(
                "At least one diagnosis, medication, or lab criterion must be provided."
            )
        if self.max_age is not None and self.min_age is not None and self.max_age < self.min_age:
            raise ValueError("max_age must be greater than or equal to min_age.")
        if self.drug_after_first_diagnosis and (not diag_codes or not drugs):
            raise ValueError(
                "Both a diagnosis and a medication must be provided when drug_after_first_diagnosis is true."
            )
        for lab_item in lab_list:
            if lab_item.drug_anchor != "none" and not drugs:
                raise ValueError(
                    "A medication must be provided when a lab medication timing anchor is enabled."
                )

        if clinical_config.STRICT_VALUE_ALLOWLIST:
            allowlist = clinical_config.QUERY_ALLOWLIST
            if self.min_age is not None and self.min_age not in allowlist["min_ages"]:  # type: ignore[operator]
                raise ValueError("min_age is not in configured allowlist.")
            if self.max_age is not None and self.max_age not in allowlist["min_ages"]:  # type: ignore[operator]
                raise ValueError("max_age is not in configured allowlist.")
            lab_thresholds: dict[str, tuple[float, ...]] = allowlist["lab_thresholds"]  # type: ignore[assignment]
            for lab_item in lab_list:
                if lab_item.operator not in allowlist["operators"]:  # type: ignore[operator]
                    raise ValueError("lab.operator is not in configured allowlist.")
                if lab_item.code in lab_thresholds and lab_item.value not in lab_thresholds[lab_item.code]:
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
    count: int | str


class AuditSummaryResponse(StrictBaseModel):
    """Summary of dataset quality checks."""

    total_audit_rows: int | str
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
