"""Phase 4 unit and integration tests for T1-T5 bad inputs, schemas, API, and concurrency."""

from __future__ import annotations

import csv
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import clinical.config as clinical_config
from clinical.api import create_app
from clinical.cli import app as cli_app
from clinical.config import (
    CONDITIONS_SPEC,
    MEDICATIONS_SPEC,
    OBSERVATIONS_SPEC,
    PATIENTS_SPEC,
    RULE_U1_HBA1C_BAD_UNIT,
    RULE_U1_HBA1C_CONVERTED,
    RULE_V3_ORPHAN_PATIENT,
    RULE_V4_INVALID_DATE,
)
from clinical.pipeline import run_pipeline

AS_OF = date(2026, 12, 28)
runner = CliRunner()


def _patient(pid: str, birthdate: str = "1980-01-01") -> dict[str, str]:
    row = {col: "" for col in PATIENTS_SPEC.required_columns}
    row.update(
        {
            "Id": pid,
            "BIRTHDATE": birthdate,
            "SSN": f"999-{pid[-4:].zfill(4)}",
            "FIRST": f"First{pid}",
            "LAST": f"Last{pid}",
            "GENDER": "F",
        }
    )
    return row


def _condition(
    pid: str,
    start: str = "2020-01-01",
    code: str = "44054006",
) -> dict[str, str]:
    return {
        "START": start,
        "STOP": "",
        "PATIENT": pid,
        "ENCOUNTER": f"ENC_{pid}",
        "CODE": code,
        "DESCRIPTION": "Diabetes",
    }


def _medication(
    pid: str,
    start: str = "2020-01-01T10:00:00Z",
    code: str = "860975",
    description: str = "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet",
) -> dict[str, str]:
    return {
        "START": start,
        "STOP": "",
        "PATIENT": pid,
        "PAYER": "PAY_1",
        "ENCOUNTER": f"ENC_{pid}",
        "CODE": code,
        "DESCRIPTION": description,
        "BASE_COST": "10.0",
        "PAYER_COVERAGE": "5.0",
        "DISPENSES": "1",
        "TOTALCOST": "10.0",
        "REASONCODE": "",
        "REASONDESCRIPTION": "",
    }


def _observation(
    pid: str,
    obs_date: str = "2020-02-01T09:00:00Z",
    code: str = "4548-4",
    value: str = "6.5",
    units: str = "%",
    obs_type: str = "numeric",
) -> dict[str, str]:
    return {
        "DATE": obs_date,
        "PATIENT": pid,
        "ENCOUNTER": f"ENC_{pid}",
        "CODE": code,
        "DESCRIPTION": "HbA1c",
        "VALUE": value,
        "UNITS": units,
        "TYPE": obs_type,
    }


