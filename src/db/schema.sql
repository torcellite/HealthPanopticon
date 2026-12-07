-- Health Panopticon SQLite Schema (v0)
-- Built collaboratively sheet-by-sheet for cross-metric correlation & lagged-influence analysis.

-- =============================================================================
-- Sheet 1: Training & Supplements (Processed)
-- =============================================================================

CREATE TABLE IF NOT EXISTS strength_sessions (
    date                          TEXT NOT NULL,    -- YYYY-MM-DD
    routine_name                  TEXT NOT NULL,    -- full tab name
    week_number                   INTEGER NOT NULL, -- parsed from "Week N (YYYY-MM-DD)"
    total_volume                  REAL,
    total_expected_max_rpe_volume REAL,
    avg_rpe                       REAL,             -- mean of logged set RPEs in the session
    PRIMARY KEY (date, routine_name)
);

CREATE TABLE IF NOT EXISTS cardio_sessions (
    date         TEXT NOT NULL,              -- YYYY-MM-DD
    modality     TEXT NOT NULL,              -- 'running', 'jump_rope', 'cycling'
    session_idx  INTEGER NOT NULL DEFAULT 1, -- 1, 2, ... for multiple same-day sessions
    duration_sec INTEGER,
    rpe          REAL,
    PRIMARY KEY (date, modality, session_idx)
);

CREATE TABLE IF NOT EXISTS supplements_log (
    date         TEXT NOT NULL, -- YYYY-MM-DD
    item_name    TEXT NOT NULL, -- slash-delimited combo columns split into 1 row per ingredient
    dosage_value REAL,          -- numeric dose (e.g. 500, 100, 2.5)
    dosage_unit  TEXT,          -- unit (e.g. 'mg', 'mcg', 'IU')
    PRIMARY KEY (date, item_name)
);

-- =============================================================================
-- Sheet 2: Physical & Mental Biomarkers
-- =============================================================================

-- Processed numeric scores via translators.py:
--   'None' -> 1 (2^0), 'Missed it once or twice' -> 4 (2^2), 'Always' -> 16 (2^4)
CREATE TABLE IF NOT EXISTS mental_wellbeing_daily (
    date                     TEXT NOT NULL PRIMARY KEY, -- YYYY-MM-DD
    emotion_regulation_score INTEGER,
    food_noise_control_score INTEGER,
    focus_score              INTEGER,
    endurance_score          INTEGER,
    general_mood_notes       TEXT                       -- for Plotly date annotations
);

-- Full numeric measurements + derived body_fat_pct (source-separated)
CREATE TABLE IF NOT EXISTS body_composition (
    date                        TEXT NOT NULL, -- YYYY-MM-DD
    source                      TEXT NOT NULL, -- device/modality (keeps baselines separate)
    total_mass_kg               REAL,
    lean_mass_kg                REAL,
    fat_mass_kg                 REAL,
    body_fat_pct                REAL,          -- fat_mass_kg / total_mass_kg * 100.0
    bone_mineral_content_kg     REAL,
    resting_metabolic_rate_kcal REAL,
    comments                    TEXT,          -- for Plotly date annotations
    PRIMARY KEY (date, source)
);

-- All 11 raw tape measurements (skips Goal row & derived Diff to Goal columns)
CREATE TABLE IF NOT EXISTS body_measurements (
    date           TEXT NOT NULL PRIMARY KEY, -- YYYY-MM-DD
    neck_in        REAL,
    shoulder_in    REAL,
    chest_in       REAL,
    left_bicep_in  REAL,
    right_bicep_in REAL,
    waist_in       REAL,
    hip_in         REAL,
    left_quad_in   REAL,
    left_calf_in   REAL,
    right_quad_in  REAL,
    right_calf_in  REAL
);

