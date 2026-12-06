# Implementation Plan: Multi-Source Data Ingestion Pivot & Daily Health Schema

**Date:** 2026-12-04  
**Status:** Approved (Finalized 2026-12-05)  
**Supersedes:** [2026-11-29-apple-health-xml-loader.md](./2026-11-29-apple-health-xml-loader.md)

## Goal

Pivot the v0 ingestion and storage architecture away from Apple Health `export.xml` to five open, developer-friendly personal health data sources while keeping the local-first v0 stack intact (SQLite `health.db`, Ollama Text-to-SQL, Streamlit + Plotly UI):

1. **Training & Supplements:** Google Sheet (supplements/medications log, cardio tabs, and weekly-matrix strength routine tabs).
2. **Physical & Mental Biomarkers:** Google Sheet (daily mental well-being, periodic body composition by source, tape body measurements + goals, and lung exhalation).
3. **Habit Builder / Tracker:** Google Sheet (transposed daily habit matrix with category/goal metadata).
4. **Sleep, Activity & Recovery:** Oura Ring via the Oura v2 REST API *(Phase 2)*.
5. **Nutrition:** LoseIt full export CSV trimmed to `[start, end]`, or via Google Health / Health Connect for simplicity *(Phase 3, once sample is available)*.

**Immediate Milestone (Phase 1 — Google Sheets & SQLite Schema):**
- Finalize the SQLite Option C schema (facet-normalized base tables + denormalized daily/weekly SQL views).
- Build a Python Google Sheets API (`spreadsheets.values.batchGet`) ingestion library + CLI supporting inclusive `[start, end]` date bounding, local JSON snapshot caching (`--save-cache` / `--from-cache`), stdout printing (`--dry-run`) for manual WAI verification, and transactional idempotent persistence to `health.db` (`--db`).
- Sync project docs (`design/overall_design.md`, `design/v0_system_architecture.md`, `AGENTS.md`).

---

## Proposal

### 1. Revised v0 Data Sources & Rollout

| Health Facet | Source | Ingestion Pattern | Granularity | Phase |
| :--- | :--- | :--- | :--- | :--- |
| **Training & Supplements** | Google Sheet (multi-tab) | Direct Google Sheets API (`batchGet`) via local Service Account + optional JSON cache | Multi-row/day (supplements, cardio sessions, strength sessions & sets) | **Phase 1 (Now)** |
| **Physical & Mental Biomarkers** | Google Sheet (multi-tab) | Direct Google Sheets API (`batchGet`) + optional JSON cache | Mixed cadence (daily mental wellbeing, periodic body comp/tape/lung) | **Phase 1 (Now)** |
| **Habit Builder / Tracker** | Google Sheet (transposed matrix) | Direct Google Sheets API (`batchGet`) + optional JSON cache | Non-empty logged `(date, habit_name)` pairs | **Phase 1 (Now)** |
| **Sleep, Activity & Recovery** | Oura Ring v2 API | REST API (`[start, end]`) | 1 row/day (`oura_daily`) | **Phase 2** |
| **Nutrition** | LoseIt Export CSV *(or via Google Health)* | Streaming CSV reader trimmed to `[start, end]` *(or Google Health export/API)* | Daily macro totals (`nutrition_daily`) | **Phase 3** |

### 2. SQLite Option C Schema (Facet-Normalized Base Tables + Denormalized Views)

**Storage Engine:** SQLite (`health.db`) — zero-daemon single file, built into Python stdlib, <5 ms window-function queries at personal-health scale (~50k–200k rows over 10 years), strong primary-key/foreign-key integrity, and best-in-class Ollama Text-to-SQL accuracy.

