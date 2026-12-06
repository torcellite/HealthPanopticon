# v0 System Architecture

> See [Overall Design](./overall_design.md) for project goals, adopted sources, and tradeoffs.

## **Version Roadmap**

| Version | Features |
| :--- | :--- |
| **v0** | Modular ingestion for Google Sheets (Training & Supplements, Physical & Mental Biomarkers, Habit Tracker via Sheets API + local JSON cache), Oura Ring v2 API (Sleep/Activity/Recovery), and LoseIt Nutrition (CSV export or via Google Health); Option C SQLite3 database (`health.db` with facet-normalized base tables + `v_daily_summary` / `v_weekly_summary` views) with idempotent `[start, end]` refresh; basic Streamlit + Plotly UI with local Ollama Text-to-SQL. *(Note: v0 does NOT include automated background scheduling or LLM prompt-to-SQL pattern caching).* |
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
                               |   Facet-Normalized Base Tables +        |
                               |   v_daily_summary & v_weekly_summary    |
                               +--------------------+--------------------+
                                                    |
                                                    v
+-----------------------------------------------------------------------------------------------------------------+
|                                            Analytics & LLM Interface                                            |
|    Streamlit Web UI  -->  Local LLM (Ollama Text-to-SQL)  -->  Guarded Read-Only SQLite  -->  Plotly Charts     |
+-----------------------------------------------------------------------------------------------------------------+
```

---

## **Component Deep-Dive & Execution Breakdown (v0 Specifics)**

* **Component A: Data Sources & Ingestion Layer (`health_analyzer/ingestion/`):**
  * **Google Sheets (`sheets_loader.py`):** Queries Training & Supplements, Physical & Mental Biomarkers, and Habit Tracker directly via Google Sheets API (`spreadsheets.values.batchGet`) using a least-privilege read/comment-only Service Account, with optional local JSON snapshot caching (`--save-cache` / `--from-cache`). Supports inclusive `[start, end]` filtering and `--dry-run` stdout printing for manual WAI verification.
  * **Oura Ring v2 (`oura_loader.py`, Phase 2):** Pulls daily sleep, readiness, and activity records over `[start, end]`.
  * **LoseIt / Nutrition (`loseit_loader.py`, Phase 3):** Streams full LoseIt CSV exports (trimmed to `[start, end]`) — or ingests via Google Health for simplicity — and aggregates daily calorie/macro totals.
* **Component B: Database Layer (`health_analyzer/db/`):**
  * Uses **Option C (Facet-Normalized Base Tables + Denormalized Analytical Views)** in SQLite (`health.db`):
    * **Base tables:** `supplements_log`, `cardio_sessions`, `strength_sessions`, `strength_sets`, `mental_wellbeing_daily`, `body_composition`, `body_measurements`, `body_measurement_goals`, `lung_exhalation`, `habits_catalog`, `habits_daily`, `oura_daily`, `nutrition_daily`.
    * **Views:** `v_daily_summary` (strictly 1 row/date, CTE pre-aggregated to prevent join fan-out) and `v_weekly_summary` (1 row/week combining strength training and weekly averages of daily facets).
    * **Code-level translators (`translators.py`):** Translates raw stored categorical strings (e.g., mental well-being labels) into numeric scores for analytics without mutating raw source text.
    * **Idempotent writes:** Transactional delete-within-`[start, end]` + insert per facet so edits and deletions in upstream sheets propagate cleanly without duplicates.
* **Component C: LLM Query Processing & Synthesis Engine:** The user submits a natural language prompt in Streamlit. The system passes the schema (highlighting `v_daily_summary`, `v_weekly_summary`, and facet tables) and prompt to a local LLM via Ollama, which synthesizes a guarded read-only SQLite query executed against `health.db`. (No pattern caching or preamble matching is included in v0).
* **Component D: User Interface & Visualization Layer:** A Streamlit Web UI renders multi-panel Plotly stacked time-series charts and period-over-period delta checks powered directly by live SQL query execution.
