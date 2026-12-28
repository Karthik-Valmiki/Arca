"""Phase 2 unit and integration tests for S3 normalization, cohort funnel, and run_report.md."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import duckdb
import pytest

from clinical.config import (
    ACTION_DUPLICATE_REMOVED,
    ACTION_FLAG_KEPT,
    ACTION_FLAG_NULLIFIED,
    ACTION_NORMALIZED,
    ACTION_QUARANTINE,
    CONDITIONS_SPEC,
    MEDICATIONS_SPEC,
    OBSERVATIONS_SPEC,
    PATIENTS_SPEC,
    RULE_N2_EXACT_DUPLICATE,
    RULE_N3_SEMANTIC_DUPLICATE,
    RULE_N_DRUG_CODE_DESC_MISMATCH,
    RULE_N_DRUG_REGEX_FALLBACK,
    RULE_N_DRUG_UNKNOWN,
    RULE_U1_HBA1C_BAD_UNIT,
    RULE_U1_HBA1C_CONVERTED,
    RULE_U1_HBA1C_OUT_OF_RANGE,
    RULE_U2_LIVER_BAD_UNIT,
    RULE_U2_UNIT_RELABELED,
    RULE_U3_GLOBULIN_BAD_UNIT,
    RULE_U3_GLOBULIN_CONVERTED,
    RULE_U3_GLOBULIN_RELABELED,
    RULE_U4_EGFR_BAD_UNIT,
    RULE_U4_EGFR_RELABELED,
    RULE_U5_MISSING_UNIT,
    RULE_U5_NON_MODAL_UNIT,
    RULE_V6_STOP,
    RULE_V7A_POST_DEATH_START,
    RULE_V7B_POST_DEATH_STOP,
    RULE_V10_INVALID_OBS_TYPE,
)
from clinical.drugs import TIER1_RXNORM, TIER2_REGEX, TIER_UNKNOWN, normalize_drug_pair
from clinical.pipeline import run_pipeline, run_staging_only as run_phase1

AS_OF = date(2026, 12, 28)


def _patient(
    pid: str,
    birthdate: str = "1980-01-01",
    deathdate: str = "",
    first: str = "TestFirstName",
    last: str = "TestLastName",
) -> dict[str, str]:
    row = {col: "" for col in PATIENTS_SPEC.required_columns}
    row.update(
        {
            "Id": pid,
            "BIRTHDATE": birthdate,
            "DEATHDATE": deathdate,
            "SSN": "999-00-0001",
            "FIRST": first,
            "LAST": last,
            "GENDER": "F",
        }
    )
    return row


def _condition(
    pid: str,
    start: str = "2020-01-01",
    stop: str = "",
    code: str = "44054006",
    encounter: str = "E1",
) -> dict[str, str]:
    return {
        "START": start,
        "STOP": stop,
        "PATIENT": pid,
        "ENCOUNTER": encounter,
        "CODE": code,
        "DESCRIPTION": "Diabetes",
    }


def _medication(
    pid: str,
    start: str = "2020-01-01T10:00:00Z",
    stop: str = "",
    code: str = "860975",
    description: str = "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet",
    encounter: str = "E1",
) -> dict[str, str]:
    return {
        "START": start,
        "STOP": stop,
        "PATIENT": pid,
        "PAYER": "PAY1",
        "ENCOUNTER": encounter,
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
    obs_date: str = "2020-01-02T23:59:59Z",
    code: str = "4548-4",
    value: str = "6.5",
    units: str = "%",
    obs_type: str = "numeric",
    encounter: str = "E1",
) -> dict[str, str]:
    return {
        "DATE": obs_date,
        "PATIENT": pid,
        "ENCOUNTER": encounter,
        "CODE": code,
        "DESCRIPTION": "Lab",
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


def test_n1_n2_n3_and_n2_before_u5(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    # Two exact duplicate patients (lowest source_row_num = 2 kept, row 3 removed).
    patients = [
        _patient("PAT_ZETA_001", birthdate="1980-01-01", first="SecretAlice", last="SecretSmith"),
        _patient("PAT_ZETA_001", birthdate="1980-01-01", first="SecretAlice", last="SecretSmith"),
    ]
    # Semantic duplicate condition (different ENCOUNTER, same PATIENT, CODE, START, STOP).
    conditions = [
        _condition("PAT_ZETA_001", start="2020-01-01", stop="", encounter="E1"),
        _condition("PAT_ZETA_001", start="2020-01-01", stop="", encounter="E2"),
    ]
    medications = [_medication("PAT_ZETA_001")]

    # N2 before U5 test:
    # Code '9999-1' has 5 exact duplicate rows with minority unit 'mg/dL' (deduped to 1 row by N2)
    # and 2 distinct rows (different VALUE) with unit 'mmol/L'.
    # Post-N2, 'mmol/L' has count 2 > 'mg/dL' count 1, so 'mmol/L' MUST be modal!
    # Also test N1 literal date slicing across UTC/offset timestamps.
    observations = [
        _observation("PAT_ZETA_001", obs_date="2020-01-01T23:59:59Z", code="9999-1", value="10", units="mg/dL", encounter="E1"),
        _observation("PAT_ZETA_001", obs_date="2020-01-01T23:59:59Z", code="9999-1", value="10", units="mg/dL", encounter="E1"),
        _observation("PAT_ZETA_001", obs_date="2020-01-01T23:59:59Z", code="9999-1", value="10", units="mg/dL", encounter="E1"),
        _observation("PAT_ZETA_001", obs_date="2020-01-01T23:59:59Z", code="9999-1", value="10", units="mg/dL", encounter="E1"),
        _observation("PAT_ZETA_001", obs_date="2020-01-01T23:59:59Z", code="9999-1", value="10", units="mg/dL", encounter="E1"),
        _observation("PAT_ZETA_001", obs_date="2020-01-02T23:59:59-05:00", code="9999-1", value="5.1", units="mmol/L", encounter="E2"),
        _observation("PAT_ZETA_001", obs_date="2020-01-03T01:00:00+05:30", code="9999-1", value="5.2", units="mmol/L", encounter="E3"),
    ]
    _write_all(data_dir, patients, conditions, medications, observations)

    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok

    by_file = {f.source_file: f for f in summary.files}
    assert by_file["patients.csv"].duplicates_removed_s3 == 1
    assert by_file["patients.csv"].norm_rows == 1
    assert by_file["conditions.csv"].duplicates_removed_s3 == 0
    assert by_file["conditions.csv"].norm_rows == 2
    assert by_file["observations.csv"].duplicates_removed_s3 == 4
    assert by_file["observations.csv"].quarantined_s3 == 1  # remaining 1 'mg/dL' non-modal
    assert by_file["observations.csv"].norm_rows == 2

    con = duckdb.connect(str(out_dir / "staging.duckdb"), read_only=True)
    try:
        # N2 kept lowest source_row_num=2 for patient
        assert con.execute("SELECT source_row_num FROM norm_patients").fetchall() == [(2,)]
        # N1 literal calendar dates
        obs_dates = con.execute(
            "SELECT source_row_num, obs_date, canonical_unit FROM norm_observations ORDER BY source_row_num"
        ).fetchall()
        assert obs_dates == [
            (7, date(2020, 1, 2), "mmol/L"),
            (8, date(2020, 1, 3), "mmol/L"),
        ]
        # Audit uniqueness and rules
        total_audit, distinct_audit = con.execute(
            "SELECT COUNT(*), COUNT(DISTINCT audit_id) FROM audit"
        ).fetchone()
        assert total_audit == distinct_audit

        n2_pat = con.execute(
            "SELECT source_row_num, action FROM audit WHERE source_file = 'patients.csv' AND rule_code = ?",
            [RULE_N2_EXACT_DUPLICATE],
        ).fetchall()
        assert n2_pat == [(3, ACTION_DUPLICATE_REMOVED)]

        n3_cond = con.execute(
            "SELECT source_row_num, action FROM audit WHERE source_file = 'conditions.csv' AND rule_code = ?",
            [RULE_N3_SEMANTIC_DUPLICATE],
        ).fetchall()
        assert n3_cond == [(3, ACTION_FLAG_KEPT)]

        u5_obs = con.execute(
            "SELECT source_row_num, action FROM audit WHERE source_file = 'observations.csv' AND rule_code = ?",
            [RULE_U5_NON_MODAL_UNIT],
        ).fetchall()
        assert u5_obs == [(2, ACTION_QUARANTINE)]
    finally:
        con.close()

    # Verify run_report.md exists after full pipeline run and contains zero synthetic PII
    out_full = tmp_path / "out_full"
    full_summary = run_pipeline(data_dir=data_dir, out_dir=out_full, as_of_date=AS_OF)
    assert full_summary.all_accounting_ok
    report_text = (out_full / "run_report.md").read_text(encoding="utf-8")
    for pii in ("PAT_ZETA_001", "SecretAlice", "SecretSmith", "999-00-0001"):
        assert pii not in report_text


def test_drug_normalizer_tier1_tier2_and_unknown(tmp_path: Path) -> None:
    # Unit checks on drugs.py
    t1 = normalize_drug_pair("860975", "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet")
    assert t1.drug_norm_tier == TIER1_RXNORM
    assert t1.generic_ingredients == ["metformin"]
    assert t1.generic_name == "metformin"

    t2 = normalize_drug_pair(
        "9999991",
        "NDA099999 24 HR Metformin hydrochloride 500 MG / Sitagliptin phosphate 50 MG Extended Release Oral Tablet [Janumet XR]",
    )
    assert t2.drug_norm_tier == TIER2_REGEX
    assert t2.audit_rule_code == RULE_N_DRUG_REGEX_FALLBACK
    assert t2.generic_ingredients == ["metformin", "sitagliptin"]
    assert t2.generic_name == "metformin + sitagliptin"

    unk = normalize_drug_pair("9999992", "500 MG Oral Tablet [MysteryBrand]")
    assert unk.drug_norm_tier == TIER_UNKNOWN
    assert unk.audit_rule_code == RULE_N_DRUG_UNKNOWN
    assert unk.generic_name == "unknown"
    assert unk.generic_ingredients == []

    # End-to-end medication normalization via pipeline
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    _write_all(
        data_dir,
        patients=[_patient("P1")],
        conditions=[_condition("P1")],
        medications=[
            _medication("P1", code="860975", description="24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"),
            _medication("P1", code="9999991", description="Metformin HCl 500 MG / Glipizide 5 MG Oral Tablet [Glucovance]"),
            _medication("P1", code="9999992", description="100 MG Oral Tablet [EmptyBrand]"),
        ],
        observations=[_observation("P1")],
    )
    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok
    assert summary.drug_summary.tier1_rows == 1
    assert summary.drug_summary.tier2_rows == 1
    assert summary.drug_summary.unknown_rows == 1

    con = duckdb.connect(str(out_dir / "staging.duckdb"), read_only=True)
    try:
        rows = con.execute(
            "SELECT source_row_num, generic_name, generic_ingredients, drug_norm_tier FROM norm_medications ORDER BY source_row_num"
        ).fetchall()
        assert rows[0] == (2, "metformin", ["metformin"], TIER1_RXNORM)
        assert rows[1] == (3, "glipizide + metformin", ["glipizide", "metformin"], TIER2_REGEX)
        assert rows[2] == (4, "unknown", [], TIER_UNKNOWN)

        audits = con.execute(
            "SELECT source_row_num, rule_code, action FROM audit WHERE source_file = 'medications.csv' ORDER BY source_row_num"
        ).fetchall()
        assert audits == [
            (3, RULE_N_DRUG_REGEX_FALLBACK, ACTION_FLAG_KEPT),
            (4, RULE_N_DRUG_UNKNOWN, ACTION_FLAG_KEPT),
        ]
    finally:
        con.close()


def test_unit_normalization_u1_through_u5(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    observations = [
        # U1 (4548-4)
        _observation("P1", obs_date="2020-01-02T00:00:00Z", code="4548-4", value="6.5", units="%"),
        _observation("P1", obs_date="2020-01-03T00:00:00Z", code="4548-4", value="48", units="mmol/mol"),
        _observation("P1", obs_date="2020-01-04T00:00:00Z", code="4548-4", value="120", units="mg/dL"),
        _observation("P1", obs_date="2020-01-05T00:00:00Z", code="4548-4", value="6.0", units=""),
        _observation("P1", obs_date="2020-01-06T00:00:00Z", code="4548-4", value="normal", units="%", obs_type="text"),
        # U2 (liver enzymes)
        _observation("P1", obs_date="2020-01-07T00:00:00Z", code="6768-6", value="80", units="U/L"),
        _observation("P1", obs_date="2020-01-08T00:00:00Z", code="1742-6", value="35", units="[iU]/L"),
        _observation("P1", obs_date="2020-01-09T00:00:00Z", code="1920-8", value="30", units="mg/dL"),
        # U3 (10834-0 Globulin)
        _observation("P1", obs_date="2020-01-10T00:00:00Z", code="10834-0", value="28", units="g/L"),
        _observation("P1", obs_date="2020-01-11T00:00:00Z", code="10834-0", value="2.5", units="g/dL"),
        _observation("P1", obs_date="2020-01-12T00:00:00Z", code="10834-0", value="25", units="mg/L"),
        # U4 (33914-3 eGFR)
        _observation("P1", obs_date="2020-01-13T00:00:00Z", code="33914-3", value="75", units="mL/min/{1.73_m2}"),
        _observation("P1", obs_date="2020-01-14T00:00:00Z", code="33914-3", value="65", units="mL/min"),
        _observation("P1", obs_date="2020-01-15T00:00:00Z", code="33914-3", value="65", units="L/min"),
        # U5 tie-break alphabetical: 1 'aaa' vs 1 'bbb' -> 'aaa' wins, 'bbb' + blank quarantined
        _observation("P1", obs_date="2020-01-16T00:00:00Z", code="8888-1", value="1", units="aaa"),
        _observation("P1", obs_date="2020-01-17T00:00:00Z", code="8888-1", value="2", units="bbb"),
        _observation("P1", obs_date="2020-01-18T00:00:00Z", code="8888-1", value="3", units=""),
        # U5 purely unitless numeric code -> kept intact
        _observation("P1", obs_date="2020-01-19T00:00:00Z", code="8888-2", value="42", units=""),
        # Non-numeric observation -> kept intact
        _observation("P1", obs_date="2020-01-20T00:00:00Z", code="8888-3", value="Negative", units="", obs_type="text"),
    ]

    _write_all(
        data_dir,
        patients=[_patient("P1")],
        conditions=[_condition("P1")],
        medications=[_medication("P1")],
        observations=observations,
    )
    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok
    assert not hasattr(summary.globulin_stats, "before_min")
    assert not hasattr(summary.globulin_stats, "before_max")
    assert not hasattr(summary.globulin_stats, "after_min")
    assert not hasattr(summary.globulin_stats, "after_max")
    assert summary.globulin_stats.before_count == 3
    assert summary.globulin_stats.after_count == 2
    assert summary.globulin_stats.after_unit == "g/dL"

    con = duckdb.connect(str(out_dir / "staging.duckdb"), read_only=True)
    try:
        kept = con.execute(
            'SELECT source_row_num, "CODE", canonical_value, canonical_unit, unit_norm_rule, is_numeric '
            "FROM norm_observations ORDER BY source_row_num"
        ).fetchall()
        by_row = {r[0]: r for r in kept}
        assert set(by_row.keys()) == {2, 3, 7, 8, 10, 11, 13, 14, 16, 19, 20}
        assert by_row[3][2] == pytest.approx(0.09148 * 48 + 2.152)
        assert by_row[3][3] == "%"
        assert by_row[3][4] == RULE_U1_HBA1C_CONVERTED
        assert by_row[8][3] == "U/L"
        assert by_row[8][4] == RULE_U2_UNIT_RELABELED
        assert by_row[10][2] == pytest.approx(2.8)
        assert by_row[10][3] == "g/dL"
        assert by_row[10][4] == RULE_U3_GLOBULIN_CONVERTED
        assert by_row[11][2] == pytest.approx(2.5)
        assert by_row[11][3] == "g/dL"
        assert by_row[11][4] is None
        assert by_row[14][3] == "mL/min/{1.73_m2}"
        assert by_row[14][4] == RULE_U4_EGFR_RELABELED
        assert by_row[16][3] == "aaa"
        assert by_row[19][2] == pytest.approx(42.0)
        assert by_row[19][3] is None
        assert by_row[20][5] is False

        obs_audit = {
            (r[0], r[1], r[2])
            for r in con.execute(
                "SELECT source_row_num, rule_code, action FROM audit WHERE source_file = 'observations.csv'"
            ).fetchall()
        }
        assert (3, RULE_U1_HBA1C_CONVERTED, ACTION_NORMALIZED) in obs_audit
        assert (4, RULE_U1_HBA1C_BAD_UNIT, ACTION_QUARANTINE) in obs_audit
        assert (5, RULE_U1_HBA1C_BAD_UNIT, ACTION_QUARANTINE) in obs_audit
        assert (6, RULE_U1_HBA1C_BAD_UNIT, ACTION_QUARANTINE) in obs_audit
        assert (8, RULE_U2_UNIT_RELABELED, ACTION_NORMALIZED) in obs_audit
        assert (9, RULE_U2_LIVER_BAD_UNIT, ACTION_QUARANTINE) in obs_audit
        assert (10, RULE_U3_GLOBULIN_CONVERTED, ACTION_NORMALIZED) in obs_audit
        assert (12, RULE_U3_GLOBULIN_BAD_UNIT, ACTION_QUARANTINE) in obs_audit
        assert (14, RULE_U4_EGFR_RELABELED, ACTION_FLAG_KEPT) in obs_audit
        assert (15, RULE_U4_EGFR_BAD_UNIT, ACTION_QUARANTINE) in obs_audit
        assert (17, RULE_U5_NON_MODAL_UNIT, ACTION_QUARANTINE) in obs_audit
        assert (18, RULE_U5_MISSING_UNIT, ACTION_QUARANTINE) in obs_audit
    finally:
        con.close()


def test_globulin_u3_all_branches(tmp_path: Path) -> None:
    """F5: Globulin 10834-0 canonical unit is g/dL across all 4 branches."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    observations = [
        # Line 2: g/dL -> keep value 3.1 g/dL, no audit rule
        _observation("P1", obs_date="2020-01-10T00:00:00Z", code="10834-0", value="3.1", units="g/dL"),
        # Line 3: g/L and value < 10 -> keep 2.7, set g/dL, log U3_GLOBULIN_RELABELED
        _observation("P1", obs_date="2020-01-11T00:00:00Z", code="10834-0", value="2.7", units="g/L"),
        # Line 4: g/L and value >= 10 -> divide by 10 (2.5), set g/dL, log U3_GLOBULIN_CONVERTED
        _observation("P1", obs_date="2020-01-12T00:00:00Z", code="10834-0", value="25.0", units="g/L"),
        # Line 5: other unit -> quarantine U3_GLOBULIN_BAD_UNIT
        _observation("P1", obs_date="2020-01-13T00:00:00Z", code="10834-0", value="25.0", units="mg/L"),
        # Line 6: blank unit -> quarantine U3_GLOBULIN_BAD_UNIT
        _observation("P1", obs_date="2020-01-14T00:00:00Z", code="10834-0", value="2.7", units=""),
    ]
    _write_all(
        data_dir,
        patients=[_patient("P1")],
        conditions=[_condition("P1")],
        medications=[_medication("P1")],
        observations=observations,
    )
    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok
    assert summary.globulin_stats.after_unit == "g/dL"

    con = duckdb.connect(str(out_dir / "staging.duckdb"), read_only=True)
    try:
        rows = con.execute(
            "SELECT source_row_num, canonical_value, canonical_unit, unit_norm_rule "
            "FROM norm_observations ORDER BY source_row_num"
        ).fetchall()
        assert rows == [
            (2, pytest.approx(3.1), "g/dL", None),
            (3, pytest.approx(2.7), "g/dL", RULE_U3_GLOBULIN_RELABELED),
            (4, pytest.approx(2.5), "g/dL", RULE_U3_GLOBULIN_CONVERTED),
        ]

        obs_audit = {
            (r[0], r[1], r[2])
            for r in con.execute(
                "SELECT source_row_num, rule_code, action FROM audit WHERE source_file = 'observations.csv'"
            ).fetchall()
        }
        assert (3, RULE_U3_GLOBULIN_RELABELED, ACTION_FLAG_KEPT) in obs_audit
        assert (4, RULE_U3_GLOBULIN_CONVERTED, ACTION_NORMALIZED) in obs_audit
        assert (5, RULE_U3_GLOBULIN_BAD_UNIT, ACTION_QUARANTINE) in obs_audit
        assert (6, RULE_U3_GLOBULIN_BAD_UNIT, ACTION_QUARANTINE) in obs_audit
    finally:
        con.close()


