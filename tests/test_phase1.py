"""Phase 1 unit and integration tests for S1 ingestion and S2 validation."""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from clinical.cli import app
from clinical.config import (
    ACTION_DUPLICATE_REMOVED,
    ACTION_FLAG_KEPT,
    ACTION_FLAG_NULLIFIED,
    ACTION_QUARANTINE,
    ACTION_REJECT_STRUCTURAL,
    CONDITIONS_SPEC,
    MEDICATIONS_SPEC,
    OBSERVATIONS_SPEC,
    PATIENTS_SPEC,
    RULE_N2_EXACT_DUPLICATE,
    RULE_S1_CSV_STRUCTURAL,
    RULE_V1_BLANK_KEY,
    RULE_V2_CONFLICTING_PATIENT_ID,
    RULE_V3_ORPHAN_PATIENT,
    RULE_V4_INVALID_DATE,
    RULE_V5_DATE_OUT_OF_RANGE,
    RULE_V6_DEATHDATE,
    RULE_V6_STOP,
    RULE_V7A_POST_DEATH_START,
    RULE_V7B_POST_DEATH_STOP,
    RULE_V8_INVALID_NUMERIC_VALUE,
    VALID_AUDIT_ACTIONS,
)
from clinical.ingest import IngestValidationError
from clinical.pipeline import run_pipeline, run_staging_only as run_phase1

AS_OF = date(2026, 12, 28)
runner = CliRunner()


def _make_patient_row(
    patient_id: str = "P1",
    birthdate: str = "1980-01-15",
    deathdate: str = "",
    first: str = "Alice",
    last: str = "Smith",
    ssn: str = "999-00-1111",
) -> dict[str, str]:
    row = {col: "" for col in PATIENTS_SPEC.required_columns}
    row.update(
        {
            "Id": patient_id,
            "BIRTHDATE": birthdate,
            "DEATHDATE": deathdate,
            "SSN": ssn,
            "FIRST": first,
            "LAST": last,
            "GENDER": "F",
            "HEALTHCARE_EXPENSES": "100.0",
            "HEALTHCARE_COVERAGE": "50.0",
        }
    )
    return row


def _make_condition_row(
    patient_id: str = "P1",
    start: str = "2020-05-01",
    stop: str = "2020-06-01",
    code: str = "44054006",
    description: str = "Diabetes",
) -> dict[str, str]:
    return {
        "START": start,
        "STOP": stop,
        "PATIENT": patient_id,
        "ENCOUNTER": "E1",
        "CODE": code,
        "DESCRIPTION": description,
    }


def _make_medication_row(
    patient_id: str = "P1",
    start: str = "2020-05-01T10:00:00Z",
    stop: str = "2020-06-01T10:00:00Z",
    code: str = "860975",
    description: str = "Metformin",
) -> dict[str, str]:
    return {
        "START": start,
        "STOP": stop,
        "PATIENT": patient_id,
        "PAYER": "PAY1",
        "ENCOUNTER": "E1",
        "CODE": code,
        "DESCRIPTION": description,
        "BASE_COST": "10.0",
        "PAYER_COVERAGE": "5.0",
        "DISPENSES": "1",
        "TOTALCOST": "10.0",
        "REASONCODE": "",
        "REASONDESCRIPTION": "",
    }


