"""S4: Secret resolution, HMAC-SHA256 tokenization, age_at_event, date shifting, and clean_out materialization."""

from __future__ import annotations

import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb

from clinical.config import (
    CLEAN_DB_TMP_FILENAME,
    CONDITIONS_SPEC,
    DEFAULT_SECRET_PATH,
    MEDICATIONS_SPEC,
    OBSERVATIONS_SPEC,
    PATIENTS_SPEC,
    SUPPRESSION_THRESHOLD,
    quote_literal,
)
from clinical.drugs import TIER_UNKNOWN, load_rxnorm_lookup


class PrivacyError(RuntimeError):
    """Raised when S4 privacy setup or secret resolution fails."""


@dataclass(frozen=True)
class PrivacyResult:
    """Non-sensitive metadata produced by S4."""

    clean_tmp_path: Path
    dates_shifted: bool
    secret_source: str


def resolve_hmac_secret(
    out_dir: Path,
    secret_file: Path | None = None,
) -> tuple[bytes, str]:
    """Resolve UTF-8 HMAC secret bytes without ever logging the secret."""
    env_val = os.environ.get("CLINICAL_HMAC_SECRET", "").strip()
    if env_val:
        return env_val.encode("utf-8"), "env"

    if secret_file is not None:
        if not secret_file.is_file():
            raise PrivacyError(f"Secret file not found: {secret_file}")
        file_val = secret_file.read_text(encoding="utf-8").strip()
        if not file_val:
            raise PrivacyError(f"Secret file is empty: {secret_file}")
        return file_val.encode("utf-8"), "flag_file"

    default_secret_path = DEFAULT_SECRET_PATH
    if default_secret_path.is_file():
        existing_val = default_secret_path.read_text(encoding="utf-8").strip()
        if existing_val:
            return existing_val.encode("utf-8"), "default_file_reused"

    generated = secrets.token_hex(32)
    default_secret_path.write_text(generated, encoding="utf-8")
    if os.name != "nt":
        os.chmod(default_secret_path, 0o600)
    return generated.encode("utf-8"), "default_file_generated"


def compute_hmac_token(secret: bytes, domain: str, value: str) -> str:
    """Compute domain-separated lowercase hex HMAC-SHA256 token."""
    return hmac.digest(secret, f"{domain}:{value}".encode("utf-8"), "sha256").hex()


def compute_shift_days(secret: bytes, patient_id: str) -> int:
    """Compute deterministic non-zero per-patient shift in [-180, +180]."""
    digest = hmac.digest(secret, f"shift:{patient_id}".encode("utf-8"), "sha256")
    n = int.from_bytes(digest, "big") % 360
    return (n - 180) if n < 180 else (n - 179)


def _create_token_lookup(
    con: duckdb.DuckDBPyConnection,
    table_name: str,
    domain: str,
    secret: bytes,
    distinct_values: list[str],
) -> None:
    if not distinct_values:
        con.execute(f"CREATE TEMP TABLE {table_name} (raw_val VARCHAR, token VARCHAR)")
        return
    tokens = [compute_hmac_token(secret, domain, val) for val in distinct_values]
    con.execute(
        f"CREATE TEMP TABLE {table_name} AS "
        "SELECT unnest(?::VARCHAR[]) AS raw_val, unnest(?::VARCHAR[]) AS token",
        [distinct_values, tokens],
    )


def _fetch_distinct_nonblank(
    con: duckdb.DuckDBPyConnection,
    query: str,
) -> list[str]:
    return [row[0] for row in con.execute(query).fetchall() if row[0] is not None]


def _age_at_event_sql(birth_col: str, event_col: str) -> str:
    return (
        f"CAST(date_diff('year', {birth_col}, {event_col}) - "
        f"CASE WHEN (month({event_col}), day({event_col})) < (month({birth_col}), day({birth_col})) "
        "THEN 1 ELSE 0 END AS INTEGER)"
    )


