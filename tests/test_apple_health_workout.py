"""Unit tests for src/data_source/apple_health_workout.py using synthetic XML fixtures."""

from __future__ import annotations

import csv
from pathlib import Path
import textwrap

import pytest

from src.data_source import apple_health_workout as _MOD


def _write_xml(tmp_path: Path, body: str) -> Path:
    xml_path = tmp_path / "export.xml"
    xml_path.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n{textwrap.dedent(body)}\n</HealthData>\n',
        encoding="utf-8",
    )
    return xml_path


def _zone_group_xml(z1: float, z2: float, z3: float, z4: float, z5: float) -> str:
    return f"""
    <WorkoutZoneGroup type="HKQuantityTypeIdentifierHeartRate" source="system" unit="count/min">
      <WorkoutZone maximum="131" duration="{z1}" durationUnit="min" />
      <WorkoutZone minimum="131" maximum="145" duration="{z2}" durationUnit="min" />
      <WorkoutZone minimum="145" maximum="158" duration="{z3}" durationUnit="min" />
      <WorkoutZone minimum="158" maximum="171" duration="{z4}" durationUnit="min" />
      <WorkoutZone minimum="171" duration="{z5}" durationUnit="min" />
    </WorkoutZoneGroup>
    """


def test_resolve_export_xml_path_finds_nested_export_when_given_outer_directory(
    tmp_path: Path,
) -> None:
    nested_dir = tmp_path / "apple_health_export"
    nested_dir.mkdir()
    nested_xml = nested_dir / "export.xml"
    nested_xml.write_text("<HealthData />", encoding="utf-8")

    assert _MOD.resolve_export_xml_path(tmp_path) == nested_xml
    assert _MOD.resolve_export_xml_path(nested_dir) == nested_xml
    assert _MOD.resolve_export_xml_path(nested_xml) == nested_xml

    with pytest.raises(FileNotFoundError):
        _MOD.resolve_export_xml_path(tmp_path / "missing")


def test_compute_hr_rpe_returns_10_when_zone5_is_at_least_25_percent() -> None:
    assert _MOD.compute_hr_rpe((5.0, 10.0, 20.0, 40.0, 25.0)) == 10
    assert _MOD.compute_hr_rpe((0.0, 5.0, 10.0, 30.0, 55.0)) == 10


def test_compute_hr_rpe_returns_8_when_zone5_under_25_and_zone4_is_at_least_35_percent() -> None:
    assert _MOD.compute_hr_rpe((5.0, 10.0, 26.0, 35.0, 24.0)) == 8
    assert _MOD.compute_hr_rpe((0.0, 2.0, 18.0, 60.0, 20.0)) == 8


def test_compute_hr_rpe_returns_5_when_zone5_and_zone4_are_below_thresholds() -> None:
    assert _MOD.compute_hr_rpe((40.0, 30.0, 15.0, 10.0, 5.0)) == 5
    assert _MOD.compute_hr_rpe((10.0, 15.0, 30.0, 34.9, 10.1)) == 5
    assert _MOD.compute_hr_rpe(None) is None


def test_extract_manual_rpe_selects_latest_creation_date_when_multiple_effort_scores_exist() -> None:
    records = [
        {
            "type": "HKQuantityTypeIdentifierWorkoutEffortScore",
            "value": "6",
            "creationDate": "2026-09-21 12:00:09 -0800",
        },
        {
            "type": "HKQuantityTypeIdentifierEstimatedWorkoutEffortScore",
            "value": "9",
            "creationDate": "2026-09-21 12:05:00 -0800",
        },
        {
            "type": "HKQuantityTypeIdentifierWorkoutEffortScore",
            "value": "7",
            "creationDate": "2026-09-21 12:01:38 -0800",
        },
    ]
    assert _MOD.extract_manual_rpe(records) == "7"
    assert _MOD.extract_manual_rpe([]) == ""


def test_parse_workouts_skips_oura_and_connect_workouts_when_hr_zones_missing(
    tmp_path: Path,
) -> None:
    xml_path = _write_xml(
        tmp_path,
        f"""
        <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="40" durationUnit="min"
                 sourceName="Oura" startDate="2026-08-01 07:00:00 -0800" endDate="2026-08-01 07:40:00 -0800">
          <WorkoutStatistics type="HKQuantityTypeIdentifierActiveEnergyBurned" sum="400" unit="Cal" />
        </Workout>
        <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="35" durationUnit="min"
                 sourceName="Connect" startDate="2026-08-02 07:00:00 -0800" endDate="2026-08-02 07:35:00 -0800">
          <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" sum="3.10" unit="mi" />
        </Workout>
        <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="30" durationUnit="min"
                 sourceName="Test Apple Watch" startDate="2026-08-03 07:00:00 -0800" endDate="2026-08-03 07:30:00 -0800">
          <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" sum="3.156" unit="mi" />
          {_zone_group_xml(0.0, 2.0, 5.0, 13.0, 10.0)}
          <Record type="HKQuantityTypeIdentifierWorkoutEffortScore" value="7" creationDate="2026-08-03 07:31:00 -0800" />
        </Workout>
        """,
    )

    result = _MOD.parse_workouts(xml_path)
    assert result.total_target_workouts == 3
    assert result.skipped_no_hr == 2
    assert len(result.workouts) == 1
    assert result.workouts[0].date == "2026-08-03"
    assert result.workouts[0].hr_rpe == 10
    assert result.workouts[0].manual_rpe == "7"


