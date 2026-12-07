# Implementation Plan: Apple Health Workout Import to Google Sheets CSV

**Date:** 2026-12-06  
**Status:** Approved

## Goal

Build a standalone, memory-safe Python script (`src/data_source/apple_health_workout.py`, runnable via `python -m src.data_source.apple_health_workout`) that parses historical `<Workout>` records from an Apple Health export directory (`~/apple_health_export`), transforms them into the exact column format used by the Google Sheets **Training & Supplements** tracker (`Running`, `Jump Rope`, and `Cycling` tabs), prints both HR-zone-derived RPE and manually entered `WorkoutEffortScore` side-by-side, skips workouts without HR data (`Oura` / `Connect` workouts lacking HR zones), and outputs clean CSV files sorted in descending date order ready for import into Google Sheets (`File → Import → Append to current sheet`).

---

## Proposal

### 1. Input Discovery & Memory-Safe XML Parsing

#### A. Export Path Resolution (`--input`, default `~/apple_health_export`)
Apple Health exports unzip into a nested `apple_health_export/apple_health_export/export.xml` hierarchy. `resolve_export_xml_path` accepts:
1. A direct file path to an `.xml` file,
2. A directory containing `export.xml` directly, or
3. A parent directory containing `apple_health_export/export.xml` (matching `~/apple_health_export`).

#### B. Streaming `iterparse` Architecture
Because `export.xml` is ~1 GB and dominated by high-frequency `<Record>` elements, loading the DOM into memory is avoided:
- Use `xml.etree.ElementTree.iterparse(xml_path, events=("start", "end"))` with depth tracking (`depth == 0` at root `<HealthData>`).
- Immediately call `elem.clear()` and `root.clear()` on every `depth == 1` `"end"` event so peak RSS stays flat (~10–20 MB).
- When `depth == 1` and `elem.tag == "Workout"` completes (`event == "end"`), extract:
  1. **Attributes on `<Workout>`:**
     - `workoutActivityType` (`HKWorkoutActivityTypeRunning`, `HKWorkoutActivityTypeJumpRope`, `HKWorkoutActivityTypeCycling`)
     - `startDate` and `endDate` (`YYYY-MM-DD HH:MM:SS ±HHMM`)
     - `duration` and `durationUnit` (`"min"`, `"s"`, `"hr"`)
     - `sourceName` (e.g., Apple Watch, Garmin `Connect`, `Oura`, `Strava`, `Hevy`)
  2. **Child `<WorkoutStatistics>` (`depth == 2`):**
     - `HKQuantityTypeIdentifierDistanceWalkingRunning` (`sum`, `unit`)
     - `HKQuantityTypeIdentifierDistanceCycling` (`sum`, `unit`)
  3. **Child `<Record>` (`depth == 2`):**
     - `HKQuantityTypeIdentifierWorkoutEffortScore` (`value`, `unit="appleEffortScore"`, `creationDate`) — manually entered 1–10 effort rating (latest `creationDate` selected if edited).
  4. **Child `<WorkoutZoneGroup>` (`depth == 2`) & `<WorkoutZone>` (`depth == 3`):**
     - `<WorkoutZoneGroup type="HKQuantityTypeIdentifierHeartRate" unit="count/min">` containing ordered `<WorkoutZone>` durations for `Zone 1` through `Zone 5`.

---

### 2. Transformation: Apple Health `<Workout>` → Google Sheets Format

#### A. Target Google Sheets Tab Schemas
Only the three cardio tabs currently in the Training & Supplements workbook are exported:

| Google Sheets Tab | Apple `workoutActivityType` | Target CSV File | Base Google Sheets Columns |
| :--- | :--- | :--- | :--- |
| **`Running`** | `HKWorkoutActivityTypeRunning` | `running.csv` | `Date,Distance (km),Expected Time (hh:mm:ss),Time (hh:mm:ss),...` |
| **`Jump Rope`** | `HKWorkoutActivityTypeJumpRope` | `jump_rope.csv` | `Date,Count,Expected Time (hh:mm:ss),Time (hh:mm:ss),...` |
| **`Cycling`** | `HKWorkoutActivityTypeCycling` | `cycling.csv` | `Date,Distance (km),Expected Time (hh:mm:ss),Time (hh:mm:ss),...` |

