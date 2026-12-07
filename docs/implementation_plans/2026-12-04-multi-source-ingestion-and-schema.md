# Implementation Plan: Multi-Source Data Ingestion Pivot & Daily Health Schema

**Date:** 2026-12-04  
**Status:** Approved (Finalized 2026-12-05; synced to Slice 1 processed-first schema & Python stats layer 2026-12-06)  
**Supersedes:** [2026-11-29-apple-health-xml-loader.md](./2026-11-29-apple-health-xml-loader.md)

## Goal

Pivot the v0 ingestion and storage architecture away from Apple Health `export.xml` to five open, developer-friendly personal health data sources while keeping the local-first v0 stack intact (SQLite `health.db`, Ollama Text-to-SQL + Python stats, Streamlit + Plotly UI):

1. **Training & Supplements:** Google Sheet (supplements/medications log, cardio tabs, and weekly-matrix strength routine tabs).
2. **Physical & Mental Biomarkers:** Google Sheet (daily mental well-being, periodic body composition by source, tape body measurements, and lung exhalation).
3. **Habit Builder / Tracker:** Google Sheet (transposed daily habit matrix with inline category metadata).
4. **Sleep, Activity & Recovery:** Oura Ring via the Oura v2 REST API *(Slice 2 — raw + processed)*.
5. **Nutrition:** LoseIt full export CSV trimmed to `[start, end]`, or via Google Health / Health Connect for simplicity *(Slice 3, once sample is available)*.

**Vertical-Slice Rollout (Slice 1 — End-to-End Google Sheets Prototype First):**
- Deliver a complete working prototype using the **3 Google Sheets** first (Ingest → Store → Ollama + Python Stats → Streamlit/Plotly UI), then plug in **Oura Ring v2** (Slice 2, raw + processed) and **LoseIt / Google Health** (Slice 3) as clean vertical extensions.
- **Storage Principle:** Decide processed vs. raw per source/tab collaboratively — default to processed, analysis-ready signals for durable user-owned sources (Google Sheets, Google Health), and store raw + processed data for Oura Ring v2.
- Finalize the processed-first SQLite Option C schema (`src/db/schema.sql`: 8 base tables + continuous-spine `v_daily_summary`; `v_weekly_summary` deferred unless needed for performance).
- Build a Python Google Sheets API (`spreadsheets.values.batchGet`, `FORMATTED_VALUE`) ingestion library + CLI supporting inclusive `[start, end]` date bounding, local JSON snapshot caching (`--save-cache` / `--from-cache`), stdout printing (`--dry-run`) for manual WAI verification, and transactional idempotent persistence to `health.db` (`--db`).
- Pair guarded read-only Ollama Text-to-SQL (`src/llm/`) with a Python statistical analytics layer (`src/analytics/`: lagged influence, near-concurrent correlation, conditional habit lift) and a Streamlit/Plotly UI (`src/ui/`).
- Sync project docs (`design/overall_design.md`, `design/v0_system_architecture.md`, `AGENTS.md`).

---

## Proposal

### 1. Revised v0 Data Sources & Rollout

| Health Facet | Source | Ingestion & Storage Pattern | Granularity | Rollout |
| :--- | :--- | :--- | :--- | :--- |
| **Training & Supplements** | Google Sheet (multi-tab) | Direct Sheets API (`batchGet`, `FORMATTED_VALUE`) via Service Account + JSON cache; **processed** | Session/day (`strength_sessions`, `cardio_sessions`, `supplements_log`) | **Slice 1 (Now)** |
| **Physical & Mental Biomarkers** | Google Sheet (multi-tab) | Direct Sheets API (`batchGet`, `FORMATTED_VALUE`) via Service Account + JSON cache; **processed scores + measurements** | Mixed cadence (daily mental well-being, periodic body comp/tape/lung) | **Slice 1 (Now)** |
| **Habit Builder / Tracker** | Google Sheet (transposed matrix) | Direct Sheets API (`batchGet`, `FORMATTED_VALUE`) via Service Account + JSON cache; **processed** | Non-empty logged `(date, habit_name)` pairs | **Slice 1 (Now)** |
| **Sleep, Activity & Recovery** | Oura Ring v2 API | REST API (`[start, end]`) + JSON cache; **raw + processed** | Daily + raw payloads | **Slice 2** |
| **Nutrition** | LoseIt Export CSV *(or via Google Health)* | Streaming CSV reader trimmed to `[start, end]` *(or Google Health export/API)*; **processed** | Daily macro totals (`nutrition_daily`) | **Slice 3** |