**Base Facet Tables (`health_analyzer/db/schema.py`):**
- `supplements_log(date, item_name, dosage_raw, dosage_value, dosage_unit)` — `PK (date, item_name)`. Tidy/long format so adding new supplements requires zero migrations; parses single-value numeric doses (`value + unit`) while preserving combo dosages in `dosage_raw`.
- `cardio_sessions(date, modality, session_idx, distance_mi, rep_count, expected_duration_sec, duration_sec, rpe)` — `PK (date, modality, session_idx)`. Unifies distance-based and count-based cardio tabs.
- `strength_sessions(routine_name, split_name, week_number, routine_start_date, routine_end_date, week_start_date, workout_date, is_max_rpe_gauge_week, total_volume, total_expected_max_rpe_volume, comments)` — `PK (routine_name, split_name, week_number)`. Parses `Week N (YYYY-MM-DD)` headers and auto-discovers routine tabs (skipping template tabs).
- `strength_sets(routine_name, split_name, week_number, exercise_name, set_number, workout_date, weight, reps, volume, rpe, expected_max_rpe_volume)` — `PK (routine_name, split_name, week_number, exercise_name, set_number)`, `FK -> strength_sessions ON DELETE CASCADE`.
- `mental_wellbeing_daily(date, emotion_regulation, food_noise_control, focus, endurance, general_mood_notes)` — `PK (date)`. Stores raw text labels directly; numeric score translation lives in code (`health_analyzer/db/translators.py`).
- `body_composition(date, source, total_mass_kg, lean_mass_kg, fat_mass_kg, bone_mineral_content_kg, resting_metabolic_rate_kcal, comments)` — `PK (date, source)` so different measurement modalities (e.g., BIA scale vs. DEXA) never overwrite each other.
- `body_measurements(date, neck_in, shoulder_in, chest_in, left_bicep_in, right_bicep_in, waist_in, hip_in, left_quad_in, left_calf_in, right_quad_in, right_calf_in)` — `PK (date)`. Derived "Diff to Goal" sheet columns are ignored.
- `body_measurement_goals(goal_label, ...same 11 measurement columns...)` — `PK (goal_label)`.
- `lung_exhalation(date, peak_flow_l_min)` — `PK (date)`.
- `habits_catalog(habit_name, category, weekly_goal, weekly_acceptable_target, tracking_start_date)` — `PK (habit_name)`.
- `habits_daily(date, habit_name, raw_status, planned, completed)` — `PK (date, habit_name)`, `FK -> habits_catalog`. Skips empty cells (unplanned & not done); normalizes both legacy boolean (`TRUE`) and structured (`Planned, Done`, `Planned, !Done`, `!Planned, Done`) statuses. Derived trend tabs are ignored.
- Placeholder Phase 2 & 3 tables: `oura_daily(date, ...)` and `nutrition_daily(date, ...)`.

**Denormalized Analytical Views:**
- `v_daily_summary` *(1 row per active `date`)*: Pre-aggregates all 1:N tables via CTEs before joining onto the union of active dates — zero fan-out risk for Ollama Text-to-SQL.
- `v_weekly_summary` *(1 row per Monday-start week `week_start_date`)*: Rolls up daily facets + weekly strength sessions for 2–4 week cross-timescale trend analysis.

**Idempotent `[start, end]` Persistence:**
- Within a single SQLite transaction per facet, delete existing rows inside the requested `[start, end]` bounds (or full table when unbounded) and insert the freshly parsed rows. Additions, edits, and cell deletions in Google Sheets propagate cleanly without duplicates.

### 3. Privacy, Credentials & Package Layout

- `.gitignore` ignores `data/`, `secrets/`, `.env`, `*.xml`, `*.csv`, `*.xlsx`, `health.db`, `*service_account*.json`, and `.venv/`.
- `.env.example` documents required env vars (`GOOGLE_SERVICE_ACCOUNT_FILE`, `TRAINING_SHEET_ID`, `BIOMARKERS_SHEET_ID`, `HABITS_SHEET_ID`) with placeholder values only.
- Package modules:
  - `pyproject.toml`
  - `health_analyzer/__init__.py`
  - `health_analyzer/db/__init__.py`
  - `health_analyzer/db/schema.py` — DDL, connection/init helper, and Option C views.
  - `health_analyzer/db/translators.py` — code-level score translator for raw mental well-being labels.
  - `health_analyzer/ingestion/__init__.py`
  - `health_analyzer/ingestion/sheets_loader.py` — Google Sheets API fetcher, JSON cache reader/writer, parsers for all 3 workbooks, transactional SQLite writer, and CLI (`python -m health_analyzer.ingestion.sheets_loader`).

### 4. Verification Plan

1. **Phase 1 — Manual WAI Verification:** Run the CLI over a bounded `[start, end]` date range against the live Sheets (saving a local JSON cache in `data/`) in `--dry-run` mode to print parsed records for human inspection, then verify writing to a local `health.db` and querying `v_daily_summary` / `v_weekly_summary` + idempotent re-runs.
2. **Phase 2 — Automated Unit Tests:** After WAI confirmation, propose test cases in `test_<unit>_<expected_behavior>_when_<condition>` format using synthetic/morphed fixtures only (no personal data, names, or Sheet IDs) and run `pytest` locally.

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
