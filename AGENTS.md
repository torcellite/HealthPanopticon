# AGENTS.md

Persistent workspace rules and context for coding agents working in this repository.

## Project Overview

This repository is a local-first, privacy-focused personal health and body measurement analytics app.

- **Overall design:** `design/overall_design.md`
- **Current milestone architecture:** `design/v0_system_architecture.md`
- **Current scope (v0):** Bulk Apple Health `export.xml` ingestion, Google Sheets strength/tape log ingestion, local SQLite storage (`health.db`), and a Streamlit + Plotly UI backed by local Ollama Text-to-SQL.
- **Deferred scope:** Do not implement v1 (incremental CSV sync / deduplication) or v2 (`llm_query_patterns` materialization and caching) unless explicitly requested.

## Workflow: Explore, Plan, Then Execute

1. **Explore first:** Read the relevant design docs and existing modules before proposing or making changes.
2. **Plan before non-trivial edits:** For new features, refactors, or multi-file changes, present a concise implementation plan (affected files, approach, and verification steps) and wait for approval before editing.
   - Save implementation plans under `docs/implementation_plans/` (e.g., `docs/implementation_plans/YYYY-MM-DD-<short-topic>.md`) to preserve a record of the decision-making process.
   - Include these required sections in every plan: **Goal**, **Proposal**, **Alternatives Considered**, and **Human Feedback** (recording reviewer feedback and final decisions).
3. **Keep changes scoped:** Avoid unrelated refactors or formatting churn outside the requested task so diffs stay easy to review.

## Local Verification

Always verify changes locally before considering a task complete:

- **Propose test cases for review:** Propose test cases for code changes in simple English using the project's established test name format (e.g., `test_<unit>_<expected_behavior>_when_<condition>`), so human reviewers can easily corroborate them during review.
- **Synthetic & anonymized fixtures only:** When adding new modules or fixing bugs—especially XML/Sheets parsers, SQLite schema/queries, and LLM SQL synthesis helpers—add focused unit tests using small synthetic fixtures (never real personal exports). If a human provides test cases or examples based on real data, morph them sufficiently (e.g., shift dates, perturb measurements/values, and strip any identifiers) to prevent personal data from leaking into the public repo.
- **Run checks locally:** Run the project's test suite and checks after code edits, and iterate on any failures before reporting back.
- **Verification commands** *(update once the Python project scaffold is initialized)*:
  - **Tests:** `pytest`
  - **Lint / Format:** *(TBD — e.g., `ruff check .` / `ruff format --check .`)*

## Architecture & Engineering Invariants

- **Memory-safe XML parsing:** Always parse Apple Health `export.xml` using streaming `xml.etree.ElementTree.iterparse()` and clear processed elements to prevent memory spikes on large exports.
- **v0 database boundary:** Keep `health.db` focused on `daily_metrics` and `body_measurements`. Validate/guard generated SQL against destructive writes when executing user-prompted Text-to-SQL queries.
- **Modular separation:** Maintain clean boundaries between the four v0 layers: (1) Data ingestion, (2) SQLite database layer, (3) Ollama Text-to-SQL synthesis, and (4) Streamlit/Plotly UI.
- **Environment isolation:** Use a project-local Python virtual environment (e.g., `.venv`); do not install dependencies globally.
- **Rules vs. Skills:** Keep this file concise and limited to persistent project invariants and standards. Place multi-step operational runbooks or specialized workflows in `.agents/skills/<name>/SKILL.md` so they load on demand.

## Privacy & Repository Hygiene

- **Privacy-first:** Keep health data processing strictly local by default; do not introduce external telemetry or cloud dependencies unless explicitly requested.
- **Ignored & sensitive files:** Never commit, copy into public docs, or link to `*.local.md` files, personal health exports (`export.xml`, CSVs), local databases (`health.db`), or credentials/tokens.
- **Git safety:** Do not run `git commit` or `git push` unless explicitly asked.