### 2. Processed-First SQLite Option C Schema (`src/db/schema.sql`)

**Storage Engine:** SQLite (`health.db`) — zero-daemon single file, built into Python stdlib, <5 ms window-function queries at personal-health scale (~50k–200k rows over 10 years), strong primary-key/foreign-key integrity, and best-in-class Ollama Text-to-SQL accuracy.

**Slice 1 Base Facet Tables (`src/db/schema.sql`, initialized via `src/db/schema.py`):**
- `strength_sessions(date, routine_name, week_number, total_volume, total_expected_max_rpe_volume, avg_rpe)` — `PK (date, routine_name)`. Processed session-level summary (no `strength_sets` table): auto-discovers routine tabs (`Routine Period`, skipping templates & undated future weeks), uses full tab name as `routine_name`, parses `Week N (YYYY-MM-DD)`, and computes `avg_rpe` as the mean of logged set RPEs.
- `cardio_sessions(date, modality, session_idx, duration_sec, rpe)` — `PK (date, modality, session_idx)`. Unifies `Running`, `Jump Rope`, and `Cycling` (`'running'`, `'jump_rope'`, `'cycling'`) into processed duration and RPE.
- `supplements_log(date, item_name, dosage_value, dosage_unit)` — `PK (date, item_name)`. Tidy/long format; slash-delimited combo columns are split into 1 row per ingredient (summing matching-unit same-day duplicates and warning on unit mismatch).
- `mental_wellbeing_daily(date, emotion_regulation_score, food_noise_control_score, focus_score, endurance_score, general_mood_notes)` — `PK (date)`. Stores processed exponential integer scores translated at ingestion via `src/db/translators.py` (`'None' -> 1`, `'Missed it once or twice' -> 4`, `'Always' -> 16`, case-insensitive/trimmed, `NULL` on blank, warn on unknown) alongside `general_mood_notes` for Plotly date annotations.
- `body_composition(date, source, total_mass_kg, lean_mass_kg, fat_mass_kg, body_fat_pct, bone_mineral_content_kg, resting_metabolic_rate_kcal, comments)` — `PK (date, source)`. Keeps measurement modalities/devices separate, stores derived `body_fat_pct` (`fat_mass_kg / total_mass_kg * 100.0`) and `comments` (for Plotly date annotations), and is **intentionally excluded from `v_daily_summary`** so device baselines are never mixed.
- `body_measurements(date, neck_in, shoulder_in, chest_in, left_bicep_in, right_bicep_in, waist_in, hip_in, left_quad_in, left_calf_in, right_quad_in, right_calf_in)` — `PK (date)`. Stores all 11 raw tape measurements; skips the Goal row and derived "Diff to Goal" columns (no `body_measurement_goals` table).
- `lung_exhalation(date, peak_flow_l_min)` — `PK (date)`. Keeps daily max if multiple entries ever share a date.
- `habits_daily(date, habit_name, category, planned, completed)` — `PK (date, habit_name)`. Inline `category` (no separate `habits_catalog` table) and `BOOLEAN` `planned`/`completed` (`CHECK IN (0, 1)`). Skips derived trend tabs, `Mood` category rows, and empty cells; maps legacy `'TRUE'` and `'Planned, Done'` → `(1, 1)`, `'Planned, !Done'` → `(1, 0)`, `'!Planned, Done'` → `(0, 1)`.
- **Slice 2 & 3 Schema Extensions (Post-Prototype):** Raw + processed Oura Ring v2 tables and `nutrition_daily` will extend `src/db/schema.sql` and `v_daily_summary` once those slices begin.

