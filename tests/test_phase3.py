"""Phase 3 unit and integration tests for S4 Privacy/Date Shifting and S5 Verify/Swap."""

from __future__ import annotations

import csv
import json
import os
from datetime import date
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from clinical.cli import app
from clinical.config import (
    CONDITIONS_SPEC,
    DROPPED_CLEAN_RAW_COLUMNS,
    MEDICATIONS_SPEC,
    OBSERVATIONS_SPEC,
    PATIENTS_SPEC,
)
from clinical.pipeline import run_pipeline
from clinical.privacy import compute_hmac_token, compute_shift_days
from clinical.verify import run_binary_byte_scan

AS_OF = date(2026, 12, 28)
runner = CliRunner()


def _patient(
    pid: str,
    birthdate: str = "1980-01-01",
    deathdate: str = "",
    ssn: str = "999-11-2222",
    drivers: str = "",
    passport: str = "",
    first: str = "SecretFirst",
    last: str = "SecretLast",
    address: str = "123 Oak Street",
) -> dict[str, str]:
    row = {col: "" for col in PATIENTS_SPEC.required_columns}
    row.update(
        {
            "Id": pid,
            "BIRTHDATE": birthdate,
            "DEATHDATE": deathdate,
            "SSN": ssn,
            "DRIVERS": drivers,
            "PASSPORT": passport,
            "PREFIX": "Ms.",
            "FIRST": first,
            "LAST": last,
            "MAIDEN": "SecretMaiden",
            "MARITAL": "M",
            "RACE": "white",
            "ETHNICITY": "nonhispanic",
            "GENDER": "F",
            "BIRTHPLACE": "Boston MA US",
            "ADDRESS": address,
            "CITY": "Cambridge",
            "STATE": "Massachusetts",
            "COUNTY": "Middlesex County",
            "ZIP": "02139",
            "LAT": "42.37",
            "LON": "-71.10",
            "HEALTHCARE_EXPENSES": "1000.0",
            "HEALTHCARE_COVERAGE": "500.0",
        }
    )
    return row


