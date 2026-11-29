# v0 System Architecture

> See [Overall Design](./overall_design.md) for project goals, design options, and tradeoffs.

## **Version Roadmap**

| Version | Features |
| :--- | :--- |
| **v0** | Full Apple Health `export.xml` bulk parser, SQLite3 database setup (`health.db`), basic Streamlit UI with local LLM Text-to-SQL data analyzer. *(Note: v0 does NOT support incremental updates, automatic background exports, or LLM prompt-to-SQL pattern caching).* |
| **v1** | Incremental data updates, Google Drive / iCloud Shortcuts daily CSV ingestion pipeline, and idempotent SQLite deduplication (`INSERT OR REPLACE INTO`). |
| **v2** | LLM prompt-to-SQL pattern materialization (`llm_query_patterns` table), preamble matching for past query intents, and cached Plotly chart re-rendering. |

---

## **High-Level Workflow Architecture**

The v0 architecture strictly relies on bulk data ingestion and on-demand local LLM SQL synthesis without incremental sync or materialized caching layers:

```text
+----------------------------------------------------+       +----------------------------------------------------+
|                Apple Health Export                 |       |                   Google Sheets                    |
|                    (export.xml)                    |       |               (Strength & Tape Logs)               |
+-------------------------+--------------------------+       +-------------------------+--------------------------+
                          |                                                            |
                          +------------------------------+-----------------------------+
                                                         |
                                                         v
                                    +-----------------------------------------+
                                    |        Unified Ingestion Engine         |
                                    |  (xml.etree.ElementTree.iterparse() &   |
                                    |          Google Sheets Loader)          |
                                    +--------------------+--------------------+
                                                         |
                                                         v
                                    +-----------------------------------------+
                                    |             SQLite Database             |
                                    |               (health.db)               |
                                    +--------------------+--------------------+
                                                         |
                                                         v
+-----------------------------------------------------------------------------------------------------------------+
|                                            Analytics & LLM Interface                                            |
|    Streamlit Web UI  -->  Local LLM (Ollama Text-to-SQL)  -->  SQLite Execution  -->  Plotly Chart Rendering    |
+-----------------------------------------------------------------------------------------------------------------+
```

---

## **Component Deep-Dive & Execution Breakdown (v0 Specifics)**

* **Component A: Data Sources & Ingestion Layer:** Handles bulk Apple Health `export.xml` ingestion using streaming `xml.etree.ElementTree.iterparse()` to prevent memory spikes, alongside Google Sheets parsers for strength volume/RPE and monthly body measurements. Ingests all historical records directly into `health.db`.
* **Component B: Database Layer:** Focused strictly on relational tables for `daily_metrics` (date, calories, protein, sleep_hours, training_volume, avg_rpe) and `body_measurements` (date, tape circumferences, weight). Omits downstream pattern-materialization tables.
* **Component C: LLM Query Processing & Synthesis Engine:** The user submits a natural language prompt in Streamlit. The system passes the database schema and prompt to a local LLM via Ollama, which synthesizes an ANSI SQLite query executed directly against `health.db`. (No pattern caching or preamble matching is included in v0).
* **Component D: User Interface & Visualization Layer:** A Streamlit Web UI renders multi-panel Plotly stacked time-series charts and period-over-period delta checks powered directly by live SQL query execution.