**Denormalized Analytical View:**
- `v_daily_summary` *(1 row per calendar day)*: Anchored on a recursive `date_spine` from `MIN(date)` to `MAX(date)` across all 8 base tables so `LAG(..., X)` always equals `X` calendar days. Pre-aggregates all 1:N tables via CTEs to prevent join fan-out (`0` for quiet-day events, `NULL` for unmeasured ratings/metrics; computes `wellbeing_avg_score` and `habit_adherence_pct`; exposes `habits_done_list`, `habits_missed_list`, `vices_list` for Plotly hover tooltips; excludes `body_composition`).
- `v_weekly_summary` is **deferred** unless needed for performance.

**Idempotent `[start, end]` Persistence:**
- Within a single SQLite transaction per facet, delete existing rows inside the requested `[start, end]` bounds (or full table when unbounded) and insert the freshly parsed rows. Additions, edits, and cell deletions in Google Sheets propagate cleanly without duplicates.

### 3. Analytics & Visualization Layer (Slice 1 Prototype)

- **LLM + Guarded Read-Only SQL (`src/llm/`):** Schema-aware Ollama prompt builder exposing `v_daily_summary`, `body_composition` (source-filtered), and facet tables, paired with a guarded read-only SQLite executor blocking writes, DDL, and mutating PRAGMAs.
- **Python Statistical Analysis (`src/analytics/`):** Complements SQL retrieval with continuous-spine statistical helpers (zero-filling sparse event tables as needed):
  - Lagged influence (`t + X` days cross-correlation)
  - Near-concurrent correlation (`± 2` days rolling/window correlation)
  - Conditional habit lift ("Top Drivers" with sample size `n`)
- **Streamlit + Plotly UI (`src/ui/app.py`):** Natural-language prompt → Ollama → guarded SQLite + Python stats → interactive Plotly charts + data table, including date annotations (`general_mood_notes`, `body_composition.comments`), rich daily habit hover tooltips (`habits_done_list`, `habits_missed_list`, `vices_list`), aligned habit swimlane heatmap subplot, lag curve/scatter plot, and Top Drivers panel.

### 4. Privacy, Credentials & Package Layout

- `.gitignore` ignores `data/`, `secrets/`, `.env`, `*.xml`, `*.csv`, `*.xlsx`, `health.db`, `*service_account*.json`, and `.venv/`.
- `.env.example` documents required env vars (`GOOGLE_SERVICE_ACCOUNT_FILE`, `TRAINING_SHEET_ID`, `BIOMARKERS_SHEET_ID`, `HABITS_SHEET_ID`) with placeholder values only.
- Package modules (`HealthPanopticon` / `src/`):
  - `pyproject.toml`
  - `src/__init__.py`
  - `src/db/__init__.py`
  - `src/db/schema.sql` — finalized Slice 1 DDL (8 base tables + continuous-spine `v_daily_summary`).
  - `src/db/schema.py` — `get_connection` (`PRAGMA foreign_keys = ON`) and `init_db` executing `src/db/schema.sql`.
  - `src/db/translators.py` — centralized exponential score translator (`1 / 4 / 16`) for mental well-being labels.
  - `src/ingestion/__init__.py`
  - `src/ingestion/sheets_loader.py` — Google Sheets API fetcher, JSON cache reader/writer, parsers for all 3 workbooks, transactional SQLite writer, and CLI (`python -m src.ingestion.sheets_loader`).
  - `src/llm/` — guarded read-only SQLite executor and schema-aware Ollama prompt builder.
  - `src/analytics/` — Python statistical helpers (lagged influence, near-concurrent correlation, conditional habit lift).
  - `src/ui/app.py` — Streamlit + Plotly interactive dashboard.

### 5. Verification Plan

1. **Phase 1 — Manual WAI Verification:** Run the CLI over a bounded `[start, end]` date range against the live Sheets (saving a local JSON cache in `data/`) in `--dry-run` mode to print parsed records for human inspection, then verify writing to a local `health.db` and querying `v_daily_summary` + idempotent re-runs.
2. **Phase 2 — Automated Unit Tests:** After WAI confirmation, propose test cases in `test_<unit>_<expected_behavior>_when_<condition>` format using synthetic/morphed fixtures only (no personal data, names, or Sheet IDs) for parsers, translators, SQL guardrails, and Python stats helpers, and run `.venv/bin/pytest` locally.