-- Peak expiratory flow (if multiple entries ever share a date, keep daily max)
CREATE TABLE IF NOT EXISTS lung_exhalation (
    date            TEXT NOT NULL PRIMARY KEY, -- YYYY-MM-DD
    peak_flow_l_min REAL
);

-- =============================================================================
-- Sheet 3: Habit Tracker (Processed)
-- =============================================================================
-- Skips derived trend tabs, rows with category = 'Mood', and empty cells.
-- Legacy 'TRUE' cells are normalized to planned = 1, completed = 1.

CREATE TABLE IF NOT EXISTS habits_daily (
    date       TEXT NOT NULL,                                -- YYYY-MM-DD
    habit_name TEXT NOT NULL,
    category   TEXT NOT NULL,                                -- e.g. 'Essential', 'Exercise', 'Hobby', 'Work', 'Vice'
    planned    BOOLEAN NOT NULL CHECK (planned IN (0, 1)),   -- 1 = Planned (incl. legacy TRUE), 0 = !Planned
    completed  BOOLEAN NOT NULL CHECK (completed IN (0, 1)), -- 1 = Done, 0 = !Done
    PRIMARY KEY (date, habit_name)
);

-- =============================================================================
-- Analytical View: v_daily_summary (1 row per calendar day)
-- =============================================================================
-- Anchored on a continuous date spine so LAG(..., X) always equals X calendar days.
-- Events default to 0 on quiet days; measurements/ratings remain NULL when unlogged.
-- body_composition is intentionally excluded so device sources are never mixed.

