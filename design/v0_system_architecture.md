# v0 System Architecture

> See [Overall Design](./overall_design.md) for project goals, adopted sources, and tradeoffs.

## **Version Roadmap**

| Version | Features |
| :--- | :--- |
| **v0** | Vertical-slice modular ingestion starting with 3 Google Sheets (Training & Supplements, Physical & Mental Biomarkers, Habit Tracker via Sheets API + local JSON cache — Slice 1), then Oura Ring v2 API (Sleep/Activity/Recovery — Slice 2) and LoseIt Nutrition (CSV export or via Google Health — Slice 3); processed-first Option C SQLite3 database (`health.db` with facet-normalized base tables + continuous-spine `v_daily_summary` view; raw + processed for Oura v2; `v_weekly_summary` deferred unless needed) with idempotent `[start, end]` refresh; local Ollama Text-to-SQL + Python statistical analytics layer (`src/analytics/`); Streamlit + Plotly UI. *(Note: v0 does NOT include automated background scheduling or LLM prompt-to-SQL pattern caching).* |
| **v1** | Scheduled/automated local sync pipeline and multi-source sync status tracking. |
| **v2** | LLM prompt-to-SQL pattern materialization (`llm_query_patterns` table), preamble matching for past query intents, and cached Plotly chart re-rendering. |

---

## **High-Level Workflow Architecture**

```text
+-------------------------------+   +-------------------------------+   +-------------------------------+
|         Google Sheets         |   |         Oura Ring v2          |   |      LoseIt / Nutrition       |
| (Training, Biomarkers, Habits)|   |  (Sleep, Activity, Recovery)  |   |  (CSV Export or Google Health)|
+---------------+---------------+   +---------------+---------------+   +---------------+---------------+
                |                                   |                                   |
                +-----------------------------------+-----------------------------------+
                                                    |
                                                    v
                               +-----------------------------------------+
                               |        Modular Ingestion Layer          |
                               |  (Sheets API + JSON Cache, Oura v2,     |
                               |   LoseIt CSV — [start, end] bounded)    |
                               +--------------------+--------------------+
                                                    |
                                                    v
                               +-----------------------------------------+
                               |             SQLite Database             |
                               |               (health.db)               |
                               |  Processed-First Facet Base Tables +    |
                               |  Continuous-Spine v_daily_summary View  |
                               +--------------------+--------------------+
                                                    |
                                                    v
+-----------------------------------------------------------------------------------------------------------------+
|                                      Analytics, Stats & LLM Interface                                           |
|  Streamlit UI --> Ollama Text-to-SQL --> Guarded Read-Only SQLite --> Python Stats (src/analytics/) --> Plotly  |
+-----------------------------------------------------------------------------------------------------------------+
```

---

## **Component Deep-Dive & Execution Breakdown (v0 Specifics)**

* **Component A: Data Sources & Ingestion Layer (`src/ingestion/`):**
  * **Storage Principle:** Decide processed vs. raw per source/tab collaboratively. Default to processed, analysis-ready signals for durable user-owned sources (Google Sheets, Google Health), and store raw + processed data for Oura Ring v2.
  * **Google Sheets (`sheets_loader.py`, Slice 1):** Queries Training & Supplements, Physical & Mental Biomarkers, and Habit Tracker directly via Google Sheets API (`spreadsheets.values.batchGet`, `FORMATTED_VALUE`) using a least-privilege read/comment-only Service Account, with optional local JSON snapshot caching (`--save-cache` / `--from-cache`). Supports inclusive `--start` / `--end` filtering, `--facet`, `--dry-run` stdout printing for manual WAI verification, and transactional `--db` writes.
  * **Oura Ring v2 (`oura_loader.py`, Slice 2):** Pulls `daily_sleep`, `sleep`, `daily_activity`, and `daily_readiness` payloads over `[start, end]`, storing raw payloads alongside processed daily signals.
  * **LoseIt / Nutrition (`nutrition_loader.py`, Slice 3):** Streams full LoseIt CSV exports (trimmed to `[start, end]`) — or ingests via Google Health for simplicity — and aggregates daily calorie/macro totals (`nutrition_daily`).
