# Clinical Dataset Profile (`coherent-clinical-data-csv`)

## 1. File Overview & Schema

| File | Size (MB) | Data Rows | Exact Row Duplicates | Columns |
|---|---:|---:|---:|---|
| `patients.csv` | 0.99 | 3,539 | 0 | `Id, BIRTHDATE, DEATHDATE, SSN, DRIVERS, PASSPORT, PREFIX, FIRST, LAST, SUFFIX, MAIDEN, MARITAL, RACE, ETHNICITY, GENDER, BIRTHPLACE, ADDRESS, CITY, STATE, COUNTY, ZIP, LAT, LON, HEALTHCARE_EXPENSES, HEALTHCARE_COVERAGE` |
| `conditions.csv` | 4.31 | 35,874 | 0 | `START, STOP, PATIENT, ENCOUNTER, CODE, DESCRIPTION` |
| `medications.csv` | 86.90 | 371,210 | 0 | `START, STOP, PATIENT, PAYER, ENCOUNTER, CODE, DESCRIPTION, BASE_COST, PAYER_COVERAGE, DISPENSES, TOTALCOST, REASONCODE, REASONDESCRIPTION` |
| `observations.csv` | 232.94 | 1,480,409 | 1,249 | `DATE, PATIENT, ENCOUNTER, CODE, DESCRIPTION, VALUE, UNITS, TYPE` |

**Non-zero blank/null counts per column:**
- `patients.csv`: `SUFFIX`: 3,477, `MAIDEN`: 2,424, `DEATHDATE`: 2,000, `ZIP`: 1,660, `MARITAL`: 292, `PASSPORT`: 104, `PREFIX`: 60, `DRIVERS`: 55
- `conditions.csv`: `STOP`: 22,007
- `medications.csv`: `REASONCODE`: 83,270, `REASONDESCRIPTION`: 83,270, `STOP`: 11,819
- `observations.csv`: `ENCOUNTER`: 69,531, `UNITS`: 51,831

## 2. Date & Timestamp Format Audit

| File | Column | Format Pattern | Row Count | Sample Values |
|---|---|---|---:|---|
| `patients.csv` | `BIRTHDATE` | `DDDD-DD-DD` | 3,539 | `1957-04-07`, `1975-08-16` |
| `patients.csv` | `DEATHDATE` | `DDDD-DD-DD` | 1,539 | `2015-04-09`, `1937-09-22` |
| `conditions.csv` | `START` | `DDDD-DD-DD` | 35,874 | `1991-06-23`, `2001-04-22` |
| `conditions.csv` | `STOP` | `DDDD-DD-DD` | 13,867 | `2011-09-15`, `2007-06-11` |
| `medications.csv` | `START` | `DDDD-DD-DDTDD:DD:DDZ` | 371,210 | `2003-04-27T10:01:56Z`, `2011-09-01T09:16:56Z` |
| `medications.csv` | `STOP` | `DDDD-DD-DDTDD:DD:DDZ` | 359,391 | `2011-09-15T09:16:56Z`, `1994-10-15T13:11:33Z` |
| `observations.csv` | `DATE` | `DDDD-DD-DDTDD:DD:DDZ` | 1,480,409 | `2012-05-06T08:57:56Z`, `2005-07-08T20:04:40Z` |

**Temporal & Validity Checks (calendar `YYYY-MM-DD` comparison):**
- Invalid/unparseable date strings: 0 across all files
- Future dates (`> 2026-12-28`): 0 across all files
- `patients.csv`: `DEATHDATE < BIRTHDATE` = 0
- `conditions.csv`: `STOP < START` = 0 (raw str: 0); `START < BIRTHDATE` = 0, `STOP < BIRTHDATE` = 0; `START > DEATHDATE` = 0, `STOP > DEATHDATE` = 0
- `medications.csv`: `STOP < START` = 70 (raw timestamp: 70); `START < BIRTHDATE` = 0, `STOP < BIRTHDATE` = 0; `START > DEATHDATE` = 141, `STOP > DEATHDATE` = 195
- `observations.csv`: `DATE < BIRTHDATE` = 0; `DATE > DEATHDATE` = 2,081

## 3. Referential Integrity & Duplicates

- Orphan `PATIENT` IDs (`conditions.csv`): 0
- Orphan `PATIENT` IDs (`medications.csv`): 0
- Orphan `PATIENT` IDs (`observations.csv`): 0
- `medications.csv` duplicate analysis: exact row duplicates = 0; same `(PATIENT, CODE, START, STOP)` duplicates = 93
- `observations.csv` duplicate analysis: exact row duplicates = 1,249; same `(PATIENT, DATE, CODE, VALUE, UNITS)` duplicates = 1,271

