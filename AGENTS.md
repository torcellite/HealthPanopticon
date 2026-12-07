# AGENTS.md

Persistent workspace rules and context for coding agents working in this repository.

## Project Overview

This repository is a local-first, privacy-focused personal health and body measurement analytics app.

- **Overall design:** `design/overall_design.md`
- **Current milestone architecture:** `design/v0_system_architecture.md`
- **Current scope (v0):** Vertical-slice modular ingestion starting with 3 Google Sheets (Training & Supplements, Physical & Mental Biomarkers, Habit Tracker via direct Sheets API + local JSON cache — Slice 1), followed by Oura Ring v2 API (Sleep, Activity & Recovery — Slice 2, raw + processed) and LoseIt Nutrition (CSV export or via Google Health — Slice 3); local processed-first SQLite storage (`health.db` with facet-normalized base tables + continuous-spine `v_daily_summary` view); local Ollama Text-to-SQL + Python statistical analytics (`src/analytics/`); and a Streamlit + Plotly UI.
- **Deferred scope:** Do not implement v1 (automated scheduled syncing) or v2 (`llm_query_patterns` materialization and caching) unless explicitly requested.

## Workflow: Explore, Plan, Then Execute

1. **Explore first:** Read the relevant design docs and existing modules before proposing or making changes.
2. **Plan before non-trivial edits:** For new features, refactors, or multi-file changes, present a concise implementation plan (affected files, approach, and verification steps) and wait for approval before editing.
   - Save implementation plans under `docs/implementation_plans/` (e.g., `docs/implementation_plans/YYYY-MM-DD-<short-topic>.md`) to preserve a record of the decision-making process.
   - Include these required sections in every plan: **Goal**, **Proposal**, **Alternatives Considered**, and **Human Feedback** (recording reviewer feedback and final decisions).
3. **Keep changes scoped:** Avoid unrelated refactors or formatting churn outside the requested task so diffs stay easy to review.

## Local Verification

Always verify changes locally before considering a task complete:

- **Propose test cases for review:** Propose test cases for code changes in simple English using the project's established test name format (e.g., `test_<unit>_<expected_behavior>_when_<condition>`), so human reviewers can easily corroborate them during review.
- **Synthetic & anonymized fixtures only:** When adding new modules or fixing bugs—especially Sheets/Oura/CSV parsers, SQLite schema/queries, and LLM SQL synthesis helpers—add focused unit tests using small synthetic fixtures (never real personal exports or live Sheet IDs). If a human provides test cases or examples based on real data, morph them sufficiently (e.g., shift dates, perturb measurements/values, and strip any identifiers) to prevent personal data from leaking into the public repo.
- **Run checks locally:** Run the project's test suite and checks after code edits, and iterate on any failures before reporting back.
- **Verification commands:**
  - **Tests:** `.venv/bin/pytest`
  - **Lint / Format:** *(TBD — e.g., `ruff check .` / `ruff format --check .`)*

## Architecture & Engineering Invariants

- **v0 database boundary (Option C Hybrid & Processed-First Principle):** Keep `health.db` organized as clean facet-normalized base tables (`src/db/schema.sql`, one domain per source, idempotent transactional `[start, end]` refresh) plus the continuous-spine `v_daily_summary` SQL view (pre-aggregating 1:N facets to prevent join fan-out and excluding `body_composition` so device sources never mix; `v_weekly_summary` is deferred unless needed for performance). Default to processed, analysis-ready signals for durable user-owned sources (Google Sheets, Google Health) and store raw + processed data for Oura Ring v2. Guard generated SQL against destructive writes, DDL, and mutating PRAGMAs when executing user-prompted Text-to-SQL queries.
- **Centralized categorical translators (`src/db/translators.py`):** Keep canonical categorical-to-numeric mappings (e.g., mental well-being exponential scores `'None' -> 1`, `'Missed it once or twice' -> 4`, `'Always' -> 16`) in `src/db/translators.py` and apply them during ingestion rather than scattering inline literals across loaders or SQL.
- **Modular separation:** Maintain clean boundaries across the v0 layers: (1) Data ingestion (`src/ingestion/`), (2) SQLite storage & translators (`src/db/`), (3) Ollama Text-to-SQL & guarded query execution (`src/llm/`), (4) Python statistical analytics (`src/analytics/` — lagged influence, rolling near-concurrent correlation, conditional habit lift), and (5) Streamlit/Plotly UI (`src/ui/`).
- **Environment isolation:** Use a project-local Python virtual environment (`.venv`); do not install dependencies globally.
- **Rules vs. Skills:** Keep this file concise and limited to persistent project invariants and standards. Place multi-step operational runbooks or specialized workflows in `.agents/skills/<name>/SKILL.md` so they load on demand.

## Privacy & Repository Hygiene

- **Privacy-first:** Keep health data processing strictly local by default; do not introduce external telemetry or unrequested cloud dependencies. Use read-only/least-privilege credentials when pulling from personal APIs (Google Sheets, Oura).
- **Ignored & sensitive files:** Never commit, copy into public docs, or link to `*.local.md` files, personal health exports (`data/`, CSVs, JSON snapshots, XMLs), local databases (`health.db`), personal Google Sheet URLs/IDs, `.env` files, or credentials/tokens (`secrets/`, `*service_account*.json`).
- **Git safety:** Do not run `git commit` or `git push` unless explicitly asked.