def test_parse_workouts_filters_short_sessions_and_deduplicates_overlapping_sources_when_present(
    tmp_path: Path,
) -> None:
    xml_path = _write_xml(
        tmp_path,
        f"""
        <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="0.05" durationUnit="min"
                 sourceName="Oura" startDate="2026-08-05 08:00:00 -0800" endDate="2026-08-05 08:00:03 -0800" />
        <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="32" durationUnit="min"
                 sourceName="Connect" startDate="2026-08-06 09:02:00 -0800" endDate="2026-08-06 09:34:00 -0800">
          <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" sum="3.00" unit="mi" />
          {_zone_group_xml(2.0, 5.0, 10.0, 15.0, 0.0)}
        </Workout>
        <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="31" durationUnit="min"
                 sourceName="User Apple Watch" startDate="2026-08-06 09:00:00 -0800" endDate="2026-08-06 09:33:00 -0800">
          <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" sum="3.12" unit="mi" />
          {_zone_group_xml(1.0, 2.0, 5.0, 20.0, 3.0)}
          <Record type="HKQuantityTypeIdentifierWorkoutEffortScore" value="8" creationDate="2026-08-06 09:34:00 -0800" />
        </Workout>
        <Workout workoutActivityType="HKWorkoutActivityTypeJumpRope" duration="15" durationUnit="min"
                 sourceName="User Apple Watch" startDate="2026-08-06 18:00:00 -0800" endDate="2026-08-06 18:15:00 -0800">
          {_zone_group_xml(12.0, 3.0, 0.0, 0.0, 0.0)}
        </Workout>
        """,
    )

    result = _MOD.parse_workouts(xml_path)
    assert result.skipped_short == 1
    assert result.skipped_overlap == 1
    assert len(result.workouts) == 2

    by_modality = {w.modality: w for w in result.workouts}
    assert set(by_modality) == {"running", "jump_rope"}
    assert "Apple Watch" in by_modality["running"].source_name
    assert by_modality["running"].distance_km == pytest.approx(3.12 * 1.609344)
    assert by_modality["running"].hr_rpe == 8
    assert by_modality["running"].manual_rpe == "8"
    assert by_modality["jump_rope"].hr_rpe == 5
    assert by_modality["jump_rope"].manual_rpe == ""


def test_format_and_write_csv_outputs_descending_dates_and_both_rpe_columns_when_default_mode(
    tmp_path: Path,
) -> None:
    xml_path = _write_xml(
        tmp_path,
        f"""
        <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="25.5" durationUnit="min"
                 sourceName="Test Apple Watch" startDate="2026-08-01 07:00:00 -0800" endDate="2026-08-01 07:25:30 -0800">
          <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" sum="2.50" unit="mi" />
          {_zone_group_xml(0.0, 0.0, 5.0, 15.0, 5.5)}
          <Record type="HKQuantityTypeIdentifierWorkoutEffortScore" value="6" creationDate="2026-08-01 07:26:00 -0800" />
        </Workout>
        <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="40.0" durationUnit="min"
                 sourceName="Test Apple Watch" startDate="2026-08-10 07:00:00 -0800" endDate="2026-08-10 07:40:00 -0800">
          <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" sum="4.126" unit="mi" />
          {_zone_group_xml(0.0, 2.0, 5.0, 13.0, 20.0)}
          <Record type="HKQuantityTypeIdentifierWorkoutEffortScore" value="8" creationDate="2026-08-10 07:41:00 -0800" />
        </Workout>
        <Workout workoutActivityType="HKWorkoutActivityTypeCycling" duration="65.0" durationUnit="min"
                 sourceName="Test Apple Watch" startDate="2026-08-05 16:00:00 -0800" endDate="2026-08-05 17:05:00 -0800">
          <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceCycling" sum="16.09344" unit="km" />
          {_zone_group_xml(10.0, 25.0, 20.0, 10.0, 0.0)}
          <Record type="HKQuantityTypeIdentifierWorkoutEffortScore" value="7" creationDate="2026-08-05 17:06:00 -0800" />
        </Workout>
        <Workout workoutActivityType="HKWorkoutActivityTypeJumpRope" duration="12.0" durationUnit="min"
                 sourceName="Test Apple Watch" startDate="2026-08-07 18:00:00 -0800" endDate="2026-08-07 18:12:00 -0800">
          {_zone_group_xml(10.0, 2.0, 0.0, 0.0, 0.0)}
        </Workout>
        """,
    )

    result = _MOD.parse_workouts(xml_path)
    out_dir = tmp_path / "out"
    written = _MOD.write_modality_csvs(result.workouts, out_dir, sort_order="desc", rpe_column="both")

    with written["running"].open(encoding="utf-8") as fh:
        running_rows = list(csv.reader(fh))
    assert running_rows == [
        [
            "Date",
            "Distance (km)",
            "Expected Time (hh:mm:ss)",
            "Time (hh:mm:ss)",
            "HR RPE (1 - 10)",
            "Manual RPE (1 - 10)",
        ],
        ["2026-08-10", "6.64", "", "00:40:00", "10", "8"],
        ["2026-08-01", "4.02", "", "00:25:30", "8", "6"],
    ]

    with written["jump_rope"].open(encoding="utf-8") as fh:
        jump_rows = list(csv.reader(fh))
    assert jump_rows == [
        [
            "Date",
            "Count",
            "Expected Time (hh:mm:ss)",
            "Time (hh:mm:ss)",
            "HR RPE (1 - 10)",
            "Manual RPE (1 - 10)",
        ],
        ["2026-08-07", "", "", "00:12:00", "5", ""],
    ]

    with written["cycling"].open(encoding="utf-8") as fh:
        cycling_rows = list(csv.reader(fh))
    assert cycling_rows == [
        [
            "Date",
            "Distance (km)",
            "Expected Time (hh:mm:ss)",
            "Time (hh:mm:ss)",
            "HR RPE (1 - 10)",
            "Manual RPE (1 - 10)",
        ],
        ["2026-08-05", "16.09", "", "01:05:00", "5", "7"],
    ]
