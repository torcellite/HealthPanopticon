# Implementation Plan: Memory-Safe Apple Health XML Loader

**Date:** 2026-11-29  
**Status:** Superseded by [2026-12-04-multi-source-ingestion-and-schema.md](./2026-12-04-multi-source-ingestion-and-schema.md)

## Goal

Build the first v0 ingestion component: a memory-safe, streaming Python loader for Apple Health `export.xml` dumps that:
1. Supports inclusive date bounding (`--start`, `--end`).
2. Allows specifying the input dump path (`--path`, file or directory).
3. Prints parsed data to stdout for manual WAI verification, with synthetic unit tests to follow once verified.
4. Establishes clean XML parsing boundaries and data structures informed by Apple's HealthKit export schema so downstream SQLite storage (`health.db`) stays clean and accurate.

---

## Proposal

### 1. Apple Health `export.xml` Structural Findings (HealthKit Export v17 DTD)

Inspecting the embedded DTD and HealthKit data model clarifies which elements are authoritative vs. redundant or out of scope:

| Top-Level Element under `<HealthData>` | Role in HealthKit | Parser Handling |
| :--- | :--- | :--- |
| `<Record>` | Atomic time-series sample unit (`HKQuantitySample` and `HKCategorySample`). Uniform attributes: `type`, `value`, `unit` *(omitted on categories)*, `sourceName`, `sourceVersion`, `device` *(optional)*, `creationDate`, `startDate`, `endDate`. Optional children: `<MetadataEntry>`, `<HeartRateVariabilityMetadataList>`. | **Parse (top-level only).** All numeric quantity types share an identical XML shape (`float(value)` + `unit`) and only differ in aggregation style (cumulative sum vs. discrete mean/min/max). Categorical types have enum string values and duration `endDate - startDate`; only `SleepAnalysis` requires interval-union merging and sleep-day attribution. |
| `<Correlation>` | Groups related samples (e.g., `HKCorrelationTypeIdentifierFood` bundling meal nutrients). | **Ignore.** Apple's DTD explicitly documents: *"Any Records that appear as children of a correlation also appear as top-level records in this document."* Skipping `<Correlation>` prevents ~2x double-counting of nutrition metrics. |
| `<Workout>` | Higher-level exercise session container (`workoutActivityType`, `duration`, `startDate`, `endDate`, `sourceName`). Activity type, duration, `<WorkoutEvent>`s, and `<WorkoutZoneGroup>`s do not exist on `<Record>`. Modern exports store session energy/HR/distance in child `<WorkoutStatistics>` elements rather than attributes on `<Workout>`. Nested `<Record>` children (e.g., workout effort scores) duplicate top-level `<Record>`s per the DTD. | **TBD (Open Question #1).** Always skip nested `<Record>` children regardless. |
| `<ActivitySummary>` | Apple Watch pre-computed daily rings (1 row/day via `dateComponents`): active energy burned, move time, exercise time, stand hours, and their daily goals. Pre-deduplicated by iOS across sources. | **TBD (Open Question #1).** |
| `<ClinicalRecord>` | External FHIR medical record references (`resourceFilePath`). | **Ignore** (sensitive medical metadata, out of scope). |
| `<Me>` | Static user demographics (DOB, biological sex, blood type, etc.). | **Ignore** (PII, out of scope). |
| `<ExportDate>` | Single export timestamp metadata element. | **Ignore** (or optional metadata). |
| `<Audiogram>`, `<VisionPrescription>` | Hearing / vision prescription elements. | **Ignore** (out of scope). |

#### Key Data Characteristics & Tradeoffs Across All `<Record>` Types
- **Uniform parsing, skewed volume:** High-frequency sensor types (`ActiveEnergyBurned`, `HeartRate`, `BasalEnergyBurned`, `StepCount`, `DistanceWalkingRunning`, `PhysicalEffort`) dominate file size and row count, while nutrition (`Dietary*`) and body composition (`BodyMass`, `BodyFatPercentage`, `LeanBodyMass`) are low-frequency.
- **Multi-source overlap:**
  - `SleepAnalysis` often contains overlapping intervals across devices/apps; interval-union merging is required.
  - Cumulative activity metrics (`StepCount`, `ActiveEnergyBurned`, `BasalEnergyBurned`, `Distance*`) can also overlap across devices (e.g., iPhone + Apple Watch), and `export.xml` does **not** export iOS's per-metric source priority order.
- **Raw vs. daily storage & LLM Text-to-SQL:** Storing millions of raw `<Record>` rows bloats SQLite and slows queries; daily aggregation across all `<Record>` types is compact (few MB). Local LLMs (Ollama) also achieve much higher SQL accuracy against concise, well-named wide tables/views (`daily_metrics`, `body_measurements`) than against 70+ column tables or raw EAV tables requiring multi-way self-joins.
- **Percentage representation:** HealthKit exports several percentage quantity types (e.g., `BodyFatPercentage`, `OxygenSaturation`, `WalkingAsymmetryPercentage`) as `0.0–1.0` fractions even when `unit="%"`.

### 2. Repository Hygiene (`.gitignore`)
Before adding code or running locally against private exports, update `.gitignore` to ignore:
- `data/`, `*.xml`, `*.csv`, `health.db`, `.venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.ruff_cache/`.

### 3. Package Layout & Streaming Parser Architecture
Use a stdlib-only Python package layout aligned with the four v0 layers in `design/v0_system_architecture.md`:
- `pyproject.toml` — minimal project metadata and `pytest` configuration (zero external runtime dependencies for the loader).
- `health_analyzer/__init__.py`
- `health_analyzer/ingestion/__init__.py`
- `health_analyzer/ingestion/apple_health_xml.py` — streaming parser library + CLI (`python3 -m health_analyzer.ingestion.apple_health_xml`).

**Memory-safe streaming invariant:**
- Parse with `xml.etree.ElementTree.iterparse(path, events=("start", "end"))` and depth tracking:
  - Capture `root` at `depth == 0`.
  - Only process direct children of `<HealthData>` (`depth == 1`), automatically skipping duplicate `<Record>` children inside `<Correlation>` and `<Workout>`.
  - Call `elem.clear()` and `root.clear()` upon completing each top-level child so RSS stays bounded by the `[start, end]` window rather than the XML file size.
  - Use a fast `YYYY-MM-DD` prefix pre-check on timestamps before full `datetime` parsing to keep parsing fast on multi-hundred-MB exports.

### 4. CLI Interface & Verification Steps
- CLI arguments: `--path` (XML file or directory containing `export.xml`), `--start YYYY-MM-DD` (optional, inclusive), `--end YYYY-MM-DD` (optional, inclusive), plus output mode/filter options finalized in Open Questions.
- **Phase 1 (Manual WAI verification):** Run the CLI on a local export over a bounded date range, compare values against the Apple Health iOS app, and verify low peak RSS memory.
- **Phase 2 (Automated unit tests):** After WAI confirmation, propose test cases in `test_<unit>_<expected_behavior>_when_<condition>` format using small synthetic XML fixtures and add `tests/test_apple_health_xml.py` verified via `pytest`.

---

## Alternatives Considered

- **Hardcoded v0-only `<Record>` allowlist vs. supporting all `<Record>` types:** A hardcoded allowlist is narrower but requires parser edits whenever additional HealthKit metrics are explored. Because all quantity `<Record>` types share an identical XML schema, supporting all `<Record>` types generically adds minimal parsing complexity while keeping downstream SQLite exposure configurable.
- **`lxml.etree.iterparse` vs. stdlib `xml.etree.ElementTree.iterparse`:** `lxml` is faster in C, but stdlib `ElementTree` matches `design/v0_system_architecture.md`, requires zero external dependencies, and streams ~1 GB exports in tens of seconds.
- **Top-level `health_analyzer/` vs. `src/health_analyzer/` layout:** Top-level `health_analyzer/` allows `python3 -m health_analyzer.ingestion.apple_health_xml` and `pytest` to work immediately without editable-install or `PYTHONPATH` boilerplate.
- **Storing raw `<Record>` rows vs. daily aggregates in SQLite:** Storing raw records puts millions of rows into SQLite and degrades query speed and LLM Text-to-SQL ergonomics; daily aggregation keeps the DB compact while still preserving full metric coverage if desired.

---

## Open Questions

We will iterate through these one at a time before finalizing the plan and implementing:

1. **Top-level XML elements to support:** Should the loader parse top-level `<Record>` only, or also `<Workout>` (including `<WorkoutStatistics>`) and/or `<ActivitySummary>`?
2. **Multi-source deduplication for cumulative activity metrics (`StepCount`, `ActiveEnergyBurned`, `BasalEnergyBurned`, `Distance*`):** Since `export.xml` omits iOS's source-priority order, should we:
   - (a) Sum all top-level records and surface distinct source counts,
   - (b) Support an optional `--source` filter / configurable source-priority list, or
   - (c) Use `<ActivitySummary>` as the authoritative source for daily rings/active energy?
3. **Sleep aggregation rules (`HKCategoryTypeIdentifierSleepAnalysis`):** Confirm:
   - Keep only asleep states (`AsleepCore`, `AsleepDeep`, `AsleepREM`, `AsleepUnspecified`, legacy `Asleep`) and exclude `InBed`/`Awake`?
   - Merge overlapping intervals across sources via interval union?
   - Attribute sleep nights using an **18:00 (6:00 PM) cutoff** (`D-1 18:00` → `D 18:00` counts toward date `D`) vs. midnight?
4. **Discrete & percentage metric rules:**
   - For multiple weigh-ins (`BodyMass`) on the same day, prefer **daily mean**, **latest**, or **minimum**?
   - Should HealthKit percentage values stored as `0.0–1.0` fractions with `unit="%"` be normalized to `0–100` or kept raw?
5. **CLI output for manual WAI verification:** Should the default output be `--mode summary` (daily aggregated metrics grouped by date & type) with optional `--mode raw` and `--type` filtering, or a different format?
6. **Downstream SQLite (`health.db`) schema direction:** Should `health.db` store:
   - (a) Only curated wide v0 tables (`daily_metrics`, `body_measurements`), or
   - (b) All daily-aggregated `<Record>` types in a normalized table (e.g., `apple_health_daily_metrics`) alongside clean curated v0 tables/views for Ollama Text-to-SQL?

---

## Human Feedback

- **2026-11-29:** Requested clarifying the full structure of Apple Health's `export.xml` before implementing so it informs both parser scope and SQLite schema design.
- **2026-11-29:** Expressed preference to support all `<Record>` types; requested materializing open design questions in this plan so we can iterate over them one at a time.
- **2026-12-04 (Pivot / Superseded):** Decided not to pursue Apple Health XML ingestion because parsing Apple Health reliably long-term is not viable and is not open-source/developer-friendly (undocumented source-priority deduplication, manual multi-hundred-MB XML exports, DTD quirks). Pivoted to open/developer-friendly sources: LoseIt CSV, Google Sheets (Training & Supplements, Physical & Mental Biomarkers, Habit Builder/Tracker), and Oura Ring v2 API. See [2026-12-04-multi-source-ingestion-and-schema.md](./2026-12-04-multi-source-ingestion-and-schema.md).
