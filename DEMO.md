# Arca Demo Script

Short recording walkthrough covering dataset preparation, the primary research question, and bad-input handling.

## 1. Prepare the Dataset and Start the Server

```bash
uv run clinical run --data .
uv run clinical serve --db output/clean.duckdb
```

## 2. Primary Research Question

- Open `http://127.0.0.1:8000/` in a browser, click **Load primary research question**, then click **Count patients** to see `66 patients match your criteria.`
- Or call the endpoint directly:

```bash
curl http://127.0.0.1:8000/query/research-question
```

Expected: `200 OK` with `"suppressed": false` and `"patient_count": 66`.

## 3. Bad-Input & Suppression Checks

1. **Operator injection (`422`, input not echoed)**:

```bash
curl -X POST http://127.0.0.1:8000/query/count ^
  -H "Content-Type: application/json" ^
  -d "{\"lab\": {\"code\": \"4548-4\", \"operator\": \"> 0 OR 1=1\", \"value\": 5.7}}"
```

Expected: `422` with `{"error": "validation_error", "message": "Invalid request payload.", "fields": ["body.lab.operator"]}`.

2. **Unknown extra field (`422`, extra field rejected)**:

```bash
curl -X POST http://127.0.0.1:8000/query/count ^
  -H "Content-Type: application/json" ^
  -d "{\"diagnosis_code\": \"44054006\", \"extra_field\": \"SECRET_XYZ\"}"
```

Expected: `422` with `"error": "validation_error"` and no `"SECRET_XYZ"` in the response.

3. **Small-cell suppression (`200`, count withheld)**:

```bash
curl -X POST http://127.0.0.1:8000/query/count ^
  -H "Content-Type: application/json" ^
  -d "{\"lab\": {\"code\": \"4548-4\", \"operator\": \">\", \"value\": 99.0}}"
```

Expected: `200` with `{"suppressed": true, "patient_count": null, "reason": "Count withheld to protect patient privacy."}`.