def _condition(
    pid: str,
    start: str = "2020-01-01",
    stop: str = "",
    code: str = "44054006",
    encounter: str = "ENC_0001",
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
    encounter: str = "ENC_0001",
    payer: str = "PAYER_0001",
) -> dict[str, str]:
    return {
        "START": start,
        "STOP": stop,
        "PATIENT": pid,
        "PAYER": payer,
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
    obs_date: str = "2020-02-01T09:00:00Z",
    code: str = "4548-4",
    value: str = "6.8",
    units: str = "%",
    obs_type: str = "numeric",
    encounter: str = "ENC_0001",
) -> dict[str, str]:
    return {
        "DATE": obs_date,
        "PATIENT": pid,
        "ENCOUNTER": encounter,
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


def _read_all_clean_tables(db_path: Path) -> dict[str, list[tuple]]:
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        return {
            tbl: con.execute(f"SELECT * FROM {tbl}").fetchall()
            for tbl in ("patients", "conditions", "medications", "observations", "audit")
        }
    finally:
        con.close()


def test_hmac_determinism_domain_separation_nulls_and_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLINICAL_HMAC_SECRET", raising=False)

    # Domain separation check
    secret_a = b"secret-alpha-123"
    secret_b = b"secret-beta-456"
    assert compute_hmac_token(secret_a, "patient", "SAME_VAL") != compute_hmac_token(
        secret_a, "ssn", "SAME_VAL"
    )
    assert compute_hmac_token(secret_a, "patient", "SAME_VAL") != compute_hmac_token(
        secret_b, "patient", "SAME_VAL"
    )

    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    secret_file = tmp_path / "my.secret"
    secret_file.write_text("my-deterministic-test-secret\n", encoding="utf-8")

    # All PASSPORT blank -> tests empty UNNEST case!
    # DRIVERS, ENCOUNTER, PAYER have blank/NULL cases -> must stay NULL (not hashed).
    _write_all(
        data_dir,
        patients=[
            _patient("PAT_SYNTH_01", ssn="PAT_SYNTH_01", drivers="", passport=""),
        ],
        conditions=[_condition("PAT_SYNTH_01", encounter="")],
        medications=[_medication("PAT_SYNTH_01", encounter="", payer="")],
        observations=[_observation("PAT_SYNTH_01", encounter="")],
    )

    s1 = run_pipeline(
        data_dir=data_dir,
        out_dir=out_dir,
        as_of_date=AS_OF,
        secret_file=secret_file,
        shift_dates=True,
    )
    assert s1.all_accounting_ok
    assert s1.cohort_invariance_ok
    assert s1.secret_source == "flag_file"
    assert s1.pii_scan.sql_hits == 0
    assert s1.pii_scan.report_hits == 0
    assert s1.pii_scan.binary_sample_hits == 0
    assert s1.pii_scan.schema_ok is True

    # Clean workspace check: clean.duckdb exists; staging/tmp/wal do NOT exist.
    assert (out_dir / "clean.duckdb").is_file()
    assert (out_dir / "run_report.md").is_file()
    assert not (out_dir / "staging.duckdb").exists()
    assert not (out_dir / "clean.duckdb.tmp").exists()
    assert not list(out_dir.glob("*.wal"))

    snap1 = _read_all_clean_tables(out_dir / "clean.duckdb")

    # Second run with same secret -> identical contents across all 5 tables.
    s2 = run_pipeline(
        data_dir=data_dir,
        out_dir=out_dir,
        as_of_date=AS_OF,
        secret_file=secret_file,
        shift_dates=True,
    )
    assert s2.all_accounting_ok
    snap2 = _read_all_clean_tables(out_dir / "clean.duckdb")
    assert snap1 == snap2

    # Different secret -> different patient_token
    secret_file_2 = tmp_path / "other.secret"
    secret_file_2.write_text("different-secret-xyz", encoding="utf-8")
    out_dir_2 = tmp_path / "out2"
    run_pipeline(
        data_dir=data_dir,
        out_dir=out_dir_2,
        as_of_date=AS_OF,
        secret_file=secret_file_2,
        shift_dates=True,
    )
    snap3 = _read_all_clean_tables(out_dir_2 / "clean.duckdb")
    assert snap3["patients"][0][0] != snap1["patients"][0][0]

    con = duckdb.connect(str(out_dir / "clean.duckdb"), read_only=True)
    try:
        p_row = con.execute("SELECT * FROM patients").fetchone()
        # patient_token != ssn_token even though raw Id == raw SSN == "PAT_SYNTH_01"
        assert p_row[0] != p_row[1]
        # Blank drivers and passport stay NULL
        assert p_row[2] is None
        assert p_row[3] is None
        # Blank encounter and payer stay NULL
        assert con.execute("SELECT encounter_token FROM conditions").fetchone()[0] is None
        assert con.execute("SELECT encounter_token, payer_token FROM medications").fetchone() == (
            None,
            None,
        )

        # Schema check: zero dropped raw columns in clean tables
        for tbl in ("patients", "conditions", "medications", "observations"):
            cols = {r[0] for r in con.execute(f"DESCRIBE {tbl}").fetchall()}
            assert not (cols & DROPPED_CLEAN_RAW_COLUMNS)
    finally:
        con.close()

    # Binary byte scan confirms 0 raw PII patterns in clean.duckdb
    samples = [
        ("Id", b"PAT_SYNTH_01"),
        ("FIRST", b"SecretFirst"),
        ("LAST", b"SecretLast"),
        ("ADDRESS", b"123 Oak Street"),
    ]
    assert run_binary_byte_scan(out_dir / "clean.duckdb", samples) == 0


def test_date_shifting_leap_year_age_and_cohort_invariance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLINICAL_HMAC_SECRET", raising=False)
    data_dir = tmp_path / "data"
    out_shifted = tmp_path / "out_shifted"
    out_unshifted = tmp_path / "out_unshifted"
    data_dir.mkdir()
    secret_file = tmp_path / "s.secret"
    secret_file.write_text("shift-test-secret", encoding="utf-8")

    # Patient born 2000-02-28 with event on 2018-02-28 -> age_at_event MUST be 18 even after date shift!
    # Also test NULL death_date and stop_date remain NULL when shifted.
    _write_all(
        data_dir,
        patients=[
            _patient("PAT_LEAP_01", birthdate="2000-02-28", deathdate=""),
            _patient("PAT_DEAD_02", birthdate="1975-06-15", deathdate="2022-01-10"),
        ],
        conditions=[
            _condition("PAT_LEAP_01", start="2018-02-28", stop=""),
            _condition("PAT_DEAD_02", start="2020-01-01", stop="2021-01-01"),
        ],
        medications=[
            _medication("PAT_LEAP_01", start="2018-02-28T09:00:00Z", stop=""),
            _medication("PAT_DEAD_02", start="2020-02-01T09:00:00Z", stop=""),
        ],
        observations=[
            _observation("PAT_LEAP_01", obs_date="2018-03-01T09:00:00Z", value="6.5"),
            _observation("PAT_DEAD_02", obs_date="2020-03-01T09:00:00Z", value="7.2"),
        ],
    )

    s_shift = run_pipeline(
        data_dir=data_dir,
        out_dir=out_shifted,
        as_of_date=AS_OF,
        secret_file=secret_file,
        shift_dates=True,
    )
    s_noshift = run_pipeline(
        data_dir=data_dir,
        out_dir=out_unshifted,
        as_of_date=AS_OF,
        secret_file=secret_file,
        shift_dates=False,
    )
    assert s_shift.dates_shifted is True
    assert s_noshift.dates_shifted is False
    assert s_shift.clean_cohort_funnel == s_noshift.clean_cohort_funnel
    assert s_shift.clean_cohort_funnel.step4_hba1c_gt_5_7_after_first_metformin == 2

    secret_bytes = b"shift-test-secret"
    tok_leap = compute_hmac_token(secret_bytes, "patient", "PAT_LEAP_01")
    expected_shift = compute_shift_days(secret_bytes, "PAT_LEAP_01")
    assert -180 <= expected_shift <= 180 and expected_shift != 0

    con_s = duckdb.connect(str(out_shifted / "clean.duckdb"), read_only=True)
    con_u = duckdb.connect(str(out_unshifted / "clean.duckdb"), read_only=True)
    try:
        b_s, d_s = con_s.execute(
            "SELECT birth_date, death_date FROM patients WHERE patient_token = ?", [tok_leap]
        ).fetchone()
        b_u, d_u = con_u.execute(
            "SELECT birth_date, death_date FROM patients WHERE patient_token = ?", [tok_leap]
        ).fetchone()
        assert (b_s - b_u).days == expected_shift
        assert d_s is None and d_u is None

        # age_at_event == 18 on all 3 clinical tables even when shifted, and obs_date - birth_date preserved
        c_age = con_s.execute(
            "SELECT age_at_event, stop_date FROM conditions WHERE patient_token = ?", [tok_leap]
        ).fetchone()
        assert c_age == (18, None)

        m_age = con_s.execute(
            "SELECT age_at_event, stop_date FROM medications WHERE patient_token = ?", [tok_leap]
        ).fetchone()
        assert m_age == (18, None)

        o_date_s, o_age = con_s.execute(
            "SELECT obs_date, age_at_event FROM observations WHERE patient_token = ?", [tok_leap]
        ).fetchone()
        o_date_u = con_u.execute(
            "SELECT obs_date FROM observations WHERE patient_token = ?", [tok_leap]
        ).fetchone()[0]
        assert o_age == 18
        assert (o_date_s - b_s).days == (o_date_u - b_u).days
    finally:
        con_s.close()
        con_u.close()


def test_s5_failure_rollback_and_windows_lock_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLINICAL_HMAC_SECRET", raising=False)
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    out_dir.mkdir()

    _write_all(
        data_dir,
        patients=[_patient("PAT_ROLLBACK_01")],
        conditions=[_condition("PAT_ROLLBACK_01")],
        medications=[_medication("PAT_ROLLBACK_01")],
        observations=[_observation("PAT_ROLLBACK_01")],
    )

    sentinel_bytes = b"PRIOR_CLEAN_DB_SENTINEL_BYTES"
    clean_db = out_dir / "clean.duckdb"
    clean_db.write_bytes(sentinel_bytes)

    # 1. Inject PII scan failure via monkeypatch -> prior clean.duckdb untouched, temp/staging deleted
    def _boom_scan(*args, **kwargs):
        from clinical.verify import VerificationError

        raise VerificationError("Simulated PII leakage failure")

    monkeypatch.setattr("clinical.pipeline.run_sql_pii_scan", _boom_scan)
    res_fail = runner.invoke(
        app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert res_fail.exit_code != 0
    assert clean_db.read_bytes() == sentinel_bytes
    assert not (out_dir / "staging.duckdb").exists()
    assert not (out_dir / "clean.duckdb.tmp").exists()

    # 2. Simulate Windows file lock (PermissionError on os.replace)
    monkeypatch.undo()
    real_replace = os.replace

    def _locked_replace(src, dst):
        if Path(dst).name == "clean.duckdb":
            raise PermissionError("WinError 32: file in use")
        return real_replace(src, dst)

    monkeypatch.setattr("clinical.verify.os.replace", _locked_replace)
    res_lock = runner.invoke(
        app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert res_lock.exit_code != 0
    assert "locked" in res_lock.output.lower()
    assert clean_db.read_bytes() == sentinel_bytes
    assert not (out_dir / "staging.duckdb").exists()
    assert not (out_dir / "clean.duckdb.tmp").exists()
    assert not (out_dir / "run_report.md.tmp").exists()


def test_secret_env_and_auto_generate_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    data_dir.mkdir()
    _write_all(
        data_dir,
        patients=[_patient("PAT_ENV_01")],
        conditions=[_condition("PAT_ENV_01")],
        medications=[_medication("PAT_ENV_01")],
        observations=[_observation("PAT_ENV_01")],
    )

    # Env var takes top precedence
    monkeypatch.setenv("CLINICAL_HMAC_SECRET", "env-secret-value-123")
    res_env = runner.invoke(
        app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert res_env.exit_code == 0, res_env.output
    payload_env = json.loads(res_env.stdout)
    assert payload_env["secret_source"] == "env"
    assert "env-secret-value-123" not in res_env.stdout

    # Without env or --secret-file: generates ./.arca_secret outside out_dir then reuses it
    monkeypatch.delenv("CLINICAL_HMAC_SECRET", raising=False)
    res_gen = runner.invoke(
        app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert res_gen.exit_code == 0, res_gen.output
    assert json.loads(res_gen.stdout)["secret_source"] == "default_file_generated"
    assert (tmp_path / ".arca_secret").is_file()
    assert not (out_dir / ".arca_secret").exists()
    assert not (out_dir / ".hmac_secret").exists()

    res_reuse = runner.invoke(
        app,
        ["run", "--data", str(data_dir), "--out", str(out_dir), "--as-of", "2026-12-28"],
    )
    assert res_reuse.exit_code == 0, res_reuse.output
    assert json.loads(res_reuse.stdout)["secret_source"] == "default_file_reused"