* **Component B: Database Layer (`src/db/`):**
  * Uses **Option C (Processed-First Facet-Normalized Base Tables + Continuous-Spine Analytical View)** in SQLite (`health.db`), defined in `src/db/schema.sql` and initialized via `src/db/schema.py` (`get_connection` with `PRAGMA foreign_keys = ON`, `init_db`):
    * **Slice 1 Base Tables (Google Sheets — 8 tables):**
      * *Training & Supplements (Processed):* `strength_sessions` (`PK (date, routine_name)` with full tab name, `week_number`, `total_volume`, `total_expected_max_rpe_volume`, session `avg_rpe`), `cardio_sessions` (`PK (date, modality, session_idx)` with `duration_sec`, `rpe`), `supplements_log` (`PK (date, item_name)`, slash-delimited combos split into 1 row per ingredient).
      * *Physical & Mental Biomarkers:* `mental_wellbeing_daily` (`PK (date)`, processed exponential scores `1 / 4 / 16` + `general_mood_notes`), `body_composition` (`PK (date, source)`, derived `body_fat_pct` + `comments`, intentionally excluded from `v_daily_summary` so device baselines never mix), `body_measurements` (`PK (date)`, 11 raw tape columns; skips Goal row & derived Diff columns), `lung_exhalation` (`PK (date)`, daily max `peak_flow_l_min`).
      * *Habit Tracker (Processed):* `habits_daily` (`PK (date, habit_name)`, inline `category`, `BOOLEAN` `planned`/`completed`; skips derived trend tabs, `Mood` category, and empty cells; maps legacy `'TRUE'` to `planned=1, completed=1`).
    * **Slice 2 & 3 Extensions (Post-Prototype):** Raw + processed Oura Ring v2 tables and `nutrition_daily` extending `src/db/schema.sql` and `v_daily_summary`.
    * **Analytical View (`v_daily_summary`):** Strictly 1 row per calendar day anchored on a recursive `date_spine` from `MIN(date)` to `MAX(date)` so `LAG(..., X)` always equals `X` calendar days. Pre-aggregates 1:N facets via CTEs to prevent join fan-out (`0` for quiet-day events, `NULL` for unmeasured ratings/metrics; computes `wellbeing_avg_score`, `habit_adherence_pct`, and exposes `habits_done_list`, `habits_missed_list`, `vices_list`; excludes `body_composition`). `v_weekly_summary` is deferred unless needed for performance.
    * **Centralized Translators (`src/db/translators.py`):** Maps categorical mental well-being labels (`'None' -> 1`, `'Missed it once or twice' -> 4`, `'Always' -> 16`, case-insensitive/trimmed, `None` on blank, warn on unknown) during ingestion so numeric scoring stays consistent and auditable in one module.
    * **Idempotent Writes:** Transactional delete-within-`[start, end]` + insert per facet so edits and deletions in upstream sources propagate cleanly without duplicates.
* **Component C: LLM Query Synthesis & Python Statistical Analytics (`src/llm/`, `src/analytics/`):**
  * **LLM + Guarded Read-Only SQL (`src/llm/`):** Schema-aware Ollama prompt builder exposes `v_daily_summary`, `body_composition` (source-filtered), and facet tables. Generated SQL is executed through a guarded read-only SQLite executor that blocks writes, DDL, and mutating PRAGMAs. (No pattern caching or preamble matching in v0.)
  * **Python Statistical Analysis (`src/analytics/`):** Complements SQL retrieval with statistical helpers operating on the continuous date spine (zero-filling sparse event tables as needed):
    * Lagged influence (`t + X` days cross-correlation)
    * Near-concurrent correlation (`± 2` days rolling/window correlation)
    * Conditional habit lift ("Top Drivers" with sample size `n`)
* **Component D: User Interface & Visualization Layer (`src/ui/app.py`):** A local Streamlit Web UI wires natural-language prompts through Ollama, guarded SQLite, and Python stats into interactive Plotly visualizations + data tables—including date annotations (`general_mood_notes`, `body_composition.comments`), rich daily habit hover tooltips (`habits_done_list`, `habits_missed_list`, `vices_list`), an aligned habit swimlane heatmap subplot, lag curve/scatter plots, and a Top Drivers panel.