def _write_csv(path: Path, columns: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _write_all(
    data_dir: Path,
    patients: list[dict[str, str]],
    conditions: list[dict[str, str]],
    medications: list[dict[str, str]],
    observations: list[dict[str, str]],
) -> None:
    _write_csv(data_dir / PATIENTS_SPEC.filename, PATIENTS_SPEC.required_columns, patients)
    _write_csv(data_dir / CONDITIONS_SPEC.filename, CONDITIONS_SPEC.required_columns, conditions)
    _write_csv(data_dir / MEDICATIONS_SPEC.filename, MEDICATIONS_SPEC.required_columns, medications)
    _write_csv(data_dir / OBSERVATIONS_SPEC.filename, OBSERVATIONS_SPEC.required_columns, observations)


def _build_api_fixture(tmp_path: Path) -> Path:
    """Create a 12-patient synthetic clean.duckdb where 10 qualify for research question."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients = [_patient(f"P{i:03d}", birthdate="1980-01-01") for i in range(1, 12)]
    # P012 is age 17 on first metformin (2020-01-01) -> excluded from min_age >= 18
    patients.append(_patient("P012", birthdate="2002-06-01"))

    conditions = [_condition(f"P{i:03d}", start="2019-01-01") for i in range(1, 13)]
    medications = [_medication(f"P{i:03d}", start="2020-01-01T08:00:00Z") for i in range(1, 13)]

    observations = []
    # P001..P010 qualify (> 5.7% strictly after 2020-01-01); P001 uses 48 mmol/mol (~6.543%)
    observations.append(
        _observation("P001", obs_date="2020-02-01T09:00:00Z", value="48", units="mmol/mol")
    )
    for i in range(2, 11):
        observations.append(
            _observation(
                f"P{i:03d}",
                obs_date="2020-02-01T09:00:00Z",
                value=str(6.0 + i * 0.1),
                units="%",
            )
        )
    # P011 has HbA1c on exact same day as first metformin -> excluded by strict >
    observations.append(
        _observation("P011", obs_date="2020-01-01T23:00:00Z", value="7.2", units="%")
    )
    # P012 is under 18 -> excluded by min_age >= 18
    observations.append(
        _observation("P012", obs_date="2020-02-01T09:00:00Z", value="7.2", units="%")
    )
    # Non-numeric observation on P001 -> must be ignored by numeric lab filter
    observations.append(
        _observation(
            "P001",
            obs_date="2020-03-01T09:00:00Z",
            code="9999-9",
            value="999",
            units="score",
            obs_type="text",
        )
    )

    _write_all(data_dir, patients, conditions, medications, observations)
    summary = run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok
    return out_dir / "clean.duckdb"


def test_bad_input_suite_t1_through_t5(tmp_path: Path) -> None:
    """T1-T5 bad-input & suppression suite."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    # 10 valid patients (P001..P010) + 1 bad patient row? No, T1-T4 in child tables + T5 suppression
    patients = [_patient(f"P{i:03d}", birthdate="1980-01-01") for i in range(1, 11)]
    conditions = [_condition(f"P{i:03d}", start="2020-01-01") for i in range(1, 11)]
    # T3: invalid calendar date 2025-02-30 -> V4 quarantine
    conditions.append(_condition("P001", start="2025-02-30"))
    # T4: unknown PATIENT -> V3 quarantine
    conditions.append(_condition("P_UNKNOWN_999", start="2020-05-01"))

    medications = [_medication(f"P{i:03d}", start="2020-01-01T08:00:00Z") for i in range(1, 11)]

    observations = [
        # T1: 48 mmol/mol -> converted to ~6.543% (U1_HBA1C_CONVERTED)
        _observation("P001", obs_date="2020-02-01T09:00:00Z", value="48", units="mmol/mol"),
    ]
    for i in range(2, 11):
        # P010 gets value 9.2 so narrow query > 9.0 matches exactly 1 patient (T5)
        val = "9.2" if i == 10 else "6.4"
        observations.append(
            _observation(f"P{i:03d}", obs_date="2020-02-01T09:00:00Z", value=val, units="%")
        )
    # T2: HbA1c with unit mg/dL -> U1_HBA1C_BAD_UNIT quarantine
    observations.append(
        _observation("P002", obs_date="2020-03-01T09:00:00Z", value="120", units="mg/dL")
    )

    _write_all(data_dir, patients, conditions, medications, observations)
    summary = run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok

    audit_map = {
        (a.source_file, a.rule_code, a.action): a.count for a in summary.audit_summary
    }
    # T1, T2, T3, T4 verified in audit
    assert audit_map[("observations.csv", RULE_U1_HBA1C_CONVERTED, "NORMALIZED")] == 1
    assert audit_map[("observations.csv", RULE_U1_HBA1C_BAD_UNIT, "QUARANTINE")] == 1
    assert audit_map[("conditions.csv", RULE_V4_INVALID_DATE, "QUARANTINE")] == 1
    assert audit_map[("conditions.csv", RULE_V3_ORPHAN_PATIENT, "QUARANTINE")] == 1

    # Verify T1 converted value in clean.duckdb (~6.543)
    con = duckdb.connect(str(out_dir / "clean.duckdb"), read_only=True)
    try:
        vals = sorted(
            r[0]
            for r in con.execute(
                "SELECT canonical_value FROM observations WHERE code = '4548-4'"
            ).fetchall()
        )
        assert any(abs(v - (0.09148 * 48 + 2.152)) < 1e-6 for v in vals)
    finally:
        con.close()

    app = create_app(out_dir / "clean.duckdb")
    with TestClient(app) as client:
        # T1 counted in > 5.7% -> all 10 patients match
        r_all = client.post(
            "/query/count",
            json={
                "lab": {
                    "code": "4548-4",
                    "operator": ">",
                    "value": 5.7,
                    "unit": "%",
                }
            },
        )
        assert r_all.status_code == 200
        assert r_all.json() == {"suppressed": False, "patient_count": 10, "reason": None}

        # T5: narrow query matching 1 patient -> suppressed
        r_one = client.post(
            "/query/count",
            json={"lab": {"code": "4548-4", "operator": ">", "value": 9.0, "unit": "%"}},
        )
        assert r_one.status_code == 200
        body_one = r_one.json()
        assert body_one["suppressed"] is True
        assert body_one["patient_count"] is None
        assert body_one["reason"]

        # 0 matches -> exact same JSON body as 1 match
        r_zero = client.post(
            "/query/count",
            json={"lab": {"code": "4548-4", "operator": ">", "value": 99.0, "unit": "%"}},
        )
        assert r_zero.status_code == 200
        assert r_zero.json() == body_one

        # 9 matches -> exact same JSON body as 0 and 1
        r_nine = client.post(
            "/query/count",
            json={"lab": {"code": "4548-4", "operator": "<", "value": 9.0, "unit": "%"}},
        )
        assert r_nine.status_code == 200
        assert r_nine.json() == body_one


def test_research_question_filters_and_min_age_precedence(tmp_path: Path) -> None:
    db_path = _build_api_fixture(tmp_path)
    app = create_app(db_path)

    with TestClient(app) as client:
        rq = client.get("/query/research-question")
        assert rq.status_code == 200
        rq_data = rq.json()
        assert rq_data["result"] == {
            "suppressed": False,
            "patient_count": 10,
            "reason": None,
        }

        # diagnosis_code-only (12 patients: 11 age >= 18 at diagnosis, P012 age 16 at 2019-01-01)
        r_diag = client.post(
            "/query/count",
            json={"diagnosis_code": "44054006", "min_age": 18},
        )
        assert r_diag.status_code == 200
        assert r_diag.json()["patient_count"] == 11

        # drug_ingredient-only
        r_drug = client.post(
            "/query/count",
            json={"drug_ingredient": "Metformin", "min_age": 18},
        )
        assert r_drug.status_code == 200
        assert r_drug.json()["patient_count"] == 11

        # lab-only (non-numeric code 9999-9 ignored -> suppressed with 0 matches)
        r_nonnum = client.post(
            "/query/count",
            json={"lab": {"code": "9999-9", "operator": ">", "value": 0}},
        )
        assert r_nonnum.status_code == 200
        assert r_nonnum.json()["suppressed"] is True

        # lab-only matching P001..P011 (11 patients age >= 18 on obs_date)
        r_lab = client.post(
            "/query/count",
            json={"lab": {"code": "4548-4", "operator": ">", "value": 5.7}, "min_age": 18},
        )
        assert r_lab.status_code == 200
        assert r_lab.json()["patient_count"] == 11


def test_schema_validation_allowlist_and_sanitized_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _build_api_fixture(tmp_path)
    app = create_app(db_path)

    with TestClient(app) as client:
        # Extra unknown field with sentinel -> 422 and sentinel NOT echoed
        r_extra = client.post(
            "/query/count",
            json={"diagnosis_code": "44054006", "extra_field": "SECRET_SENTINEL_XYZ"},
        )
        assert r_extra.status_code == 422
        assert "SECRET_SENTINEL_XYZ" not in r_extra.text
        assert r_extra.json()["error"] == "validation_error"

        # SQL injection attempt in operator -> 422 and not echoed
        r_op = client.post(
            "/query/count",
            json={
                "lab": {
                    "code": "4548-4",
                    "operator": "> 0 OR 1=1",
                    "value": 5.7,
                }
            },
        )
        assert r_op.status_code == 422
        assert "OR 1=1" not in r_op.text

        # after_first_drug=true without drug_ingredient -> 422
        r_dep = client.post(
            "/query/count",
            json={
                "diagnosis_code": "44054006",
                "lab": {
                    "code": "4548-4",
                    "operator": ">",
                    "value": 5.7,
                    "after_first_drug": True,
                },
            },
        )
        assert r_dep.status_code == 422

        # Empty body {} -> 422
        r_empty = client.post("/query/count", json={})
        assert r_empty.status_code == 422

        # Non-finite float rejected -> 422
        r_nan = client.post(
            "/query/count",
            content='{"lab": {"code": "4548-4", "operator": ">", "value": NaN}}',
            headers={"Content-Type": "application/json"},
        )
        assert r_nan.status_code == 422

        # 404 sanitized HTTP error
        r_404 = client.get("/nonexistent-route")
        assert r_404.status_code == 404
        assert r_404.json() == {"error": "http_error", "message": "Request failed."}

        # STRICT_VALUE_ALLOWLIST toggle
        monkeypatch.setattr(clinical_config, "STRICT_VALUE_ALLOWLIST", True)
        r_bad_age = client.post(
            "/query/count",
            json={"diagnosis_code": "44054006", "min_age": 19},
        )
        assert r_bad_age.status_code == 422

        r_bad_thresh = client.post(
            "/query/count",
            json={"lab": {"code": "4548-4", "operator": ">", "value": 5.8}},
        )
        assert r_bad_thresh.status_code == 422

        r_allowed = client.post(
            "/query/count",
            json={
                "diagnosis_code": "44054006",
                "min_age": 18,
                "lab": {"code": "4548-4", "operator": ">", "value": 5.7},
            },
        )
        assert r_allowed.status_code == 200


def test_health_audit_missing_db_and_concurrency(tmp_path: Path) -> None:
    db_path = _build_api_fixture(tmp_path)

    # Missing DB causes startup failure and CLI serve fail-fast
    missing_db = tmp_path / "missing.duckdb"
    with pytest.raises(FileNotFoundError):
        with TestClient(create_app(missing_db)):
            pass

    res_cli = runner.invoke(cli_app, ["serve", "--db", str(missing_db)])
    assert res_cli.exit_code != 0
    assert "not found" in res_cli.output.lower()

    app = create_app(db_path)
    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json() == {
            "status": "ok",
            "database_ready": True,
            "dates_shifted": True,
            "as_of": "2026-12-28",
        }

        a = client.get("/audit/summary")
        assert a.status_code == 200
        a_json = a.json()
        assert "source_row_num" not in a.text
        assert "patient_token" not in a.text
        assert a_json["run_metadata"]["as_of"] == "2026-12-28"

        # 12 concurrent requests against the same TestClient
        payload = {
            "diagnosis_code": "44054006",
            "drug_ingredient": "metformin",
            "min_age": 18,
            "lab": {
                "code": "4548-4",
                "operator": ">",
                "value": 5.7,
                "unit": "%",
                "after_first_drug": True,
            },
        }

        def _hit(_: int):
            resp = client.post("/query/count", json=payload)
            return resp.status_code, resp.json()

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(_hit, range(12)))

        assert all(status == 200 for status, _ in results)
        assert all(
            body == {"suppressed": False, "patient_count": 10, "reason": None}
            for _, body in results
        )


