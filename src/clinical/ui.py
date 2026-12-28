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
      padding: 40px 20px 64px;
      background-color: var(--bg);
      color: var(--ink);
      font-family: system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      font-size: 15px;
      line-height: 1.55;
      -webkit-font-smoothing: antialiased;
    }

    main {
      max-width: 760px;
      margin: 0 auto;
    }

    header {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 12px;
      padding-bottom: 22px;
      margin-bottom: 26px;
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

    .preset-btn,
    .small-btn {
      appearance: none;
      background: transparent;
      border: 1px solid var(--border-strong);
      border-radius: 3px;
      padding: 6px 11px;
      font-family: inherit;
      font-size: 12.5px;
      color: var(--ink-secondary);
      cursor: pointer;
      transition: border-color 0.15s ease, color 0.15s ease;
    }

    .preset-btn:hover,
    .small-btn:hover {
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
      padding: 26px;
    }

    .section {
      padding-bottom: 20px;
      margin-bottom: 20px;
      border-bottom: 1px solid var(--border);
    }

    .section:last-of-type {
      border-bottom: none;
      margin-bottom: 6px;
      padding-bottom: 6px;
    }

    .section-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 10px;
    }

    .section-title {
      font-size: 12px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--ink-secondary);
      margin: 0;
    }

    .section-controls {
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .match-select {
      width: auto;
      padding: 4px 8px;
      font-size: 12.5px;
    }

    label.field-label {
      display: block;
      font-size: 11.5px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--ink-muted);
      margin-bottom: 5px;
    }

    select,
    input[type="text"],
    input[type="number"] {
      width: 100%;
      padding: 8px 10px;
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

    .hidden {
      display: none;
    }

    .rows-stack {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }

    .item-row {
      display: flex;
      gap: 8px;
      align-items: flex-start;
    }

    .item-main {
      flex: 1;
      min-width: 0;
    }

    .custom-wrap {
      margin-top: 6px;
    }

    .remove-btn {
      appearance: none;
      background: transparent;
      border: 1px solid var(--border-strong);
      border-radius: 3px;
      padding: 8px 10px;
      font-size: 13px;
      line-height: 1;
      color: var(--ink-secondary);
      cursor: pointer;
    }

    .remove-btn:hover {
      border-color: var(--ink);
      color: var(--ink);
    }

    .lab-card {
      padding: 12px;
      border: 1px solid var(--border);
      border-radius: 3px;
      background: var(--bg);
    }

    .lab-top {
      display: flex;
      gap: 8px;
      align-items: flex-start;
    }

    .lab-grid {
      display: grid;
      grid-template-columns: 96px 1fr 120px;
      gap: 8px;
      margin-top: 8px;
    }

    .lab-timing-grid {
      display: grid;
      grid-template-columns: 1fr 150px;
      gap: 8px;
      margin-top: 8px;
    }

    .sub-block {
      margin-top: 12px;
    }

    .checkbox-row {
      display: flex;
      align-items: flex-start;
      gap: 9px;
      margin-top: 10px;
      padding: 9px 11px;
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 3px;
    }

    .lab-card .checkbox-row {
      background: var(--surface);
      margin-top: 8px;
      padding: 7px 10px;
    }

    .checkbox-row input[type="checkbox"] {
      margin-top: 3px;
      accent-color: var(--ink);
      cursor: pointer;
    }

    .checkbox-label {
      margin: 0;
      font-size: 13.5px;
      font-weight: 400;
      color: var(--ink);
      cursor: pointer;
    }

    .patient-grid {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 10px;
    }

    .actions {
      display: flex;
      align-items: center;
      gap: 12px;
      margin-top: 22px;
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
      margin-top: 22px;
      padding: 16px 18px;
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
      margin-top: 24px;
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

    @media (max-width: 620px) {
      .lab-grid,
      .lab-timing-grid,
      .patient-grid {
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
        <div class="section">
          <div class="section-head">
            <h2 class="section-title">Conditions / Diagnoses</h2>
            <div class="section-controls">
              <select id="conditionMatch" class="match-select" aria-label="Condition match mode">
                <option value="any">Match ANY (OR)</option>
                <option value="all">Match ALL (AND)</option>
              </select>
              <button type="button" class="small-btn" id="addConditionBtn">+ Add condition</button>
            </div>
          </div>
          <div id="conditionsContainer" class="rows-stack"></div>

          <div class="sub-block">
            <label class="field-label" for="excludeConditionSelect">Exclude condition (optional)</label>
            <select id="excludeConditionSelect">
              <option value="">None excluded</option>
              <option value="__custom__">Custom diagnosis code...</option>
            </select>
            <div id="excludeCustomWrap" class="custom-wrap hidden">
              <input
                type="text"
                id="excludeCustomCode"
                class="mono"
                placeholder="Enter excluded diagnosis code"
                maxlength="32"
              />
            </div>
          </div>
        </div>

        <div class="section">
          <div class="section-head">
            <h2 class="section-title">Medications / Drug Ingredients</h2>
            <div class="section-controls">
              <select id="drugMatch" class="match-select" aria-label="Medication match mode">
                <option value="any">Match ANY (OR)</option>
                <option value="all">Match ALL (AND)</option>
              </select>
              <button type="button" class="small-btn" id="addDrugBtn">+ Add medication</button>
            </div>
          </div>
          <div id="drugsContainer" class="rows-stack"></div>
          <div class="checkbox-row">
            <input type="checkbox" id="drugAfterDiagnosis" />
            <label for="drugAfterDiagnosis" class="checkbox-label">
              Medication started strictly after first matching condition
            </label>
          </div>
        </div>

        <div class="section">
          <div class="section-head">
            <h2 class="section-title">Lab Tests</h2>
            <div class="section-controls">
              <button type="button" class="small-btn" id="addLabBtn">+ Add lab</button>
            </div>
          </div>
          <div id="labsContainer" class="rows-stack"></div>
        </div>

        <div class="section">
          <div class="section-head">
            <h2 class="section-title">Patient Criteria</h2>
          </div>
          <div class="patient-grid">
            <div>
              <label class="field-label" for="minAge">Min age</label>
              <input type="number" id="minAge" min="0" max="130" step="1" placeholder="Optional" />
            </div>
            <div>
              <label class="field-label" for="maxAge">Max age</label>
              <input type="number" id="maxAge" min="0" max="130" step="1" placeholder="Optional" />
            </div>
            <div>
              <label class="field-label" for="ageBasis">Age evaluated at</label>
              <select id="ageBasis">
                <option value="event">First relevant event</option>
                <option value="as_of">Dataset as-of date</option>
              </select>
            </div>
            <div>
              <label class="field-label" for="vitalStatus">Vital status</label>
              <select id="vitalStatus">
                <option value="any">Any</option>
                <option value="alive">Alive</option>
                <option value="deceased">Deceased</option>
              </select>
            </div>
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
      const conditionMatch = document.getElementById("conditionMatch");
      const conditionsContainer = document.getElementById("conditionsContainer");
      const addConditionBtn = document.getElementById("addConditionBtn");
      const excludeConditionSelect = document.getElementById("excludeConditionSelect");
      const excludeCustomWrap = document.getElementById("excludeCustomWrap");
      const excludeCustomCode = document.getElementById("excludeCustomCode");

      const drugMatch = document.getElementById("drugMatch");
      const drugsContainer = document.getElementById("drugsContainer");
      const addDrugBtn = document.getElementById("addDrugBtn");
      const drugAfterDiagnosis = document.getElementById("drugAfterDiagnosis");

      const labsContainer = document.getElementById("labsContainer");
      const addLabBtn = document.getElementById("addLabBtn");

      const minAge = document.getElementById("minAge");
      const maxAge = document.getElementById("maxAge");
      const ageBasis = document.getElementById("ageBasis");
      const vitalStatus = document.getElementById("vitalStatus");

      const submitBtn = document.getElementById("submitBtn");
      const resetBtn = document.getElementById("resetBtn");
      const presetBtn = document.getElementById("presetBtn");
      const resultBox = document.getElementById("resultBox");

      let catalogData = { diagnoses: [], drugs: [], labs: [] };

      function titleCase(str) {
        if (!str) return "";
        return str.charAt(0).toUpperCase() + str.slice(1);
      }

      function showResult(text, isError) {
        resultBox.textContent = text;
        resultBox.classList.remove("hidden", "error");
        if (isError) {
          resultBox.classList.add("error");
        }
      }

      function populateConditionSelect(selectEl, emptyLabel) {
        const prev = selectEl.value;
        selectEl.innerHTML = "";
        const emptyOpt = document.createElement("option");
        emptyOpt.value = "";
        emptyOpt.textContent = emptyLabel;
        selectEl.appendChild(emptyOpt);

        catalogData.diagnoses.forEach(function (item) {
          const opt = document.createElement("option");
          opt.value = item.code;
          opt.textContent = item.description + " (" + item.code + ")";
          selectEl.appendChild(opt);
        });

        const customOpt = document.createElement("option");
        customOpt.value = "__custom__";
        customOpt.textContent = "Custom diagnosis code...";
        selectEl.appendChild(customOpt);

        if (prev && Array.from(selectEl.options).some(function (o) { return o.value === prev; })) {
          selectEl.value = prev;
        }
      }

      function populateDrugSelect(selectEl) {
        const prev = selectEl.value;
        selectEl.innerHTML = "";
        const emptyOpt = document.createElement("option");
        emptyOpt.value = "";
        emptyOpt.textContent = "Any medication (optional)";
        selectEl.appendChild(emptyOpt);

        catalogData.drugs.forEach(function (ing) {
          const opt = document.createElement("option");
          opt.value = ing;
          opt.textContent = titleCase(ing);
          selectEl.appendChild(opt);
        });

        const customOpt = document.createElement("option");
        customOpt.value = "__custom__";
        customOpt.textContent = "Custom ingredient name...";
        selectEl.appendChild(customOpt);

        if (prev && Array.from(selectEl.options).some(function (o) { return o.value === prev; })) {
          selectEl.value = prev;
        }
      }

      function populateLabSelect(selectEl) {
        const prev = selectEl.value;
        selectEl.innerHTML = "";
        const emptyOpt = document.createElement("option");
        emptyOpt.value = "";
        emptyOpt.textContent = "No lab filter (optional)";
        selectEl.appendChild(emptyOpt);

        catalogData.labs.forEach(function (item) {
          const opt = document.createElement("option");
          opt.value = item.code;
          opt.textContent = item.unit
            ? item.description + " (" + item.code + ", " + item.unit + ")"
            : item.description + " (" + item.code + ")";
          if (item.unit) {
            opt.setAttribute("data-unit", item.unit);
          }
          selectEl.appendChild(opt);
        });

        const customOpt = document.createElement("option");
        customOpt.value = "__custom__";
        customOpt.textContent = "Custom lab code...";
        selectEl.appendChild(customOpt);

        if (prev && Array.from(selectEl.options).some(function (o) { return o.value === prev; })) {
          selectEl.value = prev;
        }
      }

      function setSelectOrCustom(selectEl, customWrap, customInput, value) {
        if (!value) {
          selectEl.value = "";
          customInput.value = "";
          customWrap.classList.add("hidden");
          return;
        }
        const hasOpt = Array.from(selectEl.options).some(function (o) { return o.value === value; });
        if (hasOpt) {
          selectEl.value = value;
          customInput.value = "";
          customWrap.classList.add("hidden");
        } else {
          selectEl.value = "__custom__";
          customInput.value = value;
          customWrap.classList.remove("hidden");
        }
      }

      function addConditionRow(initialCode) {
        const row = document.createElement("div");
        row.className = "item-row";

        const main = document.createElement("div");
        main.className = "item-main";

        const sel = document.createElement("select");
        sel.className = "cond-select";
        sel.setAttribute("aria-label", "Condition or diagnosis");
        populateConditionSelect(sel, "Any condition (optional)");

        const customWrap = document.createElement("div");
        customWrap.className = "custom-wrap hidden";
        const customInput = document.createElement("input");
        customInput.type = "text";
        customInput.className = "mono cond-custom";
        customInput.placeholder = "Enter diagnosis code";
        customInput.maxLength = 32;
        customWrap.appendChild(customInput);

        sel.addEventListener("change", function () {
          customWrap.classList.toggle("hidden", sel.value !== "__custom__");
        });

        main.appendChild(sel);
        main.appendChild(customWrap);

        const rmBtn = document.createElement("button");
        rmBtn.type = "button";
        rmBtn.className = "remove-btn";
        rmBtn.textContent = "Remove";
        rmBtn.addEventListener("click", function () {
          if (conditionsContainer.children.length > 1) {
            row.remove();
          } else {
            setSelectOrCustom(sel, customWrap, customInput, "");
          }
        });

        row.appendChild(main);
        row.appendChild(rmBtn);
        conditionsContainer.appendChild(row);

        if (initialCode) {
          setSelectOrCustom(sel, customWrap, customInput, initialCode);
        }
      }

      function addDrugRow(initialDrug) {
        const row = document.createElement("div");
        row.className = "item-row";

        const main = document.createElement("div");
        main.className = "item-main";

        const sel = document.createElement("select");
        sel.className = "drug-select";
        sel.setAttribute("aria-label", "Medication or drug ingredient");
        populateDrugSelect(sel);

        const customWrap = document.createElement("div");
        customWrap.className = "custom-wrap hidden";
        const customInput = document.createElement("input");
        customInput.type = "text";
        customInput.className = "mono drug-custom";
        customInput.placeholder = "Enter generic ingredient";
        customInput.maxLength = 80;
        customWrap.appendChild(customInput);

        sel.addEventListener("change", function () {
          customWrap.classList.toggle("hidden", sel.value !== "__custom__");
        });

        main.appendChild(sel);
        main.appendChild(customWrap);

        const rmBtn = document.createElement("button");
        rmBtn.type = "button";
        rmBtn.className = "remove-btn";
        rmBtn.textContent = "Remove";
        rmBtn.addEventListener("click", function () {
          if (drugsContainer.children.length > 1) {
            row.remove();
          } else {
            setSelectOrCustom(sel, customWrap, customInput, "");
          }
        });

        row.appendChild(main);
        row.appendChild(rmBtn);
        drugsContainer.appendChild(row);

        if (initialDrug) {
          setSelectOrCustom(sel, customWrap, customInput, initialDrug);
        }
      }

      function addLabRow(initialLab) {
        const card = document.createElement("div");
        card.className = "lab-card";

        const top = document.createElement("div");
        top.className = "lab-top";

        const main = document.createElement("div");
        main.className = "item-main";

        const sel = document.createElement("select");
        sel.className = "lab-select";
        sel.setAttribute("aria-label", "Lab test");
        populateLabSelect(sel);

        const customWrap = document.createElement("div");
        customWrap.className = "custom-wrap hidden";
        const customInput = document.createElement("input");
        customInput.type = "text";
        customInput.className = "mono lab-custom";
        customInput.placeholder = "Enter lab code";
        customInput.maxLength = 32;
        customWrap.appendChild(customInput);

        main.appendChild(sel);
        main.appendChild(customWrap);

        const rmBtn = document.createElement("button");
        rmBtn.type = "button";
        rmBtn.className = "remove-btn";
        rmBtn.textContent = "Remove";
        rmBtn.addEventListener("click", function () {
          if (labsContainer.children.length > 1) {
            card.remove();
          } else {
            setSelectOrCustom(sel, customWrap, customInput, "");
            syncLabDetails();
          }
        });

        top.appendChild(main);
        top.appendChild(rmBtn);
        card.appendChild(top);

        const detailsWrap = document.createElement("div");
        detailsWrap.className = "hidden";

        const labGrid = document.createElement("div");
        labGrid.className = "lab-grid";

        const opSel = document.createElement("select");
        opSel.className = "lab-op";
        opSel.setAttribute("aria-label", "Lab operator");
        [">", ">=", "<", "<="].forEach(function (op) {
          const o = document.createElement("option");
          o.value = op;
          o.textContent = op;
          opSel.appendChild(o);
        });

        const valInput = document.createElement("input");
        valInput.type = "number";
        valInput.step = "any";
        valInput.className = "lab-val";
        valInput.placeholder = "Numeric value";
        valInput.setAttribute("aria-label", "Lab numeric value");

        const unitInput = document.createElement("input");
        unitInput.type = "text";
        unitInput.className = "mono lab-unit";
        unitInput.placeholder = "Unit (optional)";
        unitInput.maxLength = 32;
        unitInput.setAttribute("aria-label", "Lab unit");

        labGrid.appendChild(opSel);
        labGrid.appendChild(valInput);
        labGrid.appendChild(unitInput);

        const timingGrid = document.createElement("div");
        timingGrid.className = "lab-timing-grid";

        const anchorSel = document.createElement("select");
        anchorSel.className = "lab-anchor";
        anchorSel.setAttribute("aria-label", "Lab timing relative to medication");
        [
          { v: "none", t: "Any time" },
          { v: "first", t: "After first medication" },
          { v: "any", t: "After any medication" }
        ].forEach(function (item) {
          const o = document.createElement("option");
          o.value = item.v;
          o.textContent = item.t;
          anchorSel.appendChild(o);
        });

        const daysInput = document.createElement("input");
        daysInput.type = "number";
        daysInput.min = "1";
        daysInput.max = "3650";
        daysInput.step = "1";
        daysInput.className = "lab-days";
        daysInput.placeholder = "Within days";
        daysInput.disabled = true;
        daysInput.setAttribute("aria-label", "Within days after medication");

        anchorSel.addEventListener("change", function () {
          const enabled = anchorSel.value !== "none";
          daysInput.disabled = !enabled;
          if (!enabled) {
            daysInput.value = "";
          }
        });

        timingGrid.appendChild(anchorSel);
        timingGrid.appendChild(daysInput);

        const aliveRow = document.createElement("div");
        aliveRow.className = "checkbox-row";
        const aliveCb = document.createElement("input");
        aliveCb.type = "checkbox";
        aliveCb.className = "lab-alive";
        const aliveId = "labAlive_" + Math.random().toString(36).slice(2, 9);
        aliveCb.id = aliveId;
        const aliveLbl = document.createElement("label");
        aliveLbl.htmlFor = aliveId;
        aliveLbl.className = "checkbox-label";
        aliveLbl.textContent = "Patient alive at observation";
        aliveRow.appendChild(aliveCb);
        aliveRow.appendChild(aliveLbl);

        detailsWrap.appendChild(labGrid);
        detailsWrap.appendChild(timingGrid);
        detailsWrap.appendChild(aliveRow);
        card.appendChild(detailsWrap);

        function syncLabDetails() {
          const val = sel.value;
          const hasLab = val !== "";
          customWrap.classList.toggle("hidden", val !== "__custom__");
          detailsWrap.classList.toggle("hidden", !hasLab);
          if (val && val !== "__custom__") {
            const opt = sel.options[sel.selectedIndex];
            unitInput.value = opt.getAttribute("data-unit") || "";
          } else if (!hasLab) {
            unitInput.value = "";
            valInput.value = "";
            anchorSel.value = "none";
            daysInput.value = "";
            daysInput.disabled = true;
            aliveCb.checked = false;
          }
        }

        sel.addEventListener("change", syncLabDetails);
        labsContainer.appendChild(card);

        if (initialLab) {
          setSelectOrCustom(sel, customWrap, customInput, initialLab.code || "");
          syncLabDetails();
          if (initialLab.operator) opSel.value = initialLab.operator;
          if (initialLab.value !== undefined && initialLab.value !== null) {
            valInput.value = String(initialLab.value);
          }
          if (initialLab.unit !== undefined && initialLab.unit !== null) {
            unitInput.value = initialLab.unit;
          }
          const anchor = initialLab.drug_anchor || (initialLab.after_first_drug ? "first" : "none");
          anchorSel.value = anchor;
          daysInput.disabled = anchor === "none";
          if (initialLab.max_days_after_drug) {
            daysInput.value = String(initialLab.max_days_after_drug);
          }
          aliveCb.checked = Boolean(initialLab.alive_at_obs);
        }
      }

      function resetBuilder() {
        conditionsContainer.innerHTML = "";
        drugsContainer.innerHTML = "";
        labsContainer.innerHTML = "";
        addConditionRow("");
        addDrugRow("");
        addLabRow(null);
        conditionMatch.value = "any";
        drugMatch.value = "any";
        drugAfterDiagnosis.checked = false;
        setSelectOrCustom(excludeConditionSelect, excludeCustomWrap, excludeCustomCode, "");
        minAge.value = "";
        maxAge.value = "";
        ageBasis.value = "event";
        vitalStatus.value = "any";
        resultBox.classList.add("hidden");
      }

      excludeConditionSelect.addEventListener("change", function () {
        excludeCustomWrap.classList.toggle("hidden", excludeConditionSelect.value !== "__custom__");
      });

      addConditionBtn.addEventListener("click", function () {
        if (conditionsContainer.children.length < 20) {
          addConditionRow("");
        }
      });

      addDrugBtn.addEventListener("click", function () {
        if (drugsContainer.children.length < 10) {
          addDrugRow("");
        }
      });

      addLabBtn.addEventListener("click", function () {
        if (labsContainer.children.length < 10) {
          addLabRow(null);
        }
      });

      async function loadCatalog() {
        try {
          const resp = await fetch("/catalog");
          if (!resp.ok) {
            return;
          }
          const catalog = await resp.json();
          catalogData = {
            diagnoses: Array.isArray(catalog.diagnoses) ? catalog.diagnoses : [],
            drugs: Array.isArray(catalog.drugs) ? catalog.drugs : [],
            labs: Array.isArray(catalog.labs) ? catalog.labs : []
          };
          document.querySelectorAll(".cond-select").forEach(function (el) {
            populateConditionSelect(el, "Any condition (optional)");
          });
          populateConditionSelect(excludeConditionSelect, "None excluded");
          document.querySelectorAll(".drug-select").forEach(function (el) {
            populateDrugSelect(el);
          });
          document.querySelectorAll(".lab-select").forEach(function (el) {
            populateLabSelect(el);
          });
        } catch (err) {
          // Leave custom code fallbacks available if catalog fails to load.
        }
      }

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

          conditionsContainer.innerHTML = "";
          addConditionRow(f.diagnosis_code || "");
          conditionMatch.value = "any";
          setSelectOrCustom(excludeConditionSelect, excludeCustomWrap, excludeCustomCode, "");

          drugsContainer.innerHTML = "";
          addDrugRow(f.drug_ingredient || "");
          drugMatch.value = "any";
          drugAfterDiagnosis.checked = false;

          labsContainer.innerHTML = "";
          addLabRow(f.lab_code ? {
            code: f.lab_code,
            operator: f.lab_operator || ">",
            value: f.lab_value,
            unit: f.lab_unit || "",
            drug_anchor: f.lab_after_first_drug ? "first" : "none"
          } : null);

          minAge.value = f.min_age !== undefined && f.min_age !== null ? String(f.min_age) : "";
          maxAge.value = "";
          ageBasis.value = "event";
          vitalStatus.value = "any";
          resultBox.classList.add("hidden");
        } catch (err) {
          showResult("Unable to reach the Arca query service.", true);
        } finally {
          presetBtn.disabled = false;
        }
      });

      resetBtn.addEventListener("click", resetBuilder);

      form.addEventListener("submit", async function (event) {
        event.preventDefault();

        const diagCodes = [];
        conditionsContainer.querySelectorAll(".item-row").forEach(function (row) {
          const sel = row.querySelector(".cond-select");
          const custom = row.querySelector(".cond-custom");
          const val = sel.value === "__custom__" ? custom.value.trim() : sel.value.trim();
          if (val) diagCodes.push(val);
        });

        const exclVal = excludeConditionSelect.value === "__custom__"
          ? excludeCustomCode.value.trim()
          : excludeConditionSelect.value.trim();

        const drugList = [];
        drugsContainer.querySelectorAll(".item-row").forEach(function (row) {
          const sel = row.querySelector(".drug-select");
          const custom = row.querySelector(".drug-custom");
          const val = sel.value === "__custom__" ? custom.value.trim() : sel.value.trim();
          if (val) drugList.push(val);
        });

        const labList = [];
        let labError = null;
        labsContainer.querySelectorAll(".lab-card").forEach(function (card) {
          if (labError) return;
          const sel = card.querySelector(".lab-select");
          const custom = card.querySelector(".lab-custom");
          const code = sel.value === "__custom__" ? custom.value.trim() : sel.value.trim();
          if (!code) return;

          const valRaw = card.querySelector(".lab-val").value.trim();
          if (valRaw === "") {
            labError = "Please enter a numeric threshold for each selected lab test.";
            return;
          }
          const parsedVal = Number(valRaw);
          if (!Number.isFinite(parsedVal)) {
            labError = "Lab threshold must be a valid number.";
            return;
          }

          const anchor = card.querySelector(".lab-anchor").value;
          if (anchor !== "none" && drugList.length === 0) {
            labError = "Please select a medication when filtering labs after medication.";
            return;
          }

          const labObj = {
            code: code,
            operator: card.querySelector(".lab-op").value,
            value: parsedVal,
            drug_anchor: anchor,
            alive_at_obs: card.querySelector(".lab-alive").checked
          };
          const unitVal = card.querySelector(".lab-unit").value.trim();
          if (unitVal !== "") {
            labObj.unit = unitVal;
          }
          const daysRaw = card.querySelector(".lab-days").value.trim();
          if (daysRaw !== "") {
            const parsedDays = Number(daysRaw);
            if (!Number.isInteger(parsedDays) || parsedDays < 1 || parsedDays > 3650) {
              labError = "Within-days window must be a whole number between 1 and 3650.";
              return;
            }
            labObj.max_days_after_drug = parsedDays;
          }
          labList.push(labObj);
        });

        if (labError) {
          showResult(labError, true);
          return;
        }

        if (diagCodes.length === 0 && drugList.length === 0 && labList.length === 0) {
          showResult("Please select at least one condition, medication, or lab criterion.", true);
          return;
        }

        if (drugAfterDiagnosis.checked && (diagCodes.length === 0 || drugList.length === 0)) {
          showResult("Please select both a condition and a medication when requiring medication after diagnosis.", true);
          return;
        }

        const payload = {};
        if (diagCodes.length > 0) {
          payload.diagnosis_codes = diagCodes;
          payload.diagnosis_match = conditionMatch.value;
        }
        if (exclVal) {
          payload.exclude_diagnosis_codes = [exclVal];
        }
        if (drugList.length > 0) {
          payload.drug_ingredients = drugList;
          payload.drug_match = drugMatch.value;
          if (drugAfterDiagnosis.checked) {
            payload.drug_after_first_diagnosis = true;
          }
        }
        if (labList.length > 0) {
          payload.labs = labList;
        }

        if (minAge.value.trim() !== "") {
          const parsedMin = Number(minAge.value.trim());
          if (!Number.isInteger(parsedMin) || parsedMin < 0 || parsedMin > 130) {
            showResult("Minimum age must be a whole number between 0 and 130.", true);
            return;
          }
          payload.min_age = parsedMin;
        }
        if (maxAge.value.trim() !== "") {
          const parsedMax = Number(maxAge.value.trim());
          if (!Number.isInteger(parsedMax) || parsedMax < 0 || parsedMax > 130) {
            showResult("Maximum age must be a whole number between 0 and 130.", true);
            return;
          }
          payload.max_age = parsedMax;
        }
        if (payload.min_age !== undefined && payload.max_age !== undefined && payload.max_age < payload.min_age) {
          showResult("Maximum age must be greater than or equal to minimum age.", true);
          return;
        }
        payload.age_basis = ageBasis.value;
        payload.vital_status = vitalStatus.value;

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

      resetBuilder();
      loadCatalog();
    })();
  </script>
</body>
</html>
"""