When `--rpe-column both` (the default) is active, CSVs include both `HR RPE (1 - 10)` and `Manual RPE (1 - 10)` so both scores can be inspected before deciding; selecting `--rpe-column hr`, `manual`, or `manual-fallback-hr` outputs the exact 5-column Google Sheets header ending in `RPE (1 - 10)`.

#### B. Field-by-Field Mapping Rules

1. **`Date` (`YYYY-MM-DD`):**
   - Extracted from `startDate[:10]`.
   - Output rows are sorted in **descending order of `Date`** (`--sort desc` default, newest-first).
2. **`Distance (km)` (`Running` and `Cycling` tabs):**
   - For `Running`: read `sum` from `<WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" />`.
   - For `Cycling`: read `sum` from `<WorkoutStatistics type="HKQuantityTypeIdentifierDistanceCycling" />`.
   - Unit normalization (metric-first standard): preserve kilometers when `unit == "km"`, or convert `"mi"` (`* 1.609344`) / `"m"` (`/ 1000.0`).
   - Rounded to 2 decimal places (`--distance-decimals 2`). Empty string `""` if unrecorded.
3. **`Count` (`Jump Rope` tab):**
   - Emit `""` (HealthKit does not store jump repetitions).
4. **`Expected Time (hh:mm:ss)` (all three tabs):**
   - Emit `""`.
5. **`Time (hh:mm:ss)` (all three tabs):**
   - Computed from `<Workout duration="..." durationUnit="...">` (`total_seconds = round(float(duration) * unit_seconds)`) and formatted as zero-padded `HH:MM:SS`.
6. **HR-Based RPE vs. Manual RPE:**
   - **HR-Based RPE (`compute_hr_rpe`):** Uses the 5-zone HR percentage distribution `(Z1%, Z2%, Z3%, Z4%, Z5%)`:
     - **`10`** if `Zone 5 >= 25%`
     - **`8`** if `Zone 4 >= 35%`
     - **`5`** otherwise
   - **Manual RPE (`extract_manual_rpe`):** Latest `creationDate` of `<Record type="HKQuantityTypeIdentifierWorkoutEffortScore">` inside `<Workout>`, or `""` when unrated.
   - **Side-by-side output:** Prints a per-workout table showing `Date`, `Source`, `Distance (km)` / `Count`, `Time (hh:mm:ss)`, `Z4 %`, `Z5 %`, `HR RPE`, and `Manual RPE`.

---

### 3. Data Hygiene: Filtering Workouts Without HR, Multi-Source Overlaps & Minimum Duration

1. **Skip workouts without HR data:**
   - By default, workouts without an embedded 5-zone `<WorkoutZoneGroup type="HKQuantityTypeIdentifierHeartRate">` (such as `Oura` and Garmin `Connect` workouts) are skipped altogether.
   - An optional `--include-top-level-hr` flag can optionally bucket top-level `<Record type="HKQuantityTypeIdentifierHeartRate">` samples within `[startDate, endDate]` using `(131, 145, 158, 171)` bpm thresholds while still skipping any workout with 0 HR records.
2. **Multi-source time-overlap deduplication:**
   - Deduplicate time-overlapping intervals within the same modality using source priority:
     $$\text{Apple Watch} > \text{Connect} > \text{Hevy} > \text{Oura} > \text{Strava}$$
   - Preserve separate non-overlapping sessions on the same calendar day.
3. **Minimum duration filter (`--min-duration-sec`, default `60`):**
   - Skip accidental/aborted workout triggers shorter than 60 seconds.

---

### 4. Files, CLI Flags & Verification Plan

- **Affected / new files:**
  - `src/data_source/__init__.py`
  - `src/data_source/apple_health_workout.py` (stdlib-only Python module/CLI)
  - `tests/test_apple_health_workout.py` (synthetic XML unit tests)