def test_arca_search_page_openapi_hygiene_and_readme_svg(tmp_path: Path) -> None:
    db_path = _build_api_fixture(tmp_path)
    app = create_app(db_path)

    with TestClient(app) as client:
        # GET / returns 200 HTML containing Arca and no em/en dashes
        home = client.get("/")
        assert home.status_code == 200
        assert "text/html" in home.headers["content-type"]
        assert "Arca" in home.text
        assert "\u2014" not in home.text
        assert "\u2013" not in home.text

        # GET /openapi.json has title Arca, no em/en dashes, no forbidden internal keywords
        spec_resp = client.get("/openapi.json")
        assert spec_resp.status_code == 200
        spec = spec_resp.json()
        assert spec["info"]["title"] == "Arca"

        spec_text = spec_resp.text
        assert "\u2014" not in spec_text
        assert "\u2013" not in spec_text

        lower_spec = spec_text.lower()
        forbidden_terms = (
            "duckdb",
            "pydantic",
            "starlette",
            "uvicorn",
            "fastapi",
            "hmac",
            "sql",
            "cte",
            "threadpool",
            "cursor",
            "s1",
            "s2",
            "s3",
            "s4",
            "s5",
            "v1",
            "v2",
            "v3",
            "v4",
            "v5",
            "v6",
            "v7",
            "v8",
            "canonical",
            "run_metadata",
            "run metadata",
            "aggregate audit",
            "small-cell",
            "suppression threshold",
            "clean.duckdb",
            "staging.duckdb",
            "parameterized",
        )
        for term in forbidden_terms:
            assert not re.search(rf"\b{re.escape(term)}\b", lower_spec), (
                f"Forbidden internal term found in OpenAPI spec: {term}"
            )

        # /audit/summary and / are excluded from OpenAPI schema, while /audit/summary still returns 200
        assert "/audit/summary" not in spec["paths"]
        assert "/" not in spec["paths"]
        audit_resp = client.get("/audit/summary")
        assert audit_resp.status_code == 200

        # Suppressed reason is plain and non-technical
        suppressed = client.post(
            "/query/count",
            json={"lab": {"code": "4548-4", "operator": ">", "value": 99.0}},
        )
        assert suppressed.status_code == 200
        assert suppressed.json()["reason"] == "Count withheld to protect patient privacy."

    # README.md references the existing .svg file in assets/
    repo_root = Path(__file__).resolve().parent.parent
    svg_files = list((repo_root / "assets").glob("*.svg"))
    assert svg_files, "Expected at least one .svg file in assets/"
    readme_text = (repo_root / "README.md").read_text(encoding="utf-8")
    for svg_file in svg_files:
        assert f"assets/{svg_file.name}" in readme_text


def test_catalog_reflects_dataset_without_pii_or_counts(tmp_path: Path) -> None:
    db_path = _build_api_fixture(tmp_path)
    app = create_app(db_path)

    with TestClient(app) as client:
        # GET / HTML/JS has zero hardcoded clinical codes or drug names
        home = client.get("/")
        assert home.status_code == 200
        assert "44054006" not in home.text
        assert "metformin" not in home.text.lower()
        assert "4548-4" not in home.text

        # GET /catalog reflects the synthetic dataset's distinct diagnosis, drug, and numeric lab
        resp = client.get("/catalog")
        assert resp.status_code == 200
        data = resp.json()

        assert data["diagnoses"] == [
            {"code": "44054006", "description": "Diabetes"},
        ]
        assert data["drugs"] == ["metformin"]
        # Non-numeric observation 9999-9 from fixture must be excluded
        assert data["labs"] == [
            {"code": "4548-4", "description": "HbA1c", "unit": "%"},
        ]

        # Zero patient tokens, zero counts, zero individual records
        raw_text = resp.text.lower()
        assert "patient_token" not in raw_text
        assert "patient_count" not in raw_text
        assert "count" not in raw_text
        assert "p001" not in raw_text