def _make_observation_row(
    patient_id: str = "P1",
    obs_date: str = "2020-05-02T09:00:00Z",
    code: str = "4548-4",
    description: str = "HbA1c",
    value: str = "6.5",
    units: str = "%",
    obs_type: str = "numeric",
) -> dict[str, str]:
    return {
        "DATE": obs_date,
        "PATIENT": patient_id,
        "ENCOUNTER": "E1",
        "CODE": code,
        "DESCRIPTION": description,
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


def _create_valid_dataset(data_dir: Path) -> None:
    _write_csv(
        data_dir / PATIENTS_SPEC.filename,
        PATIENTS_SPEC.required_columns,
        [_make_patient_row()],
    )
    _write_csv(
        data_dir / CONDITIONS_SPEC.filename,
        CONDITIONS_SPEC.required_columns,
        [_make_condition_row()],
    )
    _write_csv(
        data_dir / MEDICATIONS_SPEC.filename,
        MEDICATIONS_SPEC.required_columns,
        [_make_medication_row()],
    )
    _write_csv(
        data_dir / OBSERVATIONS_SPEC.filename,
        OBSERVATIONS_SPEC.required_columns,
        [_make_observation_row()],
    )


def test_missing_file_fails_fast(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    _create_valid_dataset(data_dir)
    (data_dir / "observations.csv").unlink()

    with pytest.raises(IngestValidationError, match="observations.csv"):
        run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)

    result = runner.invoke(
        app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert result.exit_code != 0
    assert "observations.csv" in result.output


def test_missing_required_column_fails_fast_and_extra_column_allowed(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    _create_valid_dataset(data_dir)

    # Extra unknown column in patients.csv must succeed.
    extra_cols = PATIENTS_SPEC.required_columns + ("EXTRA_UNKNOWN_COL",)
    p_row = _make_patient_row()
    p_row["EXTRA_UNKNOWN_COL"] = "extra_val"
    _write_csv(data_dir / PATIENTS_SPEC.filename, extra_cols, [p_row])
    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok

    # Missing required column CODE in conditions.csv must fail fast.
    bad_cols = tuple(c for c in CONDITIONS_SPEC.required_columns if c != "CODE")
    c_row = {k: v for k, v in _make_condition_row().items() if k != "CODE"}
    _write_csv(data_dir / CONDITIONS_SPEC.filename, bad_cols, [c_row])

    with pytest.raises(IngestValidationError, match="CODE"):
        run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)


def test_structural_csv_rejects_and_exact_source_row_num(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    _create_valid_dataset(data_dir)

    # Build conditions.csv with raw malformed lines:
    # Line 1: header
    # Line 2: valid row 1
    # Line 3: extra comma -> TOO MANY COLUMNS
    # Line 4: malformed/unclosed quote inside field -> UNQUOTED VALUE
    # Line 5: valid row 2 (must retain source_row_num = 5!)
    cond_lines = [
        "START,STOP,PATIENT,ENCOUNTER,CODE,DESCRIPTION",
        "2020-05-01,2020-06-01,P1,E1,44054006,ValidFirst",
        "2020-05-01,2020-06-01,P1,E1,44054006,Extra,Column,Here",
        '2020-05-01,2020-06-01,P1,E1,44054006,"UnclosedQuote"TrailingText',
        "2020-05-02,2020-06-02,P1,E2,44054006,ValidSecond",
    ]
    (data_dir / CONDITIONS_SPEC.filename).write_text(
        "\n".join(cond_lines) + "\n", encoding="utf-8"
    )

    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok
    cond_summary = next(f for f in summary.files if f.source_file == "conditions.csv")
    assert cond_summary.raw_data_rows == 4
    assert cond_summary.structural_rejects == 2
    assert cond_summary.loaded_rows == 2
    assert cond_summary.quarantined == 0
    assert cond_summary.valid_rows == 2

    con = duckdb.connect(str(out_dir / "staging.duckdb"), read_only=True)
    try:
        valid_rows = con.execute(
            'SELECT source_row_num, "DESCRIPTION" FROM valid_conditions ORDER BY source_row_num'
        ).fetchall()
        assert valid_rows == [(2, "ValidFirst"), (5, "ValidSecond")]

        audit_rows = con.execute(
            """
            SELECT source_file, source_row_num, rule_code, action, column_name, reason
            FROM audit
            WHERE source_file = 'conditions.csv'
            ORDER BY source_row_num
            """
        ).fetchall()
        assert len(audit_rows) == 2
        assert audit_rows[0][1] == 3
        assert audit_rows[1][1] == 4
        for row in audit_rows:
            assert row[2] == RULE_S1_CSV_STRUCTURAL
            assert row[3] == ACTION_REJECT_STRUCTURAL
            # Ensure zero raw values or patient IDs leaked into audit.
            joined = " ".join(str(x) for x in row if x is not None)
            assert "Extra,Column" not in joined
            assert "UnclosedQuote" not in joined
            assert "P1" not in joined
    finally:
        con.close()


def test_s2_validation_rules_and_precedence(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()

    patients_rows = [
        # Line 2: P_OK (alive, valid)
        _make_patient_row(patient_id="P_OK", birthdate="1980-01-01", first="Ok"),
        # Line 3 & 4: P_EXACT_DUP (exact identical duplicate -> BOTH kept in Phase 1)
        _make_patient_row(patient_id="P_EXACT_DUP", birthdate="1975-03-10", first="Dup"),
        _make_patient_row(patient_id="P_EXACT_DUP", birthdate="1975-03-10", first="Dup"),
        # Line 5 & 6: P_CONFLICT (conflicting FIRST -> BOTH quarantined by V2)
        _make_patient_row(patient_id="P_CONFLICT", birthdate="1985-04-01", first="One"),
        _make_patient_row(patient_id="P_CONFLICT", birthdate="1985-04-01", first="Two"),
        # Line 7: Blank Id -> V1
        _make_patient_row(patient_id="   ", birthdate="1990-01-01", first="BlankId"),
        # Line 8: Impossible BIRTHDATE 2025-02-30 -> V4
        _make_patient_row(patient_id="P_BAD_BD", birthdate="2025-02-30", first="BadBd"),
        # Line 9: Future BIRTHDATE -> V5
        _make_patient_row(patient_id="P_FUT_BD", birthdate="2026-12-29", first="FutBd"),
        # Line 10: Valid patient with DEATHDATE = 2020-01-10
        _make_patient_row(
            patient_id="P_DEAD",
            birthdate="1950-01-01",
            deathdate="2020-01-10",
            first="Dead",
        ),
        # Line 11: Valid patient with invalid DEATHDATE (< BIRTHDATE) -> V6_DEATHDATE nullified & kept
        _make_patient_row(
            patient_id="P_BAD_DEATH",
            birthdate="1980-05-05",
            deathdate="1979-01-01",
            first="BadDeath",
        ),
    ]

    conditions_rows = [
        # Line 2: Blank PATIENT -> V1
        _make_condition_row(patient_id="", start="2020-01-01"),
        # Line 3: Blank CODE -> V1
        _make_condition_row(patient_id="P_OK", code="  ", start="2020-01-01"),
        # Line 4: Child of quarantined P_CONFLICT + bad date -> V3 wins (single audit row)
        _make_condition_row(patient_id="P_CONFLICT", start="2025-02-30"),
        # Line 5: Unknown orphan PATIENT -> V3
        _make_condition_row(patient_id="P_UNKNOWN", start="2020-01-01"),
        # Line 6: Impossible timestamp 25:00:00Z -> V4
        _make_condition_row(patient_id="P_OK", start="2025-01-01T25:00:00Z"),
        # Line 7: START before BIRTHDATE -> V5
        _make_condition_row(patient_id="P_OK", start="1979-12-31"),
        # Line 8: START after --as-of -> V5
        _make_condition_row(patient_id="P_OK", start="2026-12-29"),
        # Line 9: STOP < START -> V6_STOP nullified and kept
        _make_condition_row(patient_id="P_OK", start="2021-05-10", stop="2021-05-01"),
        # Line 10: Post-death START & STOP -> V7A + V7B flagged and kept
        _make_condition_row(patient_id="P_DEAD", start="2020-02-01", stop="2020-03-01"),
        # Line 11: Exact duplicate patient child must NOT multiply (1 row out)
        _make_condition_row(patient_id="P_EXACT_DUP", start="2020-01-01", stop=""),
        # Line 12: P_BAD_DEATH post-V6 deathdate is NULL -> must NOT trigger V7A
        _make_condition_row(patient_id="P_BAD_DEATH", start="2021-01-01", stop=""),
    ]

    medications_rows = [
        # Line 2: Literal calendar date with -05:00 offset on --as-of (2026-12-28) -> kept!
        _make_medication_row(
            patient_id="P_OK",
            start="2026-12-28T23:30:00-05:00",
            stop="",
        ),
        # Line 3: STOP < START -> V6_STOP nullified and kept (and no V7B since stop nullified)
        _make_medication_row(
            patient_id="P_DEAD",
            start="2019-06-01T00:00:00Z",
            stop="2019-05-01T00:00:00Z",
        ),
        # Line 4: START <= DEATHDATE, valid STOP > DEATHDATE -> V7B_POST_DEATH_STOP only
        _make_medication_row(
            patient_id="P_DEAD",
            start="2020-01-05T00:00:00Z",
            stop="2020-02-01T00:00:00Z",
        ),
    ]

    observations_rows = [
        # Line 2: Non-numeric VALUE for numeric observation -> V8
        _make_observation_row(patient_id="P_OK", value="not-a-number", obs_type="numeric"),
        # Line 3: NaN VALUE for numeric observation -> V8
        _make_observation_row(patient_id="P_OK", value="NaN", obs_type="numeric"),
        # Line 4: Orphan + invalid date + NaN -> V3 wins (first match)
        _make_observation_row(
            patient_id="P_BAD_BD",
            obs_date="2025-02-30",
            value="NaN",
            obs_type="numeric",
        ),
        # Line 5: Text observation with non-numeric value -> kept
        _make_observation_row(patient_id="P_OK", value="negative", obs_type="text"),
        # Line 6: Post-death numeric observation -> V7A flagged and kept
        _make_observation_row(
            patient_id="P_DEAD",
            obs_date="2020-02-15T08:00:00Z",
            value="7.1",
            obs_type="numeric",
        ),
    ]

    _write_csv(data_dir / PATIENTS_SPEC.filename, PATIENTS_SPEC.required_columns, patients_rows)
    _write_csv(data_dir / CONDITIONS_SPEC.filename, CONDITIONS_SPEC.required_columns, conditions_rows)
    _write_csv(data_dir / MEDICATIONS_SPEC.filename, MEDICATIONS_SPEC.required_columns, medications_rows)
    _write_csv(data_dir / OBSERVATIONS_SPEC.filename, OBSERVATIONS_SPEC.required_columns, observations_rows)

    summary = run_phase1(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok

    by_file = {f.source_file: f for f in summary.files}
    assert by_file["patients.csv"].quarantined == 5  # 2 V2 + 1 V1 + 1 V4 + 1 V5
    assert by_file["patients.csv"].valid_rows == 5   # P_OK + 2 P_EXACT_DUP + P_DEAD + P_BAD_DEATH
    assert by_file["conditions.csv"].quarantined == 7
    assert by_file["conditions.csv"].valid_rows == 4
    assert by_file["medications.csv"].quarantined == 0
    assert by_file["medications.csv"].valid_rows == 3
    assert by_file["observations.csv"].quarantined == 3
    assert by_file["observations.csv"].valid_rows == 2

    con = duckdb.connect(str(out_dir / "staging.duckdb"), read_only=True)
    try:
        # Exact duplicate patients preserved for Phase 2; conflicting ones quarantined.
        vp_ids = con.execute(
            'SELECT "Id", parsed_deathdate FROM valid_patients ORDER BY source_row_num'
        ).fetchall()
        assert vp_ids == [
            ("P_OK", None),
            ("P_EXACT_DUP", None),
            ("P_EXACT_DUP", None),
            ("P_DEAD", date(2020, 1, 10)),
            ("P_BAD_DEATH", None),
        ]

        # V6_STOP nullified parsed_stop in valid_conditions; exact dup child kept once.
        vc_rows = con.execute(
            'SELECT source_row_num, "PATIENT", parsed_start, parsed_stop FROM valid_conditions ORDER BY source_row_num'
        ).fetchall()
        assert vc_rows == [
            (9, "P_OK", date(2021, 5, 10), None),
            (10, "P_DEAD", date(2020, 2, 1), date(2020, 3, 1)),
            (11, "P_EXACT_DUP", date(2020, 1, 1), None),
            (12, "P_BAD_DEATH", date(2021, 1, 1), None),
        ]

        # Check multi-error row in conditions (line 4) and observations (line 4) got ONLY ONE audit row.
        cond_line4 = con.execute(
            "SELECT rule_code, action FROM audit WHERE source_file = 'conditions.csv' AND source_row_num = 4"
        ).fetchall()
        assert cond_line4 == [(RULE_V3_ORPHAN_PATIENT, ACTION_QUARANTINE)]

        obs_line4 = con.execute(
            "SELECT rule_code, action FROM audit WHERE source_file = 'observations.csv' AND source_row_num = 4"
        ).fetchall()
        assert obs_line4 == [(RULE_V3_ORPHAN_PATIENT, ACTION_QUARANTINE)]

        # Check V6 / V7a / V7b audit entries.
        audit_tuples = set(
            con.execute(
                "SELECT source_file, source_row_num, rule_code, action FROM audit"
            ).fetchall()
        )
        assert ("patients.csv", 5, RULE_V2_CONFLICTING_PATIENT_ID, ACTION_QUARANTINE) in audit_tuples
        assert ("patients.csv", 6, RULE_V2_CONFLICTING_PATIENT_ID, ACTION_QUARANTINE) in audit_tuples
        assert ("patients.csv", 7, RULE_V1_BLANK_KEY, ACTION_QUARANTINE) in audit_tuples
        assert ("patients.csv", 8, RULE_V4_INVALID_DATE, ACTION_QUARANTINE) in audit_tuples
        assert ("patients.csv", 9, RULE_V5_DATE_OUT_OF_RANGE, ACTION_QUARANTINE) in audit_tuples
        assert ("patients.csv", 11, RULE_V6_DEATHDATE, ACTION_FLAG_NULLIFIED) in audit_tuples

        assert ("conditions.csv", 9, RULE_V6_STOP, ACTION_FLAG_NULLIFIED) in audit_tuples
        assert ("conditions.csv", 10, RULE_V7A_POST_DEATH_START, ACTION_FLAG_KEPT) in audit_tuples
        assert ("conditions.csv", 10, RULE_V7B_POST_DEATH_STOP, ACTION_FLAG_KEPT) in audit_tuples
        # P_BAD_DEATH deathdate was nullified by V6, so V7A must NOT fire on conditions line 12.
        assert not any(
            row[0] == "conditions.csv" and row[1] == 12 for row in audit_tuples
        )

        assert ("medications.csv", 3, RULE_V6_STOP, ACTION_FLAG_NULLIFIED) in audit_tuples
        assert not any(
            row[0] == "medications.csv" and row[1] == 3 and row[2] == RULE_V7B_POST_DEATH_STOP
            for row in audit_tuples
        )
        assert ("medications.csv", 4, RULE_V7B_POST_DEATH_STOP, ACTION_FLAG_KEPT) in audit_tuples

        assert ("observations.csv", 2, RULE_V8_INVALID_NUMERIC_VALUE, ACTION_QUARANTINE) in audit_tuples
        assert ("observations.csv", 3, RULE_V8_INVALID_NUMERIC_VALUE, ACTION_QUARANTINE) in audit_tuples
        assert ("observations.csv", 6, RULE_V7A_POST_DEATH_START, ACTION_FLAG_KEPT) in audit_tuples

        # Verify all audit actions are valid and no raw PII leaked into audit.
        all_audit = con.execute("SELECT * FROM audit").fetchall()
        for row in all_audit:
            assert row[4] in VALID_AUDIT_ACTIONS
            joined = " ".join(str(x) for x in row if x is not None)
            for pii in ("P_OK", "P_DEAD", "P_CONFLICT", "999-00-1111", "not-a-number"):
                assert pii not in joined
    finally:
        con.close()


def test_cli_run_outputs_valid_json_and_recreates_db(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    _create_valid_dataset(data_dir)

    res1 = runner.invoke(
        app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert res1.exit_code == 0, res1.output
    payload = json.loads(res1.stdout)
    assert payload["all_accounting_ok"] is True
    assert payload["as_of"] == "2026-12-28"
    assert len(payload["files"]) == 4

    # Re-run to ensure clean recreation of clean.duckdb without duplicate rows.
    res2 = runner.invoke(
        app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert res2.exit_code == 0, res2.output
    assert not (out_dir / "staging.duckdb").exists()
    con = duckdb.connect(str(out_dir / "clean.duckdb"), read_only=True)
    try:
        assert con.execute("SELECT COUNT(*) FROM patients").fetchone()[0] == 1
    finally:
        con.close()


def test_trimmed_patient_ids_identical_and_conflicting(tmp_path: Path) -> None:
    """Task 1: 'P1' vs ' P1' (and trailing spaces) trim once before validation, dedup, and joins."""
    # Case 1: Identical rows with 'P1' and ' P1' -> deduped to 1 patient; child ' P1 ' joins cleanly.
    data_ident = tmp_path / "data_ident"
    out_ident = tmp_path / "out_ident"
    data_ident.mkdir()
    _write_csv(
        data_ident / PATIENTS_SPEC.filename,
        PATIENTS_SPEC.required_columns,
        [
            _make_patient_row(patient_id="P1", birthdate="1980-01-15", first="Alice"),
            _make_patient_row(patient_id=" P1", birthdate="1980-01-15", first="Alice"),
        ],
    )
    _write_csv(
        data_ident / CONDITIONS_SPEC.filename,
        CONDITIONS_SPEC.required_columns,
        [
            _make_condition_row(patient_id=" P1", start="2020-05-01"),
            _make_condition_row(patient_id="P1 ", start="2020-05-01"),
        ],
    )
    _write_csv(
        data_ident / MEDICATIONS_SPEC.filename,
        MEDICATIONS_SPEC.required_columns,
        [_make_medication_row(patient_id=" P1 ")],
    )
    _write_csv(
        data_ident / OBSERVATIONS_SPEC.filename,
        OBSERVATIONS_SPEC.required_columns,
        [_make_observation_row(patient_id=" P1")],
    )

    summary_ident = run_pipeline(data_dir=data_ident, out_dir=out_ident, as_of_date=AS_OF)
    assert summary_ident.all_accounting_ok
    assert summary_ident.cohort_invariance_ok
    by_file = {f.source_file: f for f in summary_ident.files}
    assert by_file["patients.csv"].quarantined_s2 == 0
    assert by_file["patients.csv"].duplicates_removed_s3 == 1
    assert by_file["patients.csv"].clean_rows == 1
    assert by_file["conditions.csv"].quarantined_s2 == 0
    assert by_file["conditions.csv"].duplicates_removed_s3 == 1
    assert by_file["conditions.csv"].clean_rows == 1
    assert by_file["medications.csv"].quarantined_s2 == 0
    assert by_file["medications.csv"].clean_rows == 1
    assert by_file["observations.csv"].quarantined_s2 == 0
    assert by_file["observations.csv"].clean_rows == 1
    assert summary_ident.cohort_funnel.step4_hba1c_gt_5_7_after_first_metformin == 1

    # Case 2: Conflicting rows with 'P1' and ' P1' -> both quarantined by V2, child quarantined by V3.
    data_conf = tmp_path / "data_conf"
    out_conf = tmp_path / "out_conf"
    data_conf.mkdir()
    _write_csv(
        data_conf / PATIENTS_SPEC.filename,
        PATIENTS_SPEC.required_columns,
        [
            _make_patient_row(patient_id="P1", birthdate="1980-01-15", first="Alice"),
            _make_patient_row(patient_id=" P1", birthdate="1980-01-15", first="Alicia"),
        ],
    )
    _write_csv(
        data_conf / CONDITIONS_SPEC.filename,
        CONDITIONS_SPEC.required_columns,
        [_make_condition_row(patient_id=" P1")],
    )
    _write_csv(
        data_conf / MEDICATIONS_SPEC.filename,
        MEDICATIONS_SPEC.required_columns,
        [_make_medication_row(patient_id="P1")],
    )
    _write_csv(
        data_conf / OBSERVATIONS_SPEC.filename,
        OBSERVATIONS_SPEC.required_columns,
        [_make_observation_row(patient_id=" P1 ")],
    )

    summary_conf = run_pipeline(data_dir=data_conf, out_dir=out_conf, as_of_date=AS_OF)
    assert summary_conf.all_accounting_ok
    audit_map = {
        (a.source_file, a.rule_code, a.action): a.count
        for a in summary_conf.audit_summary
    }
    assert audit_map[("patients.csv", RULE_V2_CONFLICTING_PATIENT_ID, ACTION_QUARANTINE)] == 2
    assert audit_map[("conditions.csv", RULE_V3_ORPHAN_PATIENT, ACTION_QUARANTINE)] == 1
    assert audit_map[("medications.csv", RULE_V3_ORPHAN_PATIENT, ACTION_QUARANTINE)] == 1
    assert audit_map[("observations.csv", RULE_V3_ORPHAN_PATIENT, ACTION_QUARANTINE)] == 1


def test_stray_lf_in_crlf_csv_and_temp_cleanup_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Task 8: A stray LF in a CRLF CSV does not abort the run, and temp raw copies are deleted on success and failure."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    temp_root = tmp_path / "tmp_work"
    data_dir.mkdir()
    temp_root.mkdir()
    monkeypatch.setenv("TMP", str(temp_root))
    monkeypatch.setenv("TEMP", str(temp_root))

    _create_valid_dataset(data_dir)
    # Build patients.csv with 11 CRLF rows and a stray LF in the middle (line 7)
    hdr = ",".join(PATIENTS_SPEC.required_columns)
    rows = []
    for i in range(1, 12):
        r = _make_patient_row(patient_id=f"P{i:03d}")
        rows.append(",".join(r[c] for c in PATIENTS_SPEC.required_columns))
    crlf_with_stray_lf = (
        hdr + "\r\n"
        + "\r\n".join(rows[:5]) + "\r\n"
        + rows[5] + "\n"
        + "\r\n".join(rows[6:]) + "\r\n"
    )
    (data_dir / PATIENTS_SPEC.filename).write_bytes(crlf_with_stray_lf.encode("utf-8"))

    # Update child tables to reference P001
    _write_csv(
        data_dir / CONDITIONS_SPEC.filename,
        CONDITIONS_SPEC.required_columns,
        [_make_condition_row(patient_id="P001")],
    )
    _write_csv(
        data_dir / MEDICATIONS_SPEC.filename,
        MEDICATIONS_SPEC.required_columns,
        [_make_medication_row(patient_id="P001")],
    )
    _write_csv(
        data_dir / OBSERVATIONS_SPEC.filename,
        OBSERVATIONS_SPEC.required_columns,
        [_make_observation_row(patient_id="P001")],
    )

    summary = run_pipeline(data_dir=data_dir, out_dir=out_dir, as_of_date=AS_OF)
    assert summary.all_accounting_ok
    p_file = next(f for f in summary.files if f.source_file == "patients.csv")
    assert p_file.loaded_rows == 11
    assert list(temp_root.iterdir()) == []
    assert not (out_dir / "staging.duckdb").exists()

    # Failure case: temp raw copies and staging.duckdb must still be deleted
    def _boom(*args: object, **kwargs: object) -> object:
        raise RuntimeError("Simulated mid-pipeline failure")

    monkeypatch.setattr("clinical.pipeline.validate_all", _boom)
    out_fail = tmp_path / "out_fail"
    with pytest.raises(RuntimeError, match="Simulated mid-pipeline failure"):
        run_pipeline(data_dir=data_dir, out_dir=out_fail, as_of_date=AS_OF)

    assert list(temp_root.iterdir()) == []
    assert not (out_fail / "staging.duckdb").exists()
    assert not list(out_fail.glob("*.csv"))