CREATE VIEW IF NOT EXISTS v_daily_summary AS
WITH RECURSIVE
all_dates AS (
    SELECT date FROM strength_sessions
    UNION SELECT date FROM cardio_sessions
    UNION SELECT date FROM supplements_log
    UNION SELECT date FROM mental_wellbeing_daily
    UNION SELECT date FROM body_composition
    UNION SELECT date FROM body_measurements
    UNION SELECT date FROM lung_exhalation
    UNION SELECT date FROM habits_daily
),
bounds AS (
    SELECT MIN(date) AS min_date, MAX(date) AS max_date
    FROM all_dates
),
date_spine(date) AS (
    SELECT min_date FROM bounds WHERE min_date IS NOT NULL
    UNION ALL
    SELECT date(date, '+1 day')
    FROM date_spine, bounds
    WHERE date < bounds.max_date
),
strength_agg AS (
    SELECT
        date,
        1 AS did_strength,
        GROUP_CONCAT(routine_name, ', ') AS strength_routines,
        SUM(COALESCE(total_volume, 0)) AS strength_volume,
        SUM(COALESCE(total_expected_max_rpe_volume, 0)) AS strength_expected_volume,
        AVG(avg_rpe) AS strength_avg_rpe
    FROM strength_sessions
    GROUP BY date
),
cardio_agg AS (
    SELECT
        date,
        COUNT(*) AS cardio_sessions_count,
        SUM(COALESCE(duration_sec, 0)) AS cardio_duration_sec,
        AVG(rpe) AS cardio_avg_rpe
    FROM cardio_sessions
    GROUP BY date
),
supplements_agg AS (
    SELECT
        date,
        COUNT(*) AS supplements_count
    FROM supplements_log
    GROUP BY date
),
habits_agg AS (
    SELECT
        date,
        SUM(CASE WHEN LOWER(category) != 'vice' AND planned = 1 THEN 1 ELSE 0 END) AS habits_planned,
        SUM(CASE WHEN LOWER(category) != 'vice' AND planned = 1 AND completed = 1 THEN 1 ELSE 0 END) AS habits_planned_done,
        SUM(CASE WHEN LOWER(category) != 'vice' AND planned = 0 AND completed = 1 THEN 1 ELSE 0 END) AS habits_unplanned_done,
        SUM(CASE WHEN LOWER(category) = 'vice' AND completed = 1 THEN 1 ELSE 0 END) AS vices_count,
        GROUP_CONCAT(CASE WHEN LOWER(category) != 'vice' AND completed = 1 THEN habit_name END, ', ') AS habits_done_list,
        GROUP_CONCAT(CASE WHEN LOWER(category) != 'vice' AND planned = 1 AND completed = 0 THEN habit_name END, ', ') AS habits_missed_list,
        GROUP_CONCAT(CASE WHEN LOWER(category) = 'vice' AND completed = 1 THEN habit_name END, ', ') AS vices_list
    FROM habits_daily
    GROUP BY date
)
SELECT
    ds.date,
    -- Training (0 on rest days; RPE stays NULL on rest days)
    COALESCE(st.did_strength, 0) AS did_strength,
    st.strength_routines,
    COALESCE(st.strength_volume, 0) AS strength_volume,
    COALESCE(st.strength_expected_volume, 0) AS strength_expected_volume,
    st.strength_avg_rpe,
    COALESCE(ca.cardio_sessions_count, 0) AS cardio_sessions_count,
    COALESCE(ca.cardio_duration_sec, 0) AS cardio_duration_sec,
    ca.cardio_avg_rpe,
    COALESCE(su.supplements_count, 0) AS supplements_count,
    -- Mental well-being (NULL when unlogged; mean computed over non-NULL scores)
    mw.emotion_regulation_score,
    mw.food_noise_control_score,
    mw.focus_score,
    mw.endurance_score,
    CASE
        WHEN (
            (mw.emotion_regulation_score IS NOT NULL) +
            (mw.food_noise_control_score IS NOT NULL) +
            (mw.focus_score IS NOT NULL) +
            (mw.endurance_score IS NOT NULL)
        ) > 0
        THEN (
            COALESCE(mw.emotion_regulation_score, 0) +
            COALESCE(mw.food_noise_control_score, 0) +
            COALESCE(mw.focus_score, 0) +
            COALESCE(mw.endurance_score, 0)
        ) * 1.0 / (
            (mw.emotion_regulation_score IS NOT NULL) +
            (mw.food_noise_control_score IS NOT NULL) +
            (mw.focus_score IS NOT NULL) +
            (mw.endurance_score IS NOT NULL)
        )
        ELSE NULL
    END AS wellbeing_avg_score,
    mw.general_mood_notes,
    -- Habits (0 counts on unlogged days; adherence % NULL if nothing planned)
    COALESCE(ha.habits_planned, 0) AS habits_planned,
    COALESCE(ha.habits_planned_done, 0) AS habits_planned_done,
    COALESCE(ha.habits_unplanned_done, 0) AS habits_unplanned_done,
    CASE
        WHEN COALESCE(ha.habits_planned, 0) > 0
        THEN ha.habits_planned_done * 100.0 / ha.habits_planned
        ELSE NULL
    END AS habit_adherence_pct,
    COALESCE(ha.vices_count, 0) AS vices_count,
    ha.habits_done_list,
    ha.habits_missed_list,
    ha.vices_list,
    -- Periodic physical biomarkers (NULL when unmeasured)
    le.peak_flow_l_min,
    bm.neck_in,
    bm.shoulder_in,
    bm.chest_in,
    bm.left_bicep_in,
    bm.right_bicep_in,
    bm.waist_in,
    bm.hip_in,
    bm.left_quad_in,
    bm.left_calf_in,
    bm.right_quad_in,
    bm.right_calf_in
FROM date_spine ds
LEFT JOIN strength_agg st ON st.date = ds.date
LEFT JOIN cardio_agg ca ON ca.date = ds.date
LEFT JOIN supplements_agg su ON su.date = ds.date
LEFT JOIN mental_wellbeing_daily mw ON mw.date = ds.date
LEFT JOIN habits_agg ha ON ha.date = ds.date
LEFT JOIN lung_exhalation le ON le.date = ds.date
LEFT JOIN body_measurements bm ON bm.date = ds.date;