def test_f1_description_and_catalog_suppression(tmp_path: Path) -> None:
    """F1: Rare (code, description) pairs are nullified in clean.duckdb and omitted from /catalog."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients = [_patient(f"P{i:03d}", birthdate="1980-01-01") for i in range(1, 13)]
    patients[0]["FIRST"] = "AliceUnique"
    patients[0]["LAST"] = "ZephyrUnique"
    patients[0]["SSN"] = "999-88-7777"

    conditions = [_condition(f"P{i:03d}", start="2020-01-01") for i in range(1, 13)]
    # Plant name + SSN in 1 patient's condition description (unique code)
    conditions.append(
        {
            "START": "2020-02-01",
            "STOP": "",
            "PATIENT": "P001",
            "ENCOUNTER": "ENC_RARE",
            "CODE": "99999901",
            "DESCRIPTION": "AliceUnique ZephyrUnique SSN 999-88-7777 rare finding",
        }
    )
    medications = [_medication(f"P{i:03d}", start="2020-01-01T08:00:00Z") for i in range(1, 13)]
    observations = [_observation(f"P{i:03d}", obs_date="2020-02-01T09:00:00Z") for i in range(1, 13)]
    # Rare observation description held by 1 patient
    observations.append(
        _observation(
            "P001",
            obs_date="2020-03-01T09:00:00Z",
            code="88888-8",
            value="42",
            units="U/L",
        )
        | {"DESCRIPTION": "SecretObs AliceUnique 999-88-7777"}
    )

    _write_all(data_dir, patients, conditions, medications, observations)
    summary = run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok

    clean_bytes = (out_dir / "clean.duckdb").read_bytes()
    assert b"AliceUnique" not in clean_bytes
    assert b"ZephyrUnique" not in clean_bytes
    assert b"999-88-7777" not in clean_bytes

    report_text = (out_dir / "run_report.md").read_text(encoding="utf-8")
    assert "AliceUnique" not in report_text
    assert "999-88-7777" not in report_text

    with TestClient(create_app(out_dir / "clean.duckdb")) as client:
        cat = client.get("/catalog").json()
        diag_codes = [d["code"] for d in cat["diagnoses"]]
        lab_codes = [l["code"] for l in cat["labs"]]
        assert "44054006" in diag_codes
        assert "99999901" not in diag_codes
        assert "4548-4" in lab_codes
        assert "88888-8" not in lab_codes


def test_f2_report_scan_ignores_template_and_catches_folder_pii(tmp_path: Path) -> None:
    """F2: Single LAST='Rule'/'Zephyr' does not hard-fail, while FIRST+LAST in input folder name is caught."""
    # 1. LAST='Rule' succeeds without colliding with 'Rule Code' heading
    data_dir = tmp_path / "clean_input"
    out_dir = tmp_path / "out_ok"
    data_dir.mkdir()
    patients = [_patient("P001", birthdate="1980-01-01") | {"LAST": "Rule"}]
    _write_all(
        data_dir,
        patients,
        [_condition("P001")],
        [_medication("P001")],
        [_observation("P001")],
    )
    summary = run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.pii_scan.report_hits == 0

    # 2. Single patient surname used as input folder name does not hard-fail
    surname_dir = tmp_path / "Zephyr"
    out_single = tmp_path / "out_single"
    surname_dir.mkdir()
    patients_single = [_patient("P001", birthdate="1980-01-01") | {"LAST": "Zephyr"}]
    _write_all(
        surname_dir,
        patients_single,
        [_condition("P001")],
        [_medication("P001")],
        [_observation("P001")],
    )
    summary_single = run_pipeline(data_dir=surname_dir, out_dir=out_single, as_of_date=AS_OF)
    assert summary_single.pii_scan.report_hits == 0

    # 3. Full FIRST+LAST used as input folder name is caught by Report PII scan
    fullname_dir = tmp_path / "Alice Zephyr"
    out_bad = tmp_path / "out_bad"
    fullname_dir.mkdir()
    patients_bad = [
        _patient("P001", birthdate="1980-01-01") | {"FIRST": "Alice", "LAST": "Zephyr"}
    ]
    _write_all(
        fullname_dir,
        patients_bad,
        [_condition("P001")],
        [_medication("P001")],
        [_observation("P001")],
    )
    from clinical.verify import VerificationError

    with pytest.raises(VerificationError, match="Report PII scan"):
        run_pipeline(data_dir=fullname_dir, out_dir=out_bad, as_of_date=AS_OF)


def test_f3_under_10_masked_in_report_and_cli(tmp_path: Path) -> None:
    """F3: Counts < 10 are masked as <10 in run_report.md and CLI JSON, and 1-9 diffs withhold col 2."""
    data_dir = tmp_path / "data_8"
    out_dir = tmp_path / "out_8"
    data_dir.mkdir()
    patients = [_patient(f"P{i:03d}", birthdate="1980-01-01") for i in range(1, 9)]
    _write_all(
        data_dir,
        patients,
        [_condition(f"P{i:03d}") for i in range(1, 9)],
        [_medication(f"P{i:03d}") for i in range(1, 9)],
        [_observation(f"P{i:03d}") for i in range(1, 9)],
    )

    res = runner.invoke(
        cli_app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert res.exit_code == 0
    import json

    cli_payload = json.loads(res.output)
    for key in ("cohort_funnel", "clean_cohort_funnel", "v7_sensitivity"):
        assert all(v == "<10" for v in cli_payload[key].values())

    report_text = (out_dir / "run_report.md").read_text(encoding="utf-8")
    section_7 = report_text.split("## 7.")[1].split("## 8.")[0]
    assert "<10" in section_7
    assert "| 8 |" not in section_7

    # 12 qualifying patients, 2 with post-death observation (diff = 2 in 1..9 -> col 2 withheld)
    data_diff = tmp_path / "data_diff"
    out_diff = tmp_path / "out_diff"
    data_diff.mkdir()
    patients_diff = [
        _patient(f"P{i:03d}", birthdate="1980-01-01")
        | ({"DEATHDATE": "2020-01-15"} if i <= 2 else {})
        for i in range(1, 13)
    ]
    _write_all(
        data_diff,
        patients_diff,
        [_condition(f"P{i:03d}", start="2020-01-01") for i in range(1, 13)],
        [_medication(f"P{i:03d}", start="2020-01-01T08:00:00Z") for i in range(1, 13)],
        [_observation(f"P{i:03d}", obs_date="2020-02-01T09:00:00Z") for i in range(1, 13)],
    )
    run_pipeline(data_dir=data_diff, out_dir=out_diff, as_of_date=AS_OF)
    diff_report = (out_diff / "run_report.md").read_text(encoding="utf-8")
    assert "| Step 4: + HbA1c `4548-4 > 5.7%` strictly after first metformin | 12 | Withheld |" in diff_report


def test_f4_binary_scan_samples_all_five_categories() -> None:
    """F4: With > 200 patients, collect_binary_scan_samples samples Id, SSN, DRIVERS, PASSPORT, ADDRESS."""
    from clinical.verify import _populate_raw_pii_temp_table, collect_binary_scan_samples

    con = duckdb.connect(":memory:")
    try:
        for tbl, spec in (
            ("raw_patients", PATIENTS_SPEC),
            ("raw_conditions", CONDITIONS_SPEC),
            ("raw_medications", MEDICATIONS_SPEC),
            ("raw_observations", OBSERVATIONS_SPEC),
        ):
            cols_sql = ", ".join(f'"{c}" VARCHAR' for c in spec.required_columns)
            con.execute(f"CREATE TABLE {tbl} ({cols_sql})")

        placeholders = ", ".join(["?"] * len(PATIENTS_SPEC.required_columns))
        for i in range(1, 221):
            row = _patient(f"PAT_{i:04d}")
            row["DRIVERS"] = f"DRV_{i:06d}"
            row["PASSPORT"] = f"PSP_{i:06d}"
            row["ADDRESS"] = f"{1000 + i} Oakwood Avenue"
            vals = [row[c] for c in PATIENTS_SPEC.required_columns]
            con.execute(f"INSERT INTO raw_patients VALUES ({placeholders})", vals)

        _populate_raw_pii_temp_table(con)
        samples = collect_binary_scan_samples(con)
        counts: dict[str, int] = {}
        for cat, _ in samples:
            counts[cat] = counts.get(cat, 0) + 1

        for expected_cat in ("Id", "SSN", "DRIVERS", "PASSPORT", "ADDRESS"):
            assert counts.get(expected_cat, 0) == 50
        for excluded_cat in ("FIRST", "LAST"):
            assert counts.get(excluded_cat, 0) == 0
    finally:
        con.close()


def test_last_name_matching_diagnosis_substring_runs_successfully(tmp_path: Path) -> None:
    """A patient with LAST='Strain' plus 10+ patients with 'Strain of muscle' runs without false-positive failure."""
    from clinical.pipeline import run_pipeline

    data_dir = tmp_path / "synthetic_input"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    p1 = _patient("P001", birthdate="1980-01-01")
    p1["LAST"] = "Strain"
    patients = [p1]
    for i in range(2, 13):
        p = _patient(f"P{i:03d}", birthdate="1980-01-01")
        p["LAST"] = f"Patient{i}"
        patients.append(p)

    conditions = []
    for i in range(2, 13):
        c = _condition(f"P{i:03d}", code="267036007")
        c["DESCRIPTION"] = "Strain of muscle"
        conditions.append(c)
    _write_all(data_dir, patients=patients, conditions=conditions, medications=[], observations=[])

    result = run_pipeline(data_dir, out_dir, as_of_date=AS_OF)
    assert (out_dir / "clean.duckdb").exists()


def test_cohort_invariance_error_masks_under_10(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trigger cohort_invariance_ok=False and verify VerificationError masks <10 counts (no NameError)."""
    from clinical.normalize import CohortFunnel
    from clinical.verify import VerificationError

    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    patients = [_patient(f"P{i:03d}", birthdate="1980-01-01") for i in range(1, 5)]
    _write_all(
        data_dir,
        patients,
        [_condition(f"P{i:03d}") for i in range(1, 5)],
        [_medication(f"P{i:03d}") for i in range(1, 5)],
        [_observation(f"P{i:03d}") for i in range(1, 5)],
    )

    monkeypatch.setattr(
        "clinical.pipeline.compute_clean_cohort_funnel",
        lambda _con: CohortFunnel(
            step1_diabetes_patients=99,
            step2_with_metformin=99,
            step3_adult_at_first_metformin=99,
            step4_hba1c_gt_5_7_after_first_metformin=99,
        ),
    )

    with pytest.raises(VerificationError, match="Cohort invariance failed") as exc_info:
        run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert "<10" in str(exc_info.value)


