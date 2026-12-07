# Personal Health & Body Measurement Analytics App

## **Goal**
Establish a zero-cost, privacy-focused, and low-friction local pipeline to aggregate daily nutrition (calories, protein, macros), sleep/activity/recovery metrics, strength/cardio training & supplements, daily habit adherence, and physical/mental biomarkers (including monthly body composition & tape measurements). The system enables cross-timescale analysis to identify how 2-to-4 week rolling input windows directly drive physical and mental outcomes.

---

## **Architecture Overview (Adopted Design)**

### **Multi-Source Open Ingestion + Local SQLite DB & Streamlit/Ollama Dashboard**
* **Data Sources (Open, Developer-Friendly):**
  1. **Training & Supplements (Google Sheet):** Multi-tab spreadsheet tracking daily supplements/medications, cardio modalities, and weekly-matrix strength training routines (`Week N (YYYY-MM-DD)`). Accessed read-only via Google Sheets API (`batchGet`) with a least-privilege Service Account + optional local JSON snapshot cache.
  2. **Physical & Mental Biomarkers (Google Sheet):** Daily mental well-being ratings & notes, periodic body composition (tracked per source/device), monthly tape body measurements & goals, and respiratory peak flow.
  3. **Habit Builder / Tracker (Google Sheet):** Transposed daily habit matrix with category and weekly target metadata; unpivoted into tidy `(date, habit_name)` records (skipping unplanned/undone blank cells).
  4. **Sleep, Activity & Recovery (Oura Ring v2 API):** Direct REST API ingestion for daily sleep, readiness, and activity metrics over `[start, end]` date ranges.
  5. **Nutrition (LoseIt Export CSV or via Google Health):** Full LoseIt CSV export streamed and trimmed to `[start, end]` — or pulled via Google Health for simplicity — aggregated to daily calorie and macronutrient totals.
* **Storage Layer (SQLite — Option C Hybrid Pattern):**
  * **Facet-normalized base tables** as the single source of truth so each ingester owns its domain tables and supports clean, transactional, idempotent `[start, end]` refreshes without schema churn.
  * **Denormalized SQL views (`v_daily_summary`, `v_weekly_summary`)** that pre-aggregate 1-to-many facets via CTEs into strictly 1 row per date/week, preventing join fan-out bugs and maximizing local LLM Text-to-SQL accuracy.
* **Visualization & AI:** A local Streamlit interface connected to a local LLM (via Ollama) executes guarded read-only Text-to-SQL queries against `health.db` and renders multi-panel Plotly charts.
  * **Deferred (v2) — Pattern Matching & LLM Materialization:** Persist generated SQL queries, prompt templates, schema contexts, and Plotly JSON configs into an `llm_query_patterns` table to reuse matched query patterns and cut local inference latency.
* **Unit Standardization (Metric-First):** Standardize on metric units wherever possible across trackers, exports, and schemas (e.g., `km` for cardio distance, `kg` for body composition mass, `L/min` for respiratory peak flow) to avoid mixing metric and imperial units.

---

## **Avoided / Superseded Alternatives**

### **Apple Health `export.xml` & iOS Shortcuts [Superseded]**
* **Status:** Abandoned during early prototyping.
* **Why avoided:** Apple Health's ecosystem is not open-source/developer-friendly for reliable long-term pipelines — manual ~1 GB XML exports, undocumented multi-source deduplication priority rules, and fragile iOS Shortcuts/iCloud sync maintenance create high ongoing friction compared to direct API/Sheet/CSV sources.

### **Standalone Native iOS App (SwiftUI & HealthKit) [Avoided]**
* **Status:** Avoided due to high upfront effort (multiple weeks), ongoing Xcode/iOS maintenance costs, and $99/yr Apple Developer Program overhead.

### **Dedicated Time-Series DBs (InfluxDB / TimescaleDB / QuestDB) [Avoided]**
* **Status:** Avoided in favor of embedded SQLite.
* **Why avoided:** Personal daily health datasets span ~50k–200k rows over 10 years (<20 MB). Dedicated TSDBs add background server/container ops and degrade local Ollama Text-to-SQL accuracy compared to standard SQLite SQL (which supports full window functions with sub-5 ms latency). If advanced analytical SQL (e.g., `ASOF JOIN`) is ever desired later, DuckDB can attach directly to `health.db` without migrating storage.

---

## **Tradeoffs Summary**

| Dimension | Adopted: Multi-Source (Sheets API + Oura v2 + LoseIt CSV) + SQLite | Superseded: Apple Health XML / Shortcuts | Avoided: Native iOS App (SwiftUI) |
| :--- | :--- | :--- | :--- |
| **Setup Effort** | Low | Low–Moderate | High (weeks) |
| **Long-Term Reliability** | High (structured APIs & user-owned schemas) | Low (undocumented HealthKit quirks, brittle exports) | Moderate (iOS/Xcode churn) |
| **Dollar Cost** | $0 (GCP free tier / local execution) | $0 | $99/yr (if published) |
| **Privacy & Security** | Local-first SQLite & Ollama; read-only least-privilege creds | 100% local disk | On-device / iCloud |
| **LLM / Analytics Fit** | High (clean Option C SQLite tables + daily/weekly views) | Low (noisy raw XML / source overlap) | Moderate (no local LLM SQL) |

---

## **Related Documents**
* [v0 System Architecture](./v0_system_architecture.md)
