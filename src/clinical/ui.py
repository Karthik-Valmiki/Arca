"""Self-contained minimalist Researcher Search Page served at GET /."""

from __future__ import annotations

SEARCH_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Arca - Clinical Cohort Search</title>
  <style>
    :root {
      --bg: #fafaf9;
      --surface: #ffffff;
      --border: #e5e5e5;
      --border-strong: #d4d4d4;
      --ink: #111111;
      --ink-secondary: #525252;
      --ink-muted: #737373;
      --accent: #111111;
      --accent-hover: #262626;
      --result-bg: #f5f5f4;
      --error-bg: #fef2f2;
      --error-border: #fecaca;
      --error-ink: #991b1b;
    }

    * {
      box-sizing: border-box;
    }

    body {
      margin: 0;
      padding: 48px 20px 64px;
      background-color: var(--bg);
      color: var(--ink);
      font-family: system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      font-size: 15px;
      line-height: 1.55;
      -webkit-font-smoothing: antialiased;
    }

    main {
      max-width: 680px;
      margin: 0 auto;
    }

    header {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 12px;
      padding-bottom: 24px;
      margin-bottom: 28px;
      border-bottom: 1px solid var(--border);
    }

    .brand {
      margin: 0;
      font-size: 24px;
      font-weight: 600;
      letter-spacing: -0.02em;
    }

    .subtitle {
      margin: 4px 0 0;
      font-size: 14px;
      color: var(--ink-secondary);
    }

    .preset-btn {
      appearance: none;
      background: transparent;
      border: 1px solid var(--border-strong);
      border-radius: 3px;
      padding: 6px 12px;
      font-family: inherit;
      font-size: 13px;
      color: var(--ink-secondary);
      cursor: pointer;
      transition: border-color 0.15s ease, color 0.15s ease;
    }

    .preset-btn:hover {
      border-color: var(--ink);
      color: var(--ink);
    }

    .preset-btn:disabled {
      opacity: 0.6;
      cursor: wait;
    }

    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 28px;
    }

    .field-group {
      margin-bottom: 22px;
    }

    label {
      display: block;
      font-size: 12px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--ink-secondary);
      margin-bottom: 7px;
    }

    select,
    input[type="text"],
    input[type="number"] {
      width: 100%;
      padding: 9px 11px;
      font-family: inherit;
      font-size: 14px;
      color: var(--ink);
      background-color: var(--surface);
      border: 1px solid var(--border-strong);
      border-radius: 3px;
      outline: none;
      transition: border-color 0.15s ease;
    }

    select:focus,
    input[type="text"]:focus,
    input[type="number"]:focus {
      border-color: var(--ink);
    }

    .mono {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 13px;
    }

    .custom-wrap {
      margin-top: 8px;
    }

    .hidden {
      display: none;
    }

    .lab-row {
      display: grid;
      grid-template-columns: 110px 1fr 120px;
      gap: 10px;
      margin-top: 10px;
    }

    .checkbox-row {
      display: flex;
      align-items: flex-start;
      gap: 10px;
      margin-top: 6px;
      padding: 12px 14px;
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 3px;
    }

    .checkbox-row input[type="checkbox"] {
      margin-top: 3px;
      accent-color: var(--ink);
      cursor: pointer;
    }

    .checkbox-label {
      margin: 0;
      font-size: 14px;
      font-weight: 400;
      text-transform: none;
      letter-spacing: normal;
      color: var(--ink);
      cursor: pointer;
    }

    .actions {
      display: flex;
      align-items: center;
      gap: 12px;
      margin-top: 26px;
    }

    .submit-btn {
      appearance: none;
      background-color: var(--accent);
      color: #ffffff;
      border: 1px solid var(--accent);
      border-radius: 3px;
      padding: 10px 20px;
      font-family: inherit;
      font-size: 14px;
      font-weight: 500;
      cursor: pointer;
      transition: background-color 0.15s ease;
    }

    .submit-btn:hover {
      background-color: var(--accent-hover);
    }

    .submit-btn:disabled {
      opacity: 0.6;
      cursor: wait;
    }

    .reset-btn {
      appearance: none;
      background: transparent;
      color: var(--ink-secondary);
      border: 1px solid transparent;
      border-radius: 3px;
      padding: 10px 14px;
      font-family: inherit;
      font-size: 14px;
      cursor: pointer;
    }

    .reset-btn:hover {
      color: var(--ink);
    }

    .result-box {
      margin-top: 24px;
      padding: 18px 20px;
      background-color: var(--result-bg);
      border: 1px solid var(--border);
      border-radius: 3px;
      font-size: 16px;
      color: var(--ink);
    }

    .result-box.error {
      background-color: var(--error-bg);
      border-color: var(--error-border);
      color: var(--error-ink);
      font-size: 14px;
    }

    footer {
      margin-top: 28px;
      padding-top: 16px;
      border-top: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 13px;
      color: var(--ink-muted);
    }

    footer a {
      color: var(--ink-secondary);
      text-decoration: none;
      border-bottom: 1px solid var(--border-strong);
    }

    footer a:hover {
      color: var(--ink);
      border-bottom-color: var(--ink);
    }

    @media (max-width: 540px) {
      .lab-row {
        grid-template-columns: 1fr;
      }
    }
  </style>