def test_f6_three_cohort_copies_agree(tmp_path: Path) -> None:
    """F6: All three cohort logic copies (normalize, verify, API query) return the same count."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients = [_patient(f"P{i:03d}", birthdate="1980-01-01") for i in range(1, 13)]
    patients[11] = _patient("P012", birthdate="2002-06-01")  # age 17 -> excluded
    conditions = [_condition(f"P{i:03d}", start="2019-01-01") for i in range(1, 13)]
    medications = [_medication(f"P{i:03d}", start="2020-01-01T08:00:00Z") for i in range(1, 13)]
    observations = [_observation(f"P{i:03d}", obs_date="2020-02-01T09:00:00Z") for i in range(1, 13)]
    observations[10] = _observation("P011", obs_date="2020-01-01T23:00:00Z")  # same-day -> excluded

    _write_all(data_dir, patients, conditions, medications, observations)
    summary = run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)

    with TestClient(create_app(out_dir / "clean.duckdb")) as client:
        api_count = client.get("/query/research-question").json()["result"]["patient_count"]

    norm_count = summary.cohort_funnel.step4_hba1c_gt_5_7_after_first_metformin
    verify_count = summary.clean_cohort_funnel.step4_hba1c_gt_5_7_after_first_metformin
    assert norm_count == verify_count == api_count == 10


def test_cli_run_latin1_csv_exits_1_and_preserves_existing_db(tmp_path: Path) -> None:
    """CLI run catches UnicodeDecodeError on latin-1 CSV, prints plain message, and leaves clean.duckdb intact."""
    from typer.testing import CliRunner
    from clinical.cli import app

    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    out_dir.mkdir()

    existing_db = out_dir / "clean.duckdb"
    sentinel_bytes = b"EXISTING_CLEAN_DUCKDB_SENTINEL"
    existing_db.write_bytes(sentinel_bytes)

    p1 = _patient("P001")
    p1["FIRST"] = "Jos\xe9"
    _write_all(data_dir, [p1], [], [], [])
    # Re-encode patients.csv as latin-1 with non-UTF-8 byte
    patients_csv = data_dir / "patients.csv"
    patients_csv.write_bytes(patients_csv.read_text(encoding="utf-8").encode("latin-1"))

    runner = CliRunner()
    result = runner.invoke(app, ["run", "--data", str(data_dir), "--out", str(out_dir)])

    assert result.exit_code == 1
    assert "Could not read the input CSVs. Check UTF-8 encoding and consistent line endings." in result.output
    assert "Jos" not in result.output
    assert "UnicodeDecodeError" not in result.output
    assert existing_db.read_bytes() == sentinel_bytes


def test_cli_run_mixed_line_endings_exits_1_and_preserves_existing_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI run catches duckdb.Error on mixed CRLF/LF CSV, prints plain message, and leaves clean.duckdb intact."""
    from typer.testing import CliRunner
    import clinical.cli as cli_mod

    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    out_dir.mkdir()

    existing_db = out_dir / "clean.duckdb"
    sentinel_bytes = b"EXISTING_CLEAN_DUCKDB_SENTINEL"
    existing_db.write_bytes(sentinel_bytes)

    _write_all(data_dir, [_patient("P001"), _patient("P002")], [], [], [])
    patients_csv = data_dir / "patients.csv"
    lines = patients_csv.read_text(encoding="utf-8").splitlines()
    mixed = lines[0] + "\r\n" + lines[1] + "\n"
    patients_csv.write_bytes(mixed.encode("utf-8"))

    def _raise_duckdb_error(*args: object, **kwargs: object) -> object:
        raise duckdb.InvalidInputException("Mixed line endings in broken_row")

    monkeypatch.setattr(cli_mod, "run_pipeline", _raise_duckdb_error)

    runner = CliRunner()
    result = runner.invoke(cli_mod.app, ["run", "--data", str(data_dir), "--out", str(out_dir)])

    assert result.exit_code == 1
    assert "Could not read the input CSVs. Check UTF-8 encoding and consistent line endings." in result.output
    assert "broken_row" not in result.output
    assert "InvalidInputException" not in result.output
    assert existing_db.read_bytes() == sentinel_bytes