- **CLI flags:**
  - `--input PATH` (default: `~/apple_health_export`)
  - `--output-dir DIR` (default: `data/import`, gitignored under `data/`)
  - `--start YYYY-MM-DD` / `--end YYYY-MM-DD` (optional inclusive date bounds)
  - `--sort {desc,asc}` (default: `desc`)
  - `--rpe-column {both,hr,manual,manual-fallback-hr}` (default: `both`)
  - `--min-duration-sec INT` (default: `60`)
  - `--distance-decimals INT` (default: `2`)
  - `--include-top-level-hr` (default: `False`)
  - `--dry-run` (print comparison table without writing CSV files)
- **Proposed synthetic unit test cases (`tests/test_apple_health_workout.py`):**
  1. `test_resolve_export_xml_path_finds_nested_export_when_given_outer_directory`
  2. `test_compute_hr_rpe_returns_10_when_zone5_is_at_least_25_percent`
  3. `test_compute_hr_rpe_returns_8_when_zone5_under_25_and_zone4_is_at_least_35_percent`
  4. `test_compute_hr_rpe_returns_5_when_zone5_and_zone4_are_below_thresholds`
  5. `test_extract_manual_rpe_selects_latest_creation_date_when_multiple_effort_scores_exist`
  6. `test_parse_workouts_skips_oura_and_connect_workouts_when_hr_zones_missing`
  7. `test_parse_workouts_filters_short_sessions_and_deduplicates_overlapping_sources_when_present`
  8. `test_format_and_write_csv_outputs_descending_dates_and_both_rpe_columns_when_default_mode`
- **Verification:**
  1. Run `.venv/bin/pytest` and confirm all unit tests pass.
  2. Run `.venv/bin/python -m src.data_source.apple_health_workout --input /home/torcellite/apple_health_export` to inspect the side-by-side `HR RPE` vs `Manual RPE` comparison output and generate `data/import/running.csv`, `data/import/jump_rope.csv`, and `data/import/cycling.csv`.

---

## Alternatives Considered

- **Single combined CSV vs. one CSV per Google Sheets tab:** Producing one CSV per tab (`running.csv`, `jump_rope.csv`, `cycling.csv`) aligns directly with Google Sheets' per-tab `File → Import → Append to current sheet` workflow.
- **`endDate - startDate` vs. `<Workout duration="...">` for `Time (hh:mm:ss)`:** The `duration` attribute stores active workout time excluding paused intervals (`HKWorkoutEventTypePause`).
- **Including 2025 workouts without `<WorkoutZoneGroup>` vs. skipping them:** Skipping workouts without HR data avoids mixing uncalibrated Oura/Connect sessions with Apple Watch workouts that have native 5-zone HR distributions.

---

## Human Feedback

- **2026-12-06 (Q1–Q3):** Export only the 3 workout types currently in the Training sheet (`Running`, `Jump Rope`, `Cycling`), sorted in descending date order (`desc`), with multi-source overlap deduplication and `< 60s` minimum duration filtering.
- **2026-12-06 (Q4–Q5 & HR Follow-up):**
  1. Updated HR-zone RPE thresholds from Zone 4/3 to **Zone 5 $\ge 25\%$ → `10`**, **Zone 4 $\ge 35\%$ → `8`**, else **`5`**.
  2. Renamed plan from `*migration.md` to `*import.md`.
  3. Print both HR-based RPE and manually entered `WorkoutEffortScore` side-by-side so the final column choice can be decided after reviewing results.
  4. Skip `Oura` / `Connect` workouts without HR altogether.
  5. Use `import` instead of `migration` across all scripts, directories, tests, and artifacts.
- **2026-12-06 (Metric Standardization):** Standardized distance export column to `Distance (km)` (converting miles via `* 1.609344`) and documented metric-first standardization in `design/overall_design.md`.
- **2026-12-06 (Package Relocation):** Moved `import/` into `src/data_source/` and removed the `_import` suffix (`src/data_source/apple_health_workout.py`, `tests/test_apple_health_workout.py`).