def _shift_date_sql(date_col: str, shift_expr: str, shift_dates: bool) -> str:
    if not shift_dates:
        return date_col
    return (
        f"CASE WHEN {date_col} IS NULL THEN NULL "
        f"ELSE CAST({date_col} + CAST({shift_expr} AS INTEGER) AS DATE) END"
    )


def build_clean_staging_db(
    con: duckdb.DuckDBPyConnection,
    out_dir: Path,
    as_of_date: date,
    duckdb_version: str,
    secret_file: Path | None = None,
    shift_dates: bool = True,
) -> PrivacyResult:
    """Materialize de-identified tables into a fresh <out>/clean.duckdb.tmp attached as clean_out."""
    secret, secret_source = resolve_hmac_secret(out_dir=out_dir, secret_file=secret_file)

    clean_tmp = out_dir / CLEAN_DB_TMP_FILENAME
    clean_tmp_wal = out_dir / f"{CLEAN_DB_TMP_FILENAME}.wal"
    for stale in (clean_tmp, clean_tmp_wal):
        if stale.exists():
            stale.unlink()

    # Build distinct identifier lookup tables over norm_* only.
    patient_ids = _fetch_distinct_nonblank(
        con,
        f'SELECT DISTINCT TRIM("Id") FROM {PATIENTS_SPEC.norm_table} '
        'WHERE "Id" IS NOT NULL AND TRIM("Id") != \'\'',
    )
    ssn_vals = _fetch_distinct_nonblank(
        con,
        f'SELECT DISTINCT TRIM("SSN") FROM {PATIENTS_SPEC.norm_table} '
        'WHERE "SSN" IS NOT NULL AND TRIM("SSN") != \'\'',
    )
    drivers_vals = _fetch_distinct_nonblank(
        con,
        f'SELECT DISTINCT TRIM("DRIVERS") FROM {PATIENTS_SPEC.norm_table} '
        'WHERE "DRIVERS" IS NOT NULL AND TRIM("DRIVERS") != \'\'',
    )
    passport_vals = _fetch_distinct_nonblank(
        con,
        f'SELECT DISTINCT TRIM("PASSPORT") FROM {PATIENTS_SPEC.norm_table} '
        'WHERE "PASSPORT" IS NOT NULL AND TRIM("PASSPORT") != \'\'',
    )
    name_expr = (
        "NULLIF(concat_ws(' ', "
        'NULLIF(TRIM("PREFIX"), \'\'), '
        'NULLIF(TRIM("FIRST"), \'\'), '
        'NULLIF(TRIM("LAST"), \'\'), '
        'NULLIF(TRIM("SUFFIX"), \'\')), \'\')'
    )
    name_vals = _fetch_distinct_nonblank(
        con,
        f"SELECT DISTINCT {name_expr} FROM {PATIENTS_SPEC.norm_table} "
        f"WHERE {name_expr} IS NOT NULL",
    )
    address_vals = _fetch_distinct_nonblank(
        con,
        f'SELECT DISTINCT TRIM("ADDRESS") FROM {PATIENTS_SPEC.norm_table} '
        'WHERE "ADDRESS" IS NOT NULL AND TRIM("ADDRESS") != \'\'',
    )
    encounter_vals = _fetch_distinct_nonblank(
        con,
        f"""
        SELECT DISTINCT TRIM("ENCOUNTER") FROM {CONDITIONS_SPEC.norm_table}
        WHERE "ENCOUNTER" IS NOT NULL AND TRIM("ENCOUNTER") != ''
        UNION
        SELECT DISTINCT TRIM("ENCOUNTER") FROM {MEDICATIONS_SPEC.norm_table}
        WHERE "ENCOUNTER" IS NOT NULL AND TRIM("ENCOUNTER") != ''
        UNION
        SELECT DISTINCT TRIM("ENCOUNTER") FROM {OBSERVATIONS_SPEC.norm_table}
        WHERE "ENCOUNTER" IS NOT NULL AND TRIM("ENCOUNTER") != ''
        """,
    )
    payer_vals = _fetch_distinct_nonblank(
        con,
        f'SELECT DISTINCT TRIM("PAYER") FROM {MEDICATIONS_SPEC.norm_table} '
        'WHERE "PAYER" IS NOT NULL AND TRIM("PAYER") != \'\'',
    )

    _create_token_lookup(con, "_s4_tok_patient", "patient", secret, patient_ids)
    _create_token_lookup(con, "_s4_tok_ssn", "ssn", secret, ssn_vals)
    _create_token_lookup(con, "_s4_tok_drivers", "drivers", secret, drivers_vals)
    _create_token_lookup(con, "_s4_tok_passport", "passport", secret, passport_vals)
    _create_token_lookup(con, "_s4_tok_name", "name", secret, name_vals)
    _create_token_lookup(con, "_s4_tok_address", "address", secret, address_vals)
    _create_token_lookup(con, "_s4_tok_encounter", "encounter", secret, encounter_vals)
    _create_token_lookup(con, "_s4_tok_payer", "payer", secret, payer_vals)

    if patient_ids:
        shifts = [
            compute_shift_days(secret, pid) if shift_dates else 0
            for pid in patient_ids
        ]
        con.execute(
            "CREATE TEMP TABLE _s4_patient_shifts AS "
            "SELECT unnest(?::VARCHAR[]) AS raw_id, unnest(?::INTEGER[]) AS shift_days",
            [patient_ids, shifts],
        )
    else:
        con.execute("CREATE TEMP TABLE _s4_patient_shifts (raw_id VARCHAR, shift_days INTEGER)")

    con.execute(f"ATTACH {quote_literal(clean_tmp.resolve().as_posix())} AS clean_out")

    # 1. clean_out.patients
    p_birth = _shift_date_sql("p.birth_date", "ps.shift_days", shift_dates)
    p_death = _shift_date_sql("p.death_date", "ps.shift_days", shift_dates)
    p_age_as_of = _age_at_event_sql(
        "p.birth_date",
        f"CAST({quote_literal(as_of_date.isoformat())} AS DATE)",
    )
    p_name_join = (
        "NULLIF(concat_ws(' ', "
        'NULLIF(TRIM(p."PREFIX"), \'\'), '
        'NULLIF(TRIM(p."FIRST"), \'\'), '
        'NULLIF(TRIM(p."LAST"), \'\'), '
        'NULLIF(TRIM(p."SUFFIX"), \'\')), \'\')'
    )
    con.execute(
        f"""
        CREATE TABLE clean_out.patients AS
        SELECT
            pt.token AS patient_token,
            st.token AS ssn_token,
            dt.token AS drivers_token,
            past.token AS passport_token,
            nt.token AS name_token,
            addr_t.token AS address_token,
            {p_birth} AS birth_date,
            {p_death} AS death_date,
            {p_age_as_of} AS age_at_as_of
        FROM {PATIENTS_SPEC.norm_table} p
        JOIN _s4_tok_patient pt ON TRIM(p."Id") = pt.raw_val
        LEFT JOIN _s4_tok_ssn st ON NULLIF(TRIM(p."SSN"), '') = st.raw_val
        LEFT JOIN _s4_tok_drivers dt ON NULLIF(TRIM(p."DRIVERS"), '') = dt.raw_val
        LEFT JOIN _s4_tok_passport past ON NULLIF(TRIM(p."PASSPORT"), '') = past.raw_val
        LEFT JOIN _s4_tok_name nt ON {p_name_join} = nt.raw_val
        LEFT JOIN _s4_tok_address addr_t ON NULLIF(TRIM(p."ADDRESS"), '') = addr_t.raw_val
        LEFT JOIN _s4_patient_shifts ps ON TRIM(p."Id") = ps.raw_id
        ORDER BY patient_token NULLS LAST
        """
    )

    # Deduplicated unshifted birth_date lookup (norm_patients is already unique by Id post-V2+N2).
    con.execute(
        f"""
        CREATE TEMP TABLE _s4_patient_births AS
        SELECT TRIM("Id") AS raw_id, birth_date
        FROM {PATIENTS_SPEC.norm_table}
        """
    )

    # 2. clean_out.conditions (keep DESCRIPTION only when held by >= SUPPRESSION_THRESHOLD patients)
    con.execute(
        f"""
        CREATE TEMP TABLE _s4_cond_desc_allow AS
        SELECT "CODE" AS code, "DESCRIPTION" AS description
        FROM {CONDITIONS_SPEC.norm_table}
        WHERE "CODE" IS NOT NULL
          AND "DESCRIPTION" IS NOT NULL
          AND TRIM("DESCRIPTION") != ''
        GROUP BY "CODE", "DESCRIPTION"
        HAVING COUNT(DISTINCT TRIM("PATIENT")) >= ?
        """,
        [SUPPRESSION_THRESHOLD],
    )
    c_start = _shift_date_sql("c.start_date", "ps.shift_days", shift_dates)
    c_stop = _shift_date_sql("c.stop_date", "ps.shift_days", shift_dates)
    c_age = _age_at_event_sql("pb.birth_date", "c.start_date")
    con.execute(
        f"""
        CREATE TABLE clean_out.conditions AS
        SELECT
            pt.token AS patient_token,
            et.token AS encounter_token,
            c."CODE" AS code,
            CASE WHEN cd.code IS NOT NULL THEN c."DESCRIPTION" ELSE NULL END AS description,
            {c_start} AS start_date,
            {c_stop} AS stop_date,
            {c_age} AS age_at_event
        FROM {CONDITIONS_SPEC.norm_table} c
        JOIN _s4_tok_patient pt ON TRIM(c."PATIENT") = pt.raw_val
        JOIN _s4_patient_births pb ON TRIM(c."PATIENT") = pb.raw_id
        LEFT JOIN _s4_cond_desc_allow cd
               ON c."CODE" = cd.code AND c."DESCRIPTION" = cd.description
        LEFT JOIN _s4_tok_encounter et ON NULLIF(TRIM(c."ENCOUNTER"), '') = et.raw_val
        LEFT JOIN _s4_patient_shifts ps ON TRIM(c."PATIENT") = ps.raw_id
        ORDER BY
            patient_token NULLS LAST,
            start_date NULLS LAST,
            code NULLS LAST,
            stop_date NULLS LAST,
            encounter_token NULLS LAST
        """
    )

    # 3. clean_out.medications (keep ingredient only if in RxNorm lexicon or held by >= SUPPRESSION_THRESHOLD patients)
    lexicon_ings = sorted(
        {
            ing
            for entry in load_rxnorm_lookup().values()
            for ing in entry["generic_ingredients"]  # type: ignore[attr-defined]
        }
    )
    if lexicon_ings:
        con.execute(
            "CREATE TEMP TABLE _s4_rxnorm_lexicon AS SELECT unnest(?::VARCHAR[]) AS ing",
            [lexicon_ings],
        )
    else:
        con.execute("CREATE TEMP TABLE _s4_rxnorm_lexicon (ing VARCHAR)")

    con.execute(
        f"""
        CREATE TEMP TABLE _s4_med_ing_allow AS
        WITH ing_patients AS (
            SELECT TRIM(t.ing) AS ing, COUNT(DISTINCT TRIM(m."PATIENT")) AS pat_cnt
            FROM {MEDICATIONS_SPEC.norm_table} m
            CROSS JOIN UNNEST(m.generic_ingredients) AS t(ing)
            WHERE t.ing IS NOT NULL AND TRIM(t.ing) != ''
            GROUP BY TRIM(t.ing)
        )
        SELECT ip.ing
        FROM ing_patients ip
        LEFT JOIN _s4_rxnorm_lexicon lex ON ip.ing = lex.ing
        WHERE lex.ing IS NOT NULL OR ip.pat_cnt >= ?
        """,
        [SUPPRESSION_THRESHOLD],
    )
    con.execute(
        f"""
        CREATE TEMP TABLE _s4_med_filtered_ings AS
        SELECT
            m.source_row_num,
            LIST(DISTINCT TRIM(t.ing) ORDER BY TRIM(t.ing)) AS kept_ingredients
        FROM {MEDICATIONS_SPEC.norm_table} m
        CROSS JOIN UNNEST(m.generic_ingredients) AS t(ing)
        JOIN _s4_med_ing_allow a ON TRIM(t.ing) = a.ing
        GROUP BY m.source_row_num
        """
    )

    m_start = _shift_date_sql("m.start_date", "ps.shift_days", shift_dates)
    m_stop = _shift_date_sql("m.stop_date", "ps.shift_days", shift_dates)
    m_age = _age_at_event_sql("pb.birth_date", "m.start_date")
    con.execute(
        f"""
        CREATE TABLE clean_out.medications AS
        SELECT
            pt.token AS patient_token,
            et.token AS encounter_token,
            payt.token AS payer_token,
            TRIM(m."CODE") AS code,
            CASE
                WHEN fi.kept_ingredients IS NOT NULL AND len(fi.kept_ingredients) > 0
                THEN array_to_string(fi.kept_ingredients, ' + ')
                ELSE 'unknown'
            END AS generic_name,
            COALESCE(fi.kept_ingredients, CAST([] AS VARCHAR[])) AS generic_ingredients,
            CASE
                WHEN fi.kept_ingredients IS NOT NULL AND len(fi.kept_ingredients) > 0
                THEN m.drug_norm_tier
                ELSE {quote_literal(TIER_UNKNOWN)}
            END AS drug_norm_tier,
            {m_start} AS start_date,
            {m_stop} AS stop_date,
            {m_age} AS age_at_event
        FROM {MEDICATIONS_SPEC.norm_table} m
        JOIN _s4_tok_patient pt ON TRIM(m."PATIENT") = pt.raw_val
        JOIN _s4_patient_births pb ON TRIM(m."PATIENT") = pb.raw_id
        LEFT JOIN _s4_med_filtered_ings fi ON m.source_row_num = fi.source_row_num
        LEFT JOIN _s4_tok_encounter et ON NULLIF(TRIM(m."ENCOUNTER"), '') = et.raw_val
        LEFT JOIN _s4_tok_payer payt ON NULLIF(TRIM(m."PAYER"), '') = payt.raw_val
        LEFT JOIN _s4_patient_shifts ps ON TRIM(m."PATIENT") = ps.raw_id
        ORDER BY
            patient_token NULLS LAST,
            start_date NULLS LAST,
            code NULLS LAST,
            stop_date NULLS LAST,
            encounter_token NULLS LAST
        """
    )

    # 4. clean_out.observations (keep DESCRIPTION and text VALUE only when held by >= SUPPRESSION_THRESHOLD patients)
    con.execute(
        f"""
        CREATE TEMP TABLE _s4_obs_desc_allow AS
        SELECT TRIM("CODE") AS code, "DESCRIPTION" AS description
        FROM {OBSERVATIONS_SPEC.norm_table}
        WHERE "CODE" IS NOT NULL
          AND "DESCRIPTION" IS NOT NULL
          AND TRIM("DESCRIPTION") != ''
        GROUP BY TRIM("CODE"), "DESCRIPTION"
        HAVING COUNT(DISTINCT TRIM("PATIENT")) >= ?
        """,
        [SUPPRESSION_THRESHOLD],
    )
    con.execute(
        f"""
        CREATE TEMP TABLE _s4_obs_text_allow AS
        SELECT TRIM("CODE") AS code, TRIM("VALUE") AS value_text
        FROM {OBSERVATIONS_SPEC.norm_table}
        WHERE NOT is_numeric
          AND "CODE" IS NOT NULL
          AND "VALUE" IS NOT NULL
          AND TRIM("VALUE") != ''
        GROUP BY TRIM("CODE"), TRIM("VALUE")
        HAVING COUNT(DISTINCT TRIM("PATIENT")) >= ?
        """,
        [SUPPRESSION_THRESHOLD],
    )
    o_date = _shift_date_sql("o.obs_date", "ps.shift_days", shift_dates)
    o_age = _age_at_event_sql("pb.birth_date", "o.obs_date")
    con.execute(
        f"""
        CREATE TABLE clean_out.observations AS
        SELECT
            pt.token AS patient_token,
            et.token AS encounter_token,
            TRIM(o."CODE") AS code,
            CASE WHEN od.code IS NOT NULL THEN o."DESCRIPTION" ELSE NULL END AS description,
            o."TYPE" AS type,
            o.is_numeric,
            o.canonical_value,
            CASE WHEN NOT o.is_numeric AND ov.code IS NOT NULL THEN TRIM(o."VALUE") ELSE NULL END AS value_text,
            o.canonical_unit,
            o.unit_norm_rule,
            {o_date} AS obs_date,
            {o_age} AS age_at_event
        FROM {OBSERVATIONS_SPEC.norm_table} o
        JOIN _s4_tok_patient pt ON TRIM(o."PATIENT") = pt.raw_val
        JOIN _s4_patient_births pb ON TRIM(o."PATIENT") = pb.raw_id
        LEFT JOIN _s4_obs_desc_allow od
               ON TRIM(o."CODE") = od.code AND o."DESCRIPTION" = od.description
        LEFT JOIN _s4_obs_text_allow ov
               ON TRIM(o."CODE") = ov.code AND TRIM(o."VALUE") = ov.value_text
        LEFT JOIN _s4_tok_encounter et ON NULLIF(TRIM(o."ENCOUNTER"), '') = et.raw_val
        LEFT JOIN _s4_patient_shifts ps ON TRIM(o."PATIENT") = ps.raw_id
        ORDER BY
            patient_token NULLS LAST,
            obs_date NULLS LAST,
            code NULLS LAST,
            encounter_token NULLS LAST,
            is_numeric NULLS LAST,
            canonical_value NULLS LAST
        """
    )

    # 5. clean_out.audit
    con.execute(
        """
        CREATE TABLE clean_out.audit AS
        SELECT
            audit_id,
            source_file,
            source_row_num,
            rule_code,
            action,
            column_name,
            reason
        FROM audit
        ORDER BY audit_id
        """
    )

    # 6. clean_out.run_metadata (strictly non-PII, deterministic metadata)
    meta_rows = sorted(
        [
            ("as_of", as_of_date.isoformat()),
            ("dates_shifted", "true" if shift_dates else "false"),
            ("duckdb_version", duckdb_version),
            ("secret_source", secret_source),
        ],
        key=lambda item: item[0],
    )
    con.execute("CREATE TABLE clean_out.run_metadata (key VARCHAR, value VARCHAR)")
    con.executemany("INSERT INTO clean_out.run_metadata VALUES (?, ?)", meta_rows)

    for tmp_tbl in (
        "_s4_tok_patient",
        "_s4_tok_ssn",
        "_s4_tok_drivers",
        "_s4_tok_passport",
        "_s4_tok_name",
        "_s4_tok_address",
        "_s4_tok_encounter",
        "_s4_tok_payer",
        "_s4_patient_shifts",
        "_s4_patient_births",
        "_s4_cond_desc_allow",
        "_s4_rxnorm_lexicon",
        "_s4_med_ing_allow",
        "_s4_med_filtered_ings",
        "_s4_obs_desc_allow",
        "_s4_obs_text_allow",
    ):
        con.execute(f"DROP TABLE IF EXISTS {tmp_tbl}")

    return PrivacyResult(
        clean_tmp_path=clean_tmp,
        dates_shifted=shift_dates,
        secret_source=secret_source,
    )