def test_code_desc_mismatch_appears_in_catalog_and_not_lisinopril(tmp_path: Path) -> None:
    """10+ patients with code 314076 and Atorvastatin description expose atorvastatin in /catalog."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients = [_patient(f"P{i:03d}", birthdate="1965-01-01") for i in range(1, 12)]
    conditions = [_condition(f"P{i:03d}", code="53741008", start="2018-01-01") for i in range(1, 12)]
    medications = []
    for i in range(1, 12):
        m = _medication(f"P{i:03d}", code="314076", start="2019-01-01T08:00:00Z")
        m["DESCRIPTION"] = "Atorvastatin 10 MG Oral Tablet"
        medications.append(m)
    observations = [_observation(f"P{i:03d}", obs_date="2020-01-01T08:00:00Z", value="6.5") for i in range(1, 12)]

    _write_all(data_dir, patients, conditions, medications, observations)
    run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)

    with TestClient(create_app(out_dir / "clean.duckdb")) as client:
        cat = client.get("/catalog").json()
        assert "atorvastatin" in cat["drugs"]
        assert "lisinopril" not in cat["drugs"]


def test_q1_drug_after_first_diagnosis_and_age_at_as_of_invariant(tmp_path: Path) -> None:
    """Q1-style query: drug_after_first_diagnosis=True and age_basis='as_of' match exact count across shift/no-shift."""
    data_dir = tmp_path / "data"
    out_shifted = tmp_path / "out_shifted"
    out_unshifted = tmp_path / "out_unshifted"
    data_dir.mkdir()

    # AS_OF is 2026-12-28. 1971-12-28 is age 55; 1971-12-29 is age 54; 1972-02-29 (leap year) is age 54.
    patients = []
    conditions = []
    medications = []
    observations = []

    for i in range(1, 13):
        pid = f"P{i:03d}"
        bd = "1971-12-28" if i <= 10 else ("1971-12-29" if i == 11 else "1960-02-29")
        patients.append(_patient(pid, birthdate=bd))
        c = _condition(pid, code="53741008", start="2019-06-01")
        c["DESCRIPTION"] = "Coronary arteriosclerosis"
        conditions.append(c)

        # P012 gets drug BEFORE diagnosis (2019-05-01), so excluded by drug_after_first_diagnosis
        med_start = "2019-05-01T08:00:00Z" if i == 12 else "2020-01-01T08:00:00Z"
        m = _medication(pid, code="314076", start=med_start)
        m["DESCRIPTION"] = "Atorvastatin 10 MG Oral Tablet"
        medications.append(m)

        o = _observation(pid, code="2093-3", obs_date="2020-06-01T08:00:00Z", value="190", units="mg/dL")
        o["DESCRIPTION"] = "Cholesterol"
        observations.append(o)

    _write_all(data_dir, patients, conditions, medications, observations)
    run_pipeline(data_dir=data_dir, out_dir=out_shifted, as_of_date=AS_OF, shift_dates=True)
    run_pipeline(data_dir=data_dir, out_dir=out_unshifted, as_of_date=AS_OF, shift_dates=False)

    # Check age_at_as_of column invariance including leap-year patient P012
    con_s = duckdb.connect(str(out_shifted / "clean.duckdb"), read_only=True)
    con_u = duckdb.connect(str(out_unshifted / "clean.duckdb"), read_only=True)
    try:
        ages_s = sorted(r[0] for r in con_s.execute("SELECT age_at_as_of FROM patients").fetchall())
        ages_u = sorted(r[0] for r in con_u.execute("SELECT age_at_as_of FROM patients").fetchall())
        assert ages_s == ages_u
        assert ages_s == [54] + [55] * 10 + [66]
    finally:
        con_s.close()
        con_u.close()

    payload = {
        "diagnosis_code": "53741008",
        "drug_ingredient": "atorvastatin",
        "drug_after_first_diagnosis": True,
        "min_age": 55,
        "age_basis": "as_of",
        "lab": {
            "code": "2093-3",
            "operator": ">=",
            "value": 190.0,
            "unit": "mg/dL",
            "drug_anchor": "first",
        },
    }
    with TestClient(create_app(out_shifted / "clean.duckdb")) as cs, TestClient(
        create_app(out_unshifted / "clean.duckdb")
    ) as cu:
        rs = cs.post("/query/count", json=payload)
        ru = cu.post("/query/count", json=payload)
        assert rs.status_code == 200
        assert ru.status_code == 200
        assert rs.json() == ru.json() == {"suppressed": False, "patient_count": 10, "reason": None}


def test_q2_multi_diagnosis_any_and_90d_window_after_any_drug(tmp_path: Path) -> None:
    """Q2-style query: diagnosis_codes ANY + drug_anchor='any' + max_days_after_drug=90 includes day 90 and excludes day 91."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients = [_patient(f"P{i:03d}", birthdate="1980-01-01") for i in range(1, 13)]
    conditions = []
    medications = []
    observations = []

    for i in range(1, 13):
        pid = f"P{i:03d}"
        # Alternate between 709044004 and 431855005
        cond_code = "709044004" if i % 2 == 1 else "431855005"
        c = _condition(pid, code=cond_code, start="2019-01-01")
        c["DESCRIPTION"] = "CKD"
        conditions.append(c)

        # First furosemide at 2020-01-01; P011 gets a second furosemide at 2021-01-01 (tests drug_anchor='any')
        m1 = _medication(pid, code="197884", start="2020-01-01T08:00:00Z")
        m1["DESCRIPTION"] = "Furosemide 40 MG Oral Tablet"
        medications.append(m1)
        if i == 11:
            m2 = _medication(pid, code="197884", start="2021-01-01T08:00:00Z")
            m2["DESCRIPTION"] = "Furosemide 40 MG Oral Tablet"
            medications.append(m2)

        # 2020 is leap year: Jan 1 + 90 days = 2020-03-31; +91 days = 2020-04-01.
        # P012 gets obs at day 91 (excluded); P011 gets obs 10 days after 2nd drug (2021-01-11 -> included!).
        if i == 11:
            obs_dt = "2021-01-11T08:00:00Z"
        elif i == 12:
            obs_dt = "2020-04-01T08:00:00Z"
        elif i == 10:
            obs_dt = "2020-03-31T08:00:00Z"  # exactly day 90 -> included
        else:
            obs_dt = "2020-02-01T08:00:00Z"
        o = _observation(pid, code="2160-0", obs_date=obs_dt, value="1.5", units="mg/dL")
        o["DESCRIPTION"] = "Creatinine"
        observations.append(o)

    _write_all(data_dir, patients, conditions, medications, observations)
    run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF, shift_dates=True)

    payload = {
        "diagnosis_codes": ["709044004", "431855005"],
        "diagnosis_match": "any",
        "drug_ingredient": "furosemide",
        "min_age": 18,
        "age_basis": "as_of",
        "lab": {
            "code": "2160-0",
            "operator": ">=",
            "value": 1.5,
            "unit": "mg/dL",
            "drug_anchor": "any",
            "max_days_after_drug": 90,
        },
    }
    with TestClient(create_app(out_dir / "clean.duckdb")) as client:
        resp = client.post("/query/count", json=payload)
        assert resp.status_code == 200
        # P001..P011 match (11 patients); P012 at day 91 excluded
        assert resp.json() == {"suppressed": False, "patient_count": 11, "reason": None}


def test_q3_alive_at_obs_invariant_under_date_shifting(tmp_path: Path) -> None:
    """Q3-style query: alive_at_obs=True excludes patients whose death_date < obs_date and is date-shift invariant."""
    data_dir = tmp_path / "data"
    out_shifted = tmp_path / "out_shifted"
    out_unshifted = tmp_path / "out_unshifted"
    data_dir.mkdir()

    patients = []
    conditions = []
    medications = []
    observations = []

    for i in range(1, 13):
        pid = f"P{i:03d}"
        # P011 died on obs_date (included: obs_date <= death_date); P012 died before obs_date (excluded)
        death = ""
        if i == 11:
            death = "2020-02-01"
        elif i == 12:
            death = "2020-01-15"
        p = _patient(pid, birthdate="1980-01-01")
        p["DEATHDATE"] = death
        patients.append(p)
        c = _condition(pid, code="91302008", start="2020-01-01")
        c["DESCRIPTION"] = "Sepsis"
        conditions.append(c)
        m = _medication(pid, code="211236", start="2020-01-02T08:00:00Z")
        m["DESCRIPTION"] = "Ceftriaxone 250 MG Injectable Solution"
        medications.append(m)
        o = _observation(pid, code="1988-5", obs_date="2020-02-01T08:00:00Z", value="50", units="mg/L")
        o["DESCRIPTION"] = "CRP"
        observations.append(o)

    _write_all(data_dir, patients, conditions, medications, observations)
    run_pipeline(data_dir=data_dir, out_dir=out_shifted, as_of_date=AS_OF, shift_dates=True)
    run_pipeline(data_dir=data_dir, out_dir=out_unshifted, as_of_date=AS_OF, shift_dates=False)

    payload = {
        "diagnosis_code": "91302008",
        "drug_ingredient": "ceftriaxone",
        "lab": {
            "code": "1988-5",
            "operator": ">=",
            "value": 50.0,
            "unit": "mg/L",
            "drug_anchor": "first",
            "alive_at_obs": True,
        },
    }
    with TestClient(create_app(out_shifted / "clean.duckdb")) as cs, TestClient(
        create_app(out_unshifted / "clean.duckdb")
    ) as cu:
        rs = cs.post("/query/count", json=payload)
        ru = cu.post("/query/count", json=payload)
        assert rs.status_code == 200
        assert ru.status_code == 200
        assert rs.json() == ru.json() == {"suppressed": False, "patient_count": 11, "reason": None}