def test_cohort_funnel_leap_year_strict_after_and_v7b_regression(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients = [
        # Born 2000-02-29: turns 18 on 2018-03-01 (still 17 on 2018-02-28!)
        _patient("P_LEAP_17", birthdate="2000-02-29"),
        _patient("P_LEAP_18", birthdate="2000-02-29"),
        # Same-day HbA1c excluded vs strictly after included
        _patient("P_SAMEDAY", birthdate="1980-01-01"),
        _patient("P_INCLUDED", birthdate="1980-01-01"),
        # Post-death V7 sensitivity & V7b regression test (STOP < START and STOP > DEATHDATE)
        _patient("P_DEAD_V7", birthdate="1970-01-01", deathdate="2020-01-01"),
    ]
    conditions = [
        _condition("P_LEAP_17"),
        _condition("P_LEAP_18"),
        _condition("P_SAMEDAY"),
        _condition("P_INCLUDED"),
        _condition("P_DEAD_V7"),
    ]
    medications = [
        _medication("P_LEAP_17", start="2018-02-28T10:00:00Z"),
        _medication("P_LEAP_18", start="2018-03-01T10:00:00Z"),
        _medication("P_SAMEDAY", start="2020-05-01T10:00:00Z"),
        _medication("P_INCLUDED", start="2020-05-01T10:00:00Z"),
        # V7b regression: STOP (2020-01-15) < START (2020-02-01), AND raw STOP > DEATHDATE (2020-01-01).
        # V6 must nullify STOP so V7b MUST NOT fire; V7a fires on START > DEATHDATE.
        _medication(
            "P_DEAD_V7",
            start="2020-02-01T10:00:00Z",
            stop="2020-01-15T10:00:00Z",
        ),
    ]
    observations = [
        _observation("P_LEAP_17", obs_date="2019-01-01T00:00:00Z", value="7.0"),
        _observation("P_LEAP_18", obs_date="2019-01-01T00:00:00Z", value="7.0"),
        _observation("P_SAMEDAY", obs_date="2020-05-01T23:00:00Z", value="7.0"),
        _observation("P_INCLUDED", obs_date="2020-05-02T00:00:00Z", value="7.0"),
        _observation("P_DEAD_V7", obs_date="2020-03-01T00:00:00Z", value="7.0"),
    ]

    _write_all(data_dir, patients, conditions, medications, observations)
    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok

    # Funnel:
    # Step 1: 5 diabetes patients
    # Step 2: 5 with metformin
    # Step 3: 4 adults (P_LEAP_17 excluded!)
    # Step 4: 3 with HbA1c > 5.7% strictly after first metformin (P_LEAP_18, P_INCLUDED, P_DEAD_V7; P_SAMEDAY excluded!)
    assert summary.cohort_funnel.step1_diabetes_patients == 5
    assert summary.cohort_funnel.step2_with_metformin == 5
    assert summary.cohort_funnel.step3_adult_at_first_metformin == 4
    assert summary.cohort_funnel.step4_hba1c_gt_5_7_after_first_metformin == 3

    # Excluding V7A_POST_DEATH_START drops P_DEAD_V7 from Steps 2-4
    assert summary.v7_sensitivity.step1_diabetes_patients == 5
    assert summary.v7_sensitivity.step2_with_metformin == 4
    assert summary.v7_sensitivity.step3_adult_at_first_metformin == 3
    assert summary.v7_sensitivity.step4_hba1c_gt_5_7_after_first_metformin == 2

    # Verify V7b regression: P_DEAD_V7 medication (line 6) has V6_STOP and V7A, NO V7B!
    con = duckdb.connect(str(out_dir / "staging.duckdb"), read_only=True)
    try:
        med_line6_rules = {
            r[0]: r[1]
            for r in con.execute(
                "SELECT rule_code, action FROM audit WHERE source_file = 'medications.csv' AND source_row_num = 6"
            ).fetchall()
        }
        assert med_line6_rules[RULE_V6_STOP] == ACTION_FLAG_NULLIFIED
        assert med_line6_rules[RULE_V7A_POST_DEATH_START] == ACTION_FLAG_KEPT
        assert RULE_V7B_POST_DEATH_STOP not in med_line6_rules
    finally:
        con.close()


def test_drug_code_description_mismatch_and_brand_only_fallback(tmp_path: Path) -> None:
    """Code 314076 (lisinopril in JSON) with Atorvastatin description normalizes to atorvastatin and logs mismatch."""
    res = normalize_drug_pair("314076", "Atorvastatin 10 MG Oral Tablet")
    assert res.drug_norm_tier == TIER2_REGEX
    assert res.audit_rule_code == RULE_N_DRUG_CODE_DESC_MISMATCH
    assert res.generic_ingredients == ["atorvastatin"]
    assert res.generic_name == "atorvastatin"

    # Brand-only description yielding empty regex result keeps Tier 1 lookup
    brand_only = normalize_drug_pair("314076", "10 MG Oral Tablet [Prinivil]")
    assert brand_only.drug_norm_tier == TIER1_RXNORM
    assert brand_only.audit_rule_code is None
    assert brand_only.generic_ingredients == ["lisinopril"]

    # End-to-end audit check
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    _write_all(
        data_dir,
        patients=[_patient("P1")],
        conditions=[_condition("P1")],
        medications=[
            _medication("P1", code="314076", description="Atorvastatin 10 MG Oral Tablet"),
        ],
        observations=[_observation("P1")],
    )
    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok
    con = duckdb.connect(str(out_dir / "staging.duckdb"), read_only=True)
    try:
        row = con.execute(
            "SELECT generic_name, generic_ingredients, drug_norm_tier FROM norm_medications"
        ).fetchone()
        assert row == ("atorvastatin", ["atorvastatin"], TIER2_REGEX)
        audits = con.execute(
            "SELECT rule_code, action, reason FROM audit WHERE source_file = 'medications.csv'"
        ).fetchall()
        assert audits == [
            (
                RULE_N_DRUG_CODE_DESC_MISMATCH,
                ACTION_FLAG_KEPT,
                "Medication CODE disagrees with DESCRIPTION; normalized from DESCRIPTION",
            )
        ]
    finally:
        con.close()


def test_drug_brand_name_mapping_before_mismatch(tmp_path: Path) -> None:
    """Task 4: Brand names map to generics before the code/description mismatch check."""
    # Known matching code 860975 (metformin) with brand-only descriptions -> Tier 1, no mismatch
    for desc in (
        "500 MG Oral Tablet [Glucophage]",
        "Glucophage XR 500 MG Extended Release Oral Tablet",
        "Fortamet 1000 MG Oral Tablet",
        "Glumetza 500 MG Oral Tablet",
        "Riomet 500 MG/5 ML Oral Solution",
    ):
        res = normalize_drug_pair("860975", desc)
        assert res.drug_norm_tier == TIER1_RXNORM
        assert res.audit_rule_code is None
        assert res.generic_ingredients == ["metformin"]

    # Known mismatching code 314076 (lisinopril) with brand descriptions -> mismatch -> brand generics
    m1 = normalize_drug_pair("314076", "500 MG Oral Tablet [Glucophage]")
    assert m1.drug_norm_tier == TIER2_REGEX
    assert m1.audit_rule_code == RULE_N_DRUG_CODE_DESC_MISMATCH
    assert m1.generic_ingredients == ["metformin"]

    m2 = normalize_drug_pair("314076", "50 MG / 1000 MG Oral Tablet [Janumet]")
    assert m2.drug_norm_tier == TIER2_REGEX
    assert m2.audit_rule_code == RULE_N_DRUG_CODE_DESC_MISMATCH
    assert m2.generic_ingredients == ["metformin", "sitagliptin"]
    assert m2.generic_name == "metformin + sitagliptin"

    # Unknown codes -> Tier 2 fallback with mapped generics
    for brand_desc in (
        "500 MG Oral Tablet [Glucophage]",
        "Fortamet 1000 MG Oral Tablet",
        "Glumetza 500 MG Oral Tablet",
        "Riomet 500 MG/5 ML Oral Solution",
    ):
        u = normalize_drug_pair("9999995", brand_desc)
        assert u.drug_norm_tier == TIER2_REGEX
        assert u.audit_rule_code == RULE_N_DRUG_REGEX_FALLBACK
        assert u.generic_ingredients == ["metformin"]

    u_jan = normalize_drug_pair("9999996", "Janumet XR 100 MG / 1000 MG Extended Release Oral Tablet")
    assert u_jan.drug_norm_tier == TIER2_REGEX
    assert u_jan.audit_rule_code == RULE_N_DRUG_REGEX_FALLBACK
    assert u_jan.generic_ingredients == ["metformin", "sitagliptin"]
    assert u_jan.generic_name == "metformin + sitagliptin"

    # End-to-end with 10+ patients so Janumet's sitagliptin also reaches clean.duckdb
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    patients = [_patient(f"P{i:03d}") for i in range(1, 12)]
    conditions = [_condition(f"P{i:03d}") for i in range(1, 12)]
    medications = [
        _medication(f"P{i:03d}", code="314076", description="50 MG / 1000 MG Oral Tablet [Janumet]")
        for i in range(1, 12)
    ]
    observations = [_observation(f"P{i:03d}") for i in range(1, 12)]
    _write_all(data_dir, patients, conditions, medications, observations)

    summary = run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok
    con = duckdb.connect(str(out_dir / "clean.duckdb"), read_only=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT generic_name, generic_ingredients FROM medications"
        ).fetchall()
        assert rows == [("metformin + sitagliptin", ["metformin", "sitagliptin"])]
    finally:
        con.close()


def test_hba1c_bounds_and_non_standard_obs_type_audited(tmp_path: Path) -> None:
    """Task 5: Quarantine HbA1c <= 0 or > 25% after conversion; audit TYPE other than numeric/text."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    observations = [
        # Line 2: 0 % -> quarantined (<= 0)
        _observation("P1", obs_date="2020-01-02T00:00:00Z", code="4548-4", value="0", units="%"),
        # Line 3: -1.5 % -> quarantined (<= 0)
        _observation("P1", obs_date="2020-01-03T00:00:00Z", code="4548-4", value="-1.5", units="%"),
        # Line 4: 25.0 % -> valid boundary, kept
        _observation("P1", obs_date="2020-01-04T00:00:00Z", code="4548-4", value="25.0", units="%"),
        # Line 5: 25.1 % -> quarantined (> 25)
        _observation("P1", obs_date="2020-01-05T00:00:00Z", code="4548-4", value="25.1", units="%"),
        # Line 6: 300 mmol/mol -> ~29.6% after conversion -> quarantined (> 25)
        _observation("P1", obs_date="2020-01-06T00:00:00Z", code="4548-4", value="300", units="mmol/mol"),
        # Line 7: -30 mmol/mol -> ~-0.59% after conversion -> quarantined (<= 0)
        _observation("P1", obs_date="2020-01-07T00:00:00Z", code="4548-4", value="-30", units="mmol/mol"),
        # Line 8: 48 mmol/mol -> ~6.543% -> kept & converted
        _observation("P1", obs_date="2020-01-08T00:00:00Z", code="4548-4", value="48", units="mmol/mol"),
        # Line 9: TYPE='categorical' -> must be audited, NOT silently dropped
        _observation("P1", obs_date="2020-01-09T00:00:00Z", code="8888-3", value="99", units="", obs_type="categorical"),
        # Line 10: TYPE='' (blank) -> must be audited, NOT silently dropped
        _observation("P1", obs_date="2020-01-10T00:00:00Z", code="8888-3", value="12", units="", obs_type=""),
    ]
    _write_all(
        data_dir,
        patients=[_patient("P1")],
        conditions=[_condition("P1")],
        medications=[_medication("P1")],
        observations=observations,
    )

    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok

    con = duckdb.connect(str(out_dir / "staging.duckdb"), read_only=True)
    try:
        kept = con.execute(
            "SELECT source_row_num, canonical_value FROM norm_observations ORDER BY source_row_num"
        ).fetchall()
        assert [r[0] for r in kept] == [4, 8]
        assert kept[0][1] == pytest.approx(25.0)
        assert kept[1][1] == pytest.approx(0.09148 * 48 + 2.152)

        obs_audit = {
            (r[0], r[1], r[2])
            for r in con.execute(
                "SELECT source_row_num, rule_code, action FROM audit WHERE source_file = 'observations.csv'"
            ).fetchall()
        }
        for row_num in (2, 3, 5, 6, 7):
            assert (row_num, RULE_U1_HBA1C_OUT_OF_RANGE, ACTION_QUARANTINE) in obs_audit
        # Out-of-range converted mmol/mol rows must not also emit NORMALIZED
        assert (6, RULE_U1_HBA1C_CONVERTED, ACTION_NORMALIZED) not in obs_audit
        assert (7, RULE_U1_HBA1C_CONVERTED, ACTION_NORMALIZED) not in obs_audit
        assert (8, RULE_U1_HBA1C_CONVERTED, ACTION_NORMALIZED) in obs_audit
        assert (9, RULE_V10_INVALID_OBS_TYPE, ACTION_QUARANTINE) in obs_audit
        assert (10, RULE_V10_INVALID_OBS_TYPE, ACTION_QUARANTINE) in obs_audit
    finally:
        con.close()