</head>
<body>
  <main>
    <header>
      <div>
        <h1 class="brand">Arca</h1>
        <p class="subtitle">Privacy-preserving clinical cohort search</p>
      </div>
      <button type="button" class="preset-btn" id="presetBtn">
        Load primary research question
      </button>
    </header>

    <section class="card" aria-label="Cohort query builder">
      <form id="cohortForm">
        <div class="field-group">
          <label for="conditionSelect">Condition / Diagnosis</label>
          <select id="conditionSelect" name="conditionSelect">
            <option value="">Any condition (optional)</option>
            <option value="__custom__">Custom diagnosis code...</option>
          </select>
          <div id="customConditionWrap" class="custom-wrap hidden">
            <input
              type="text"
              id="customCondition"
              class="mono"
              placeholder="Enter diagnosis code"
              maxlength="32"
            />
          </div>
        </div>

        <div class="field-group">
          <label for="drugSelect">Medication / Drug ingredient</label>
          <select id="drugSelect" name="drugSelect">
            <option value="">Any medication (optional)</option>
            <option value="__custom__">Custom ingredient name...</option>
          </select>
          <div id="customDrugWrap" class="custom-wrap hidden">
            <input
              type="text"
              id="customDrug"
              class="mono"
              placeholder="Enter generic ingredient"
              maxlength="80"
            />
          </div>
        </div>

        <div class="field-group">
          <label for="labSelect">Lab test</label>
          <select id="labSelect" name="labSelect">
            <option value="">No lab filter (optional)</option>
            <option value="__custom__">Custom lab code...</option>
          </select>

          <div id="customLabWrap" class="custom-wrap hidden">
            <input
              type="text"
              id="customLabCode"
              class="mono"
              placeholder="Enter lab code"
              maxlength="32"
            />
          </div>

          <div id="labParamsWrap" class="lab-row hidden">
            <select id="labOperator" aria-label="Lab operator">
              <option value=">">&gt;</option>
              <option value=">=">&gt;=</option>
              <option value="<">&lt;</option>
              <option value="<=">&lt;=</option>
            </select>
            <input
              type="number"
              id="labValue"
              step="any"
              placeholder="Numeric value"
              aria-label="Lab numeric value"
            />
            <input
              type="text"
              id="labUnit"
              class="mono"
              placeholder="Unit (optional)"
              maxlength="32"
              aria-label="Lab unit"
            />
          </div>
        </div>

        <div class="field-group">
          <label for="minAge">Minimum age (years)</label>
          <input
            type="number"
            id="minAge"
            min="0"
            max="130"
            step="1"
            placeholder="Optional (0 to 130)"
          />
        </div>

        <div class="field-group">
          <div class="checkbox-row">
            <input type="checkbox" id="afterFirstDrug" />
            <label for="afterFirstDrug" class="checkbox-label">
              Only count lab results recorded after the patient's first prescription of the selected medication
            </label>
          </div>
        </div>

        <div class="actions">
          <button type="submit" class="submit-btn" id="submitBtn">Count patients</button>
          <button type="button" class="reset-btn" id="resetBtn">Reset</button>
        </div>
      </form>

      <div id="resultBox" class="result-box hidden" role="status" aria-live="polite"></div>
    </section>

    <footer>
      <span>Aggregate counts only. Small groups are withheld for patient privacy.</span>
      <a href="/docs">Developer API Reference</a>
    </footer>
  </main>

  <script>
    (function () {
      const form = document.getElementById("cohortForm");
      const conditionSelect = document.getElementById("conditionSelect");
      const customConditionWrap = document.getElementById("customConditionWrap");
      const customCondition = document.getElementById("customCondition");

      const drugSelect = document.getElementById("drugSelect");
      const customDrugWrap = document.getElementById("customDrugWrap");
      const customDrug = document.getElementById("customDrug");

      const labSelect = document.getElementById("labSelect");
      const customLabWrap = document.getElementById("customLabWrap");
      const customLabCode = document.getElementById("customLabCode");
      const labParamsWrap = document.getElementById("labParamsWrap");
      const labOperator = document.getElementById("labOperator");
      const labValue = document.getElementById("labValue");
      const labUnit = document.getElementById("labUnit");

      const minAge = document.getElementById("minAge");
      const afterFirstDrug = document.getElementById("afterFirstDrug");
      const submitBtn = document.getElementById("submitBtn");
      const resetBtn = document.getElementById("resetBtn");
      const presetBtn = document.getElementById("presetBtn");
      const resultBox = document.getElementById("resultBox");

      function syncConditionVisibility() {
        customConditionWrap.classList.toggle("hidden", conditionSelect.value !== "__custom__");
      }

      function syncDrugVisibility() {
        customDrugWrap.classList.toggle("hidden", drugSelect.value !== "__custom__");
      }

      function syncLabVisibility() {
        const val = labSelect.value;
        const hasLab = val !== "";
        customLabWrap.classList.toggle("hidden", val !== "__custom__");
        labParamsWrap.classList.toggle("hidden", !hasLab);
        if (val && val !== "__custom__") {
          const opt = labSelect.options[labSelect.selectedIndex];
          labUnit.value = opt.getAttribute("data-unit") || "";
        } else if (!hasLab) {
          labUnit.value = "";
          labValue.value = "";
        }
      }

      function showResult(text, isError) {
        resultBox.textContent = text;
        resultBox.classList.remove("hidden", "error");
        if (isError) {
          resultBox.classList.add("error");
        }
      }

      function insertBeforeCustom(selectEl, optionEl) {
        const customOpt = selectEl.querySelector('option[value="__custom__"]');
        if (customOpt) {
          selectEl.insertBefore(optionEl, customOpt);
        } else {
          selectEl.appendChild(optionEl);
        }
      }

      function titleCase(str) {
        if (!str) return "";
        return str.charAt(0).toUpperCase() + str.slice(1);
      }

      function selectOrCustom(selectEl, customInputEl, value) {
        if (!value) {
          selectEl.value = "";
          customInputEl.value = "";
          return;
        }
        const hasOption = Array.from(selectEl.options).some(function (opt) {
          return opt.value === value;
        });
        if (hasOption) {
          selectEl.value = value;
          customInputEl.value = "";
        } else {
          selectEl.value = "__custom__";
          customInputEl.value = value;
        }
      }

      async function loadCatalog() {
        try {
          const resp = await fetch("/catalog");
          if (!resp.ok) {
            return;
          }
          const catalog = await resp.json();

          if (Array.isArray(catalog.diagnoses)) {
            catalog.diagnoses.forEach(function (item) {
              const opt = document.createElement("option");
              opt.value = item.code;
              opt.textContent = item.description + " (" + item.code + ")";
              insertBeforeCustom(conditionSelect, opt);
            });
          }

          if (Array.isArray(catalog.drugs)) {
            catalog.drugs.forEach(function (ing) {
              const opt = document.createElement("option");
              opt.value = ing;
              opt.textContent = titleCase(ing);
              insertBeforeCustom(drugSelect, opt);
            });
          }

          if (Array.isArray(catalog.labs)) {
            catalog.labs.forEach(function (item) {
              const opt = document.createElement("option");
              opt.value = item.code;
              opt.textContent = item.unit
                ? item.description + " (" + item.code + ", " + item.unit + ")"
                : item.description + " (" + item.code + ")";
              if (item.unit) {
                opt.setAttribute("data-unit", item.unit);
              }
              insertBeforeCustom(labSelect, opt);
            });
          }
        } catch (err) {
          // Leave custom code fallbacks available if catalog fails to load.
        }
      }

      conditionSelect.addEventListener("change", syncConditionVisibility);
      drugSelect.addEventListener("change", syncDrugVisibility);
      labSelect.addEventListener("change", syncLabVisibility);

      presetBtn.addEventListener("click", async function () {
        presetBtn.disabled = true;
        try {
          const resp = await fetch("/query/research-question");
          if (!resp.ok) {
            showResult("Unable to load the primary research question.", true);
            return;
          }
          const data = await resp.json();
          const f = data.filters_applied || {};

          selectOrCustom(conditionSelect, customCondition, f.diagnosis_code || "");
          syncConditionVisibility();

          selectOrCustom(drugSelect, customDrug, f.drug_ingredient || "");
          syncDrugVisibility();

          selectOrCustom(labSelect, customLabCode, f.lab_code || "");
          syncLabVisibility();

          if (f.lab_operator) {
            labOperator.value = f.lab_operator;
          }
          if (f.lab_value !== undefined && f.lab_value !== null) {
            labValue.value = String(f.lab_value);
          }
          if (f.lab_unit) {
            labUnit.value = f.lab_unit;
          }
          minAge.value = f.min_age !== undefined && f.min_age !== null ? String(f.min_age) : "";
          afterFirstDrug.checked = Boolean(f.lab_after_first_drug);
          resultBox.classList.add("hidden");
        } catch (err) {
          showResult("Unable to reach the Arca query service.", true);
        } finally {
          presetBtn.disabled = false;
        }
      });

      resetBtn.addEventListener("click", function () {
        form.reset();
        syncConditionVisibility();
        syncDrugVisibility();
        syncLabVisibility();
        resultBox.classList.add("hidden");
      });

      form.addEventListener("submit", async function (event) {
        event.preventDefault();

        const diagnosisCode = conditionSelect.value === "__custom__"
          ? customCondition.value.trim()
          : conditionSelect.value.trim();

        const drugIngredient = drugSelect.value === "__custom__"
          ? customDrug.value.trim()
          : drugSelect.value.trim();

        const labCode = labSelect.value === "__custom__"
          ? customLabCode.value.trim()
          : labSelect.value.trim();

        if (!diagnosisCode && !drugIngredient && !labCode) {
          showResult("Please select at least one condition, medication, or lab criterion.", true);
          return;
        }

        if (afterFirstDrug.checked && !drugIngredient) {
          showResult("Please select a medication when filtering lab results after first prescription.", true);
          return;
        }

        const payload = {};
        if (diagnosisCode) {
          payload.diagnosis_code = diagnosisCode;
        }
        if (drugIngredient) {
          payload.drug_ingredient = drugIngredient;
        }
        if (minAge.value.trim() !== "") {
          const parsedAge = Number(minAge.value.trim());
          if (!Number.isInteger(parsedAge) || parsedAge < 0 || parsedAge > 130) {
            showResult("Minimum age must be a whole number between 0 and 130.", true);
            return;
          }
          payload.min_age = parsedAge;
        }
        if (labCode) {
          if (labValue.value.trim() === "") {
            showResult("Please enter a numeric threshold for the selected lab test.", true);
            return;
          }
          const parsedVal = Number(labValue.value.trim());
          if (!Number.isFinite(parsedVal)) {
            showResult("Lab threshold must be a valid number.", true);
            return;
          }
          const labObj = {
            code: labCode,
            operator: labOperator.value,
            value: parsedVal,
            after_first_drug: afterFirstDrug.checked
          };
          if (labUnit.value.trim() !== "") {
            labObj.unit = labUnit.value.trim();
          }
          payload.lab = labObj;
        }

        submitBtn.disabled = true;
        try {
          const resp = await fetch("/query/count", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
          });

          if (!resp.ok) {
            showResult("Unable to run query. Please review your selected criteria.", true);
            return;
          }

          const data = await resp.json();
          if (data.suppressed) {
            showResult(data.reason || "Count withheld to protect patient privacy.", false);
          } else {
            const noun = data.patient_count === 1 ? "patient matches" : "patients match";
            showResult(data.patient_count.toLocaleString() + " " + noun + " your criteria.", false);
          }
        } catch (err) {
          showResult("Unable to reach the Arca query service.", true);
        } finally {
          submitBtn.disabled = false;
        }
      });

      loadCatalog();
    })();
  </script>
</body>
</html>
"""