def test_pii_checks_do_not_false_positive_and_catch_substrings(tmp_path: Path) -> None:
    """Task 2: No false positives on ID='2026', LAST='Text'/'Metformin', CITY='Diabetes', MAIDEN='Numeric';
    catch FIRST+LAST and ADDRESS substrings in data-derived text columns; skip fixed system columns."""
    from clinical.verify import (
        VerificationError,
        _populate_raw_pii_temp_table,
        run_binary_byte_scan,
        run_sql_pii_scan,
    )

    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients = []
    conditions = []
    medications = []
    observations = []

    specs = [
        ("2026", "Alice", "Text", "Diabetes", "Numeric"),
        ("2027", "Bob", "Metformin", "Diabetes", "Numeric"),
    ] + [(f"P{i:03d}", f"First{i}", f"Last{i}", "Boston", f"Maiden{i}") for i in range(3, 13)]

    for pid, first, last, city, maiden in specs:
        p = _patient(pid, birthdate="1980-01-01")
        p.update(
            {
                "FIRST": first,
                "LAST": last,
                "CITY": city,
                "MAIDEN": maiden,
                "SSN": f"999-{pid[-4:].zfill(4)}",
                "ADDRESS": f"{pid} Maple Lane",
            }
        )
        patients.append(p)
        conditions.append(_condition(pid, start="2020-01-01"))
        medications.append(_medication(pid, start="2020-01-01T08:00:00Z"))
        observations.append(_observation(pid, obs_date="2020-02-01T09:00:00Z", value="6.5", obs_type="numeric"))
        observations.append(
            _observation(pid, obs_date="2020-02-02T09:00:00Z", code="9999-9", value="normal", units="", obs_type="text")
        )

    _write_all(data_dir, patients, conditions, medications, observations)
    summary = run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok
    assert summary.pii_scan.sql_hits == 0
    assert summary.pii_scan.report_hits == 0
    assert summary.pii_scan.binary_sample_hits == 0

    # Purely numeric byte needle must never match in binary scan; non-numeric must match.
    assert run_binary_byte_scan(out_dir / "clean.duckdb", [("Id", b"2026")]) == 0
    with pytest.raises(VerificationError, match="Binary byte scan"):
        run_binary_byte_scan(out_dir / "clean.duckdb", [("Id", b"Diabetes")])

    # Substring check on data-derived text columns catches FIRST+LAST and ADDRESS,
    # while fixed system columns (type, drug_norm_tier, audit, run_metadata) are never scanned.
    con = duckdb.connect(":memory:")
    try:
        con.execute("CREATE SCHEMA clean_out")
        con.execute("CREATE TABLE raw_patients (\"Id\" VARCHAR, \"SSN\" VARCHAR, \"DRIVERS\" VARCHAR, \"PASSPORT\" VARCHAR, \"PREFIX\" VARCHAR, \"FIRST\" VARCHAR, \"LAST\" VARCHAR, \"SUFFIX\" VARCHAR, \"MAIDEN\" VARCHAR, \"ADDRESS\" VARCHAR, \"BIRTHPLACE\" VARCHAR, \"ZIP\" VARCHAR, \"CITY\" VARCHAR)")
        con.execute("CREATE TABLE raw_conditions (\"ENCOUNTER\" VARCHAR)")
        con.execute("CREATE TABLE raw_medications (\"ENCOUNTER\" VARCHAR, \"PAYER\" VARCHAR)")
        con.execute("CREATE TABLE raw_observations (\"ENCOUNTER\" VARCHAR)")
        con.execute("INSERT INTO raw_patients VALUES ('P_SUB_1', '999-11-2222', '', '', '', 'Alice', 'Text', '', 'Numeric', '742 Evergreen Terrace', '', '', 'Diabetes')")

        con.execute("CREATE TABLE clean_out.patients (patient_token VARCHAR, ssn_token VARCHAR, drivers_token VARCHAR, passport_token VARCHAR, name_token VARCHAR, address_token VARCHAR)")
        con.execute("CREATE TABLE clean_out.conditions (patient_token VARCHAR, encounter_token VARCHAR, code VARCHAR, description VARCHAR)")
        con.execute("CREATE TABLE clean_out.medications (patient_token VARCHAR, encounter_token VARCHAR, payer_token VARCHAR, code VARCHAR, generic_name VARCHAR, generic_ingredients VARCHAR[], drug_norm_tier VARCHAR)")
        con.execute("CREATE TABLE clean_out.observations (patient_token VARCHAR, encounter_token VARCHAR, code VARCHAR, description VARCHAR, type VARCHAR, canonical_unit VARCHAR, unit_norm_rule VARCHAR)")
        con.execute("CREATE TABLE clean_out.audit (reason VARCHAR)")
        con.execute("CREATE TABLE clean_out.run_metadata (key VARCHAR, value VARCHAR)")

        # Fixed system columns containing PII-like values must NOT trigger hits.
        con.execute("INSERT INTO clean_out.observations VALUES ('tok1', 'enc1', '4548-4', 'HbA1c', 'Alice Text', '%', '742 Evergreen Terrace')")
        con.execute("INSERT INTO clean_out.medications VALUES ('tok1', 'enc1', 'pay1', '860975', 'metformin', ['metformin'], 'Alice Text')")
        con.execute("INSERT INTO clean_out.audit VALUES ('Patient Alice Text at 742 Evergreen Terrace')")
        con.execute("INSERT INTO clean_out.run_metadata VALUES ('note', 'Alice Text 742 Evergreen Terrace')")

        _populate_raw_pii_temp_table(con)
        assert run_sql_pii_scan(con) == 0

        # Substring leak in conditions.description (data-derived text) MUST be caught.
        con.execute("INSERT INTO clean_out.conditions VALUES ('tok1', 'enc1', '44054006', 'History for Alice Text noted')")
        with pytest.raises(VerificationError, match="SQL PII scan"):
            run_sql_pii_scan(con)

        # Substring ADDRESS leak in observations.description MUST be caught.
        con.execute("DELETE FROM clean_out.conditions")
        con.execute("INSERT INTO clean_out.observations VALUES ('tok1', 'enc1', '4548-4', 'Seen near 742 Evergreen Terrace today', 'numeric', '%', NULL)")
        with pytest.raises(VerificationError, match="SQL PII scan"):
            run_sql_pii_scan(con)
    finally:
        con.close()