---

## Alternatives Considered

- **Apple Health `export.xml` & iOS Shortcuts:** Superseded due to poor long-term developer ergonomics (manual ~1 GB XML exports, undocumented multi-source deduplication priority rules, fragile Shortcut maintenance).
- **Local `.xlsx` / `.csv` exports via Drive API vs. Direct Sheets API:** Drive API CSV export only exports the first tab of a workbook, and `.xlsx` adds `openpyxl` + export conversion quirks. Once a read/comment-only Service Account is configured, direct Sheets API (`batchGet`) is simpler, faster, typed, and pairs cleanly with an optional local JSON snapshot cache.
- **Fully Denormalized Table vs. Normalized Tables Only vs. Option C Hybrid:** Purely denormalized tables lose 1:N detail and suffer schema churn; purely normalized tables cause multi-join fan-out bugs for local Text-to-SQL LLMs. Option C (normalized base tables + pre-aggregated daily/weekly views) delivers clean storage and zero-join LLM ergonomics.
- **Dedicated Time-Series DBs (InfluxDB, TimescaleDB, QuestDB) / DuckDB vs. SQLite:** Dedicated TSDBs add server/daemon ops and hurt Ollama Text-to-SQL accuracy with zero benefit at personal-health row counts (<200k rows). DuckDB is a strong embedded analytical engine and can attach directly to `health.db` later (`ATTACH 'health.db' (TYPE SQLITE)`) if `ASOF JOIN` analytics are ever desired, without migrating storage.

---

## Human Feedback

- **2026-12-04:** Pivoted away from Apple Health `export.xml` to five sources: LoseIt CSV, three Google Sheets (Training & Supplements, Physical & Mental Biomarkers, Habit Builder/Tracker), and Oura Ring v2 API.
- **2026-12-04 (Q1):** Approved **Option C** (Facet-Normalized Base Tables + Denormalized Daily/Weekly SQL Views).
- **2026-12-04 (Q2):** Set up a Google Cloud Service Account with read/comment-only access to all three Sheets (verified working).
- **2026-12-05 (Q3–Q5):** Confirmed Direct Sheets API (`batchGet`) + local JSON cache, idempotent `[start, end]` replace/upsert, and updating `design/overall_design.md`, `design/v0_system_architecture.md`, and `AGENTS.md`.
- **2026-12-05 (Schema Details):** Standardized dates to `YYYY-MM-DD` across sheets and added workout dates (`Week N (YYYY-MM-DD)`) to strength tabs. Confirmed sticking with SQLite, storing raw text for mental well-being ratings with a code-level score translator, and skipping empty Habit Tracker cells (unplanned & not done).
- **2026-12-05 (Nutrition Source Note):** Clarified that LoseIt nutrition ingestion may alternatively occur via Google Health for simplicity.
- **2026-12-06 (Processed-First Schema, Python Stats Layer & Repo Rename):** Collaboratively finalized Slice 1 DDL in `src/db/schema.sql` using a processed-first storage principle for durable user-owned Google Sheets (8 base tables: removed `strength_sets`, `body_measurement_goals`, `habits_catalog`; split slash-delimited supplement combos into 1 row/ingredient; stored exponential `1 / 4 / 16` mental well-being scores via `src/db/translators.py`; added derived `body_fat_pct` and excluded `body_composition` from `v_daily_summary`; anchored `v_daily_summary` on a continuous recursive `date_spine`; deferred `v_weekly_summary`). Decided to store raw + processed data for Oura Ring v2 (Slice 2), adopt a vertical-slice prototype order (3 Google Sheets end-to-end first), add a Python statistical analytics layer (`src/analytics/` for lagged cross-correlation, `± 2`-day rolling correlation, and conditional habit lift) alongside Ollama Text-to-SQL, and rename the repository to `HealthPanopticon` with package layout under `src/`.