## 4. Medications Deep Dive (Focus: Metformin)

- Total rows containing `metformin` (case-insensitive): 28,065
- Unique patients with `metformin`: 215
- Metformin rows with blank `START`: 0

| `CODE` | `DESCRIPTION` | Row Count | Unique Patients |
|---|---|---:|---:|
| `860975` | `24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet` | 28,065 | 215 |

**Top 15 non-metformin `DESCRIPTION` patterns:**

| Rank | `CODE` | `DESCRIPTION` | Row Count |
|---:|---|---|---:|
| 1 | `314076` | `lisinopril 10 MG Oral Tablet` | 51,133 |
| 2 | `106892` | `insulin human  isophane 70 UNT/ML / Regular Insulin  Human 30 UNT/ML Injectable Suspension [Humulin]` | 42,284 |
| 3 | `310798` | `Hydrochlorothiazide 25 MG Oral Tablet` | 41,477 |
| 4 | `308136` | `amLODIPine 2.5 MG Oral Tablet` | 39,819 |
| 5 | `205923` | `1 ML Epoetin Alfa 4000 UNT/ML Injection [Epogen]` | 21,331 |
| 6 | `314231` | `Simvastatin 10 MG Oral Tablet` | 20,631 |
| 7 | `705129` | `Nitroglycerin 0.4 MG/ACTUAT Mucosal Spray` | 12,790 |
| 8 | `855332` | `Warfarin Sodium 5 MG Oral Tablet` | 11,181 |
| 9 | `197604` | `Digoxin 0.125 MG Oral Tablet` | 11,181 |
| 10 | `897718` | `Verapamil Hydrochloride 40 MG` | 10,821 |
| 11 | `312961` | `Simvastatin 20 MG Oral Tablet` | 9,909 |
| 12 | `197361` | `Amlodipine 5 MG Oral Tablet` | 9,093 |
| 13 | `309362` | `Clopidogrel 75 MG Oral Tablet` | 8,551 |
| 14 | `895994` | `120 ACTUAT Fluticasone propionate 0.044 MG/ACTUAT Metered Dose Inhaler` | 7,359 |
| 15 | `2123111` | `NDA020503 200 ACTUAT Albuterol 0.09 MG/ACTUAT Metered Dose Inhaler` | 7,359 |

## 5. Observations Deep Dive (Focus: HbA1c LOINC `4548-4` & Units)

- Total rows where `CODE == '4548-4'`: 31,234 (unique patients: 1,786)
- Numeric `VALUE` range for `4548-4`: min = `2.3`, max = `9.6`, non-numeric count = 0 (samples: [])

| `DESCRIPTION` | `UNITS` | `TYPE` | Row Count |
|---|---|---|---:|
| `Hemoglobin A1c/Hemoglobin.total in Blood` | `%` | `numeric` | 31,234 |

- Other LOINC codes with `A1c` or `Hemoglobin A1c` in `DESCRIPTION`: 0 distinct codes
- Lab `CODE`s with `> 1` distinct `UNITS` value: 5

| `CODE` | `DESCRIPTION` | Unit Breakdown |
|---|---|---|
| `33914-3` | `Estimated Glomerular Filtration Rate; Glomerular filtration rate/1.73 sq M.predicted` | {'mL/min/{1.73_m2}': 17164, 'mL/min': 14640} |
| `6768-6` | `Alkaline Phosphatase; Alkaline phosphatase [Enzymatic activity/volume] in Serum or Plasma` | {'U/L': 14574, '[iU]/L': 10} |
| `1742-6` | `ALT (Elevated); Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma` | {'U/L': 14574, '[iU]/L': 10} |
| `1920-8` | `AST (Elevated); Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma` | {'U/L': 14574, '[iU]/L': 10} |
| `10834-0` | `Globulin; Globulin [Mass/volume] in Serum by calculation` | {'g/L': 12773, 'g/dL': 10} |
- Blank `VALUE` rows in `observations.csv`: 0
- Blank `UNITS` rows in `observations.csv`: 51,831

## 6. Raw Baseline Sanity Check (No Cleaning Yet)

- Patients with condition `CODE == '44054006'` (any date): **382**
- Subset who also have any metformin row in `medications.csv`: **215**
- Subset aged `>= 18` on earliest metformin `START` calendar date:
  - Exact calendar Y/M/D check: **215**
  - `days / 365.25 >= 18` check: **215** (boundary differences: 0)
- Subset with `4548-4` numeric `VALUE > 5.7` after earliest metformin `START` date:
  - Strictly `obs_date > first_metformin_date` (exact age `>= 18`): **66** (with `days/365.25`: **66**)
  - Inclusive `obs_date >= first_metformin_date` (exact age `>= 18`): **70** (with `days/365.25`: **70**)