def test_stop_free_text_reaching_clean_db(tmp_path: Path) -> None:
    """Task 3: Planted name in DESCRIPTION, UNITS, VALUE, and CODE appears nowhere in clean.duckdb or report;
    non-numeric canonical_unit is NULL; rare non-lexicon drug -> unknown; invalid CODE quarantined;
    value_text kept only for (code, value) held by 10+ patients."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients = [_patient(f"P{i:03d}", birthdate="1980-01-01") for i in range(1, 13)]
    patients[0]["FIRST"] = "Planted"
    patients[0]["LAST"] = "FreeTextPerson"

    conditions = [_condition(f"P{i:03d}", start="2020-01-01") for i in range(1, 13)]
    # Planted name in conditions.DESCRIPTION (1 patient)
    conditions.append(
        _condition("P001", start="2020-02-01", code="99990001")
        | {"DESCRIPTION": "Note for Planted FreeTextPerson"}
    )
    # Planted name in conditions.CODE (invalid code chars/spaces -> quarantined)
    conditions.append(_condition("P001", start="2020-02-02", code="Planted FreeTextPerson"))

    medications = [_medication(f"P{i:03d}", start="2020-01-01T08:00:00Z") for i in range(1, 13)]
    # Planted name in medications.DESCRIPTION (1 patient, unseen code, non-lexicon ingredient)
    medications.append(
        _medication(
            "P001",
            start="2020-02-01T08:00:00Z",
            code="9999001",
            description="500 MG Planted FreeTextPerson Oral Tablet",
        )
    )
    # Planted name in medications.CODE (invalid code -> quarantined)
    medications.append(
        _medication(
            "P001",
            start="2020-02-02T08:00:00Z",
            code="Planted FreeTextPerson",
            description="24 HR Metformin hydrochloride 500 MG",
        )
    )
    # Non-lexicon drug held by 10+ patients -> kept
    for i in range(1, 12):
        medications.append(
            _medication(
                f"P{i:03d}",
                start="2020-03-01T08:00:00Z",
                code="9999002",
                description="10 MG CommonNovelDrug Oral Tablet",
            )
        )

    observations = [_observation(f"P{i:03d}", obs_date="2020-02-01T09:00:00Z") for i in range(1, 13)]
    # Text observation held by 12 patients -> value_text kept, canonical_unit MUST be NULL
    for i in range(1, 13):
        observations.append(
            _observation(
                f"P{i:03d}",
                obs_date="2020-02-03T09:00:00Z",
                code="9999-9",
                value="Negative",
                units="score",
                obs_type="text",
            )
        )
    # Planted name in observations.DESCRIPTION, UNITS, and VALUE (1 patient)
    observations.append(
        _observation(
            "P001",
            obs_date="2020-02-04T09:00:00Z",
            code="8888-8",
            value="Planted FreeTextPerson",
            units="Planted FreeTextPerson",
            obs_type="text",
        )
        | {"DESCRIPTION": "Planted FreeTextPerson"}
    )
    # Planted name in observations.CODE (invalid code -> quarantined)
    observations.append(
        _observation(
            "P001",
            obs_date="2020-02-05T09:00:00Z",
            code="Planted FreeTextPerson",
            value="6.5",
            units="%",
            obs_type="numeric",
        )
    )

    _write_all(data_dir, patients, conditions, medications, observations)
    summary = run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok

    clean_bytes = (out_dir / "clean.duckdb").read_bytes()
    assert b"Planted" not in clean_bytes
    assert b"FreeTextPerson" not in clean_bytes
    assert b"Planted FreeTextPerson" not in clean_bytes

    report_text = (out_dir / "run_report.md").read_text(encoding="utf-8")
    assert "Planted" not in report_text
    assert "FreeTextPerson" not in report_text

    con = duckdb.connect(str(out_dir / "clean.duckdb"), read_only=True)
    try:
        # Non-numeric canonical_unit is NULL
        non_num_units = con.execute(
            "SELECT DISTINCT canonical_unit FROM observations WHERE NOT is_numeric"
        ).fetchall()
        assert non_num_units == [(None,)]

        # value_text kept for >=10 patients, NULL for <10 patients
        kept_text = con.execute(
            "SELECT DISTINCT value_text FROM observations WHERE code = '9999-9'"
        ).fetchall()
        assert kept_text == [("Negative",)]
        rare_text = con.execute(
            "SELECT value_text FROM observations WHERE code = '8888-8'"
        ).fetchall()
        assert rare_text == [(None,)]

        # Rare non-lexicon drug -> unknown; common (>=10) non-lexicon drug -> kept
        rare_med = con.execute(
            "SELECT generic_name, generic_ingredients, drug_norm_tier FROM medications WHERE code = '9999001'"
        ).fetchall()
        assert rare_med == [("unknown", [], "unknown")]
        common_med = con.execute(
            "SELECT DISTINCT generic_name FROM medications WHERE code = '9999002'"
        ).fetchall()
        assert common_med == [("commonnoveldrug",)]
    finally:
        con.close()


def test_audit_counts_1_to_9_masked_and_no_globulin_min_max(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Task 6: Audit counts 1-9 masked in API, CLI, and report; Globulin min/max removed;
    default secret at ./.arca_secret outside out_dir and gitignored."""
    import json

    monkeypatch.delenv("CLINICAL_HMAC_SECRET", raising=False)
    monkeypatch.chdir(tmp_path)

    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients = [_patient(f"P{i:03d}", birthdate="1980-01-01") for i in range(1, 13)]
    conditions = [_condition(f"P{i:03d}", start="2020-01-01") for i in range(1, 13)]
    # 3 invalid dates -> count=3 (must be masked as "<10")
    for i in range(1, 4):
        conditions.append(_condition(f"P{i:03d}", start="2025-02-30"))
    medications = [_medication(f"P{i:03d}", start="2020-01-01T08:00:00Z") for i in range(1, 13)]
    # 10 mmol/mol HbA1c observations -> count=10 (must stay 10) + 2 Globulin observations
    observations = [
        _observation(f"P{i:03d}", obs_date="2020-02-01T09:00:00Z", value="48", units="mmol/mol")
        for i in range(1, 11)
    ] + [
        _observation("P001", obs_date="2020-02-02T09:00:00Z", code="10834-0", value="28", units="g/L"),
        _observation("P002", obs_date="2020-02-02T09:00:00Z", code="10834-0", value="32", units="g/L"),
    ]
    _write_all(data_dir, patients, conditions, medications, observations)

    res = runner.invoke(
        cli_app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert res.exit_code == 0, res.output

    # Default secret at ./.arca_secret outside output folder
    assert (tmp_path / ".arca_secret").is_file()
    assert not (out_dir / ".arca_secret").exists()
    assert not (out_dir / ".hmac_secret").exists()

    cli_payload = json.loads(res.output)
    cli_audit = {
        (r["source_file"], r["rule_code"]): r["count"]
        for r in cli_payload["audit_summary"]
    }
    assert cli_audit[("conditions.csv", "V4_INVALID_DATE")] == "<10"
    assert cli_audit[("observations.csv", "U1_HBA1C_CONVERTED")] == 10
    assert "before_min" not in cli_payload["globulin_stats"]
    assert "after_max" not in cli_payload["globulin_stats"]

    report_text = (out_dir / "run_report.md").read_text(encoding="utf-8")
    assert "| `conditions.csv` | `V4_INVALID_DATE` | `QUARANTINE` | <10 |" in report_text
    assert "| `observations.csv` | `U1_HBA1C_CONVERTED` | `NORMALIZED` | 10 |" in report_text
    assert "Min Value" not in report_text
    assert "Max Value" not in report_text

    with TestClient(create_app(out_dir / "clean.duckdb")) as client:
        api_audit = client.get("/audit/summary").json()
        by_rule = {
            (r["source_file"], r["rule_code"]): r["count"]
            for r in api_audit["summary"]
        }
        assert by_rule[("conditions.csv", "V4_INVALID_DATE")] == "<10"
        assert by_rule[("observations.csv", "U1_HBA1C_CONVERTED")] == 10

    repo_root = Path(__file__).resolve().parent.parent
    gitignore_lines = (repo_root / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".arca_secret" in [line.strip() for line in gitignore_lines]







