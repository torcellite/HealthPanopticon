#!/usr/bin/env python3
"""Stream Apple Health export.xml workouts into Google Sheets-compatible CSV files."""

from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Sequence
import xml.etree.ElementTree as ET

ACTIVITY_TO_MODALITY: dict[str, str] = {
    "HKWorkoutActivityTypeRunning": "running",
    "HKWorkoutActivityTypeJumpRope": "jump_rope",
    "HKWorkoutActivityTypeCycling": "cycling",
}

MODALITY_SPECS: dict[str, tuple[str, str, str]] = {
    "running": ("Running", "running.csv", "Distance (km)"),
    "jump_rope": ("Jump Rope", "jump_rope.csv", "Count"),
    "cycling": ("Cycling", "cycling.csv", "Distance (km)"),
}

DISTANCE_STAT_BY_MODALITY: dict[str, str] = {
    "running": "HKQuantityTypeIdentifierDistanceWalkingRunning",
    "cycling": "HKQuantityTypeIdentifierDistanceCycling",
}

DURATION_UNIT_SECONDS: dict[str, float] = {
    "min": 60.0,
    "s": 1.0,
    "sec": 1.0,
    "hr": 3600.0,
    "h": 3600.0,
}

DEFAULT_HR_THRESHOLDS: tuple[float, float, float, float] = (131.0, 145.0, 158.0, 171.0)


@dataclass(frozen=True)
class WorkoutRecord:
    """Parsed, normalized Apple Health workout ready for comparison and CSV export."""

    modality: str
    date: str
    start_dt: datetime
    end_dt: datetime
    duration_sec: int
    source_name: str
    distance_km: float | None
    zone_pcts: tuple[float, float, float, float, float] | None
    hr_rpe: int | None
    manual_rpe: str


@dataclass(frozen=True)
class ParseResult:
    """Container for kept workouts and filtering/deduplication counts."""

    workouts: list[WorkoutRecord]
    total_target_workouts: int
    skipped_date_range: int
    skipped_short: int
    skipped_overlap: int
    skipped_no_hr: int


def resolve_export_xml_path(input_path: str | Path) -> Path:
    """Resolve an Apple Health export file path from a file, inner dir, or outer dir."""
    candidate = Path(input_path).expanduser()
    if candidate.is_file():
        return candidate
    if candidate.is_dir():
        direct_xml = candidate / "export.xml"
        if direct_xml.is_file():
            return direct_xml
        nested_xml = candidate / "apple_health_export" / "export.xml"
        if nested_xml.is_file():
            return nested_xml
    raise FileNotFoundError(f"Could not locate Apple Health export.xml under: {candidate}")


def _parse_hk_datetime(value: str) -> datetime:
    """Parse Apple Health timestamp strings into timezone-aware datetimes."""
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S %z")
    except ValueError:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _source_priority(source_name: str) -> int:
    """Return lower rank for higher-priority workout sources during deduplication."""
    normalized = source_name.lower().replace("\xa0", " ")
    if "apple" in normalized and "watch" in normalized:
        return 1
    if "connect" in normalized:
        return 2
    if "hevy" in normalized:
        return 3
    if "oura" in normalized:
        return 4
    if "strava" in normalized:
        return 5
    return 6


def _display_source(source_name: str) -> str:
    """Normalize display source label without personal device prefixes."""
    normalized = source_name.lower().replace("\xa0", " ")
    if "apple" in normalized and "watch" in normalized:
        return "Apple Watch"
    return source_name.strip()


def format_duration_hhmmss(duration_sec: int) -> str:
    """Format an integer number of seconds as zero-padded HH:MM:SS."""
    clamped = max(0, duration_sec)
    hours, remainder = divmod(clamped, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def compute_hr_rpe(zone_pcts: Sequence[float] | None) -> int | None:
    """Map 5-zone HR percentages (Z1..Z5) to RPE: 10 if Z5>=25%, 8 if Z4>=35%, else 5."""
    if zone_pcts is None or len(zone_pcts) < 5:
        return None
    if zone_pcts[4] >= 25.0:
        return 10
    if zone_pcts[3] >= 35.0:
        return 8
    return 5


def extract_manual_rpe(records: Sequence[dict[str, str]]) -> str:
    """Return the latest user-entered WorkoutEffortScore from nested <Record> dicts."""
    effort_records = [
        (idx, rec)
        for idx, rec in enumerate(records)
        if rec.get("type") == "HKQuantityTypeIdentifierWorkoutEffortScore"
    ]
    if not effort_records:
        return ""
    effort_records.sort(key=lambda item: (item[1].get("creationDate", ""), item[0]))
    raw_value = effort_records[-1][1].get("value", "").strip()
    if not raw_value:
        return ""
    try:
        numeric = float(raw_value)
    except ValueError:
        return raw_value
    return str(int(numeric)) if numeric.is_integer() else raw_value


def extract_hr_zone_pcts(
    zone_groups: Sequence[list[dict[str, str]]],
) -> tuple[float, float, float, float, float] | None:
    """Compute percentage time across 5 HR zones from embedded <WorkoutZoneGroup>s."""
    for zones in zone_groups:
        if len(zones) != 5:
            continue
        durations = [float(z.get("duration", 0.0) or 0.0) for z in zones]
        total = sum(durations)
        if total <= 0.0:
            continue
        return tuple(d / total * 100.0 for d in durations)  # type: ignore[return-value]
    return None


def bucket_hr_samples_to_zone_pcts(
    hr_values: Sequence[float],
    thresholds: tuple[float, float, float, float] = DEFAULT_HR_THRESHOLDS,
) -> tuple[float, float, float, float, float] | None:
    """Bucket HR samples (bpm) into 5 zone percentages using zone boundary cutoffs."""
    if not hr_values:
        return None
    t1, t2, t3, t4 = thresholds
    counts = [0, 0, 0, 0, 0]
    for value in hr_values:
        if value < t1:
            counts[0] += 1
        elif value < t2:
            counts[1] += 1
        elif value < t3:
            counts[2] += 1
        elif value < t4:
            counts[3] += 1
        else:
            counts[4] += 1
    total = len(hr_values)
    return tuple(c / total * 100.0 for c in counts)  # type: ignore[return-value]


def _convert_distance_to_km(raw_value: str | None, unit: str) -> float | None:
    """Convert a HealthKit distance statistic string into kilometers."""
    if not raw_value:
        return None
    val = float(raw_value)
    u = unit.strip().lower()
    if u in ("km", "kilometer", "kilometers"):
        return val
    if u in ("mi", "mile", "miles", ""):
        return val * 1.609344
    if u in ("m", "meter", "meters"):
        return val / 1000.0
    return None


def _duration_seconds(duration_str: str | None, unit_str: str | None) -> int:
    """Convert HealthKit <Workout duration=...> attribute into rounded integer seconds."""
    if not duration_str:
        return 0
    factor = DURATION_UNIT_SECONDS.get((unit_str or "min").strip().lower(), 60.0)
    return round(float(duration_str) * factor)


def _deduplicate_overlapping_workouts(
    candidates: list[WorkoutRecord],
) -> tuple[list[WorkoutRecord], int]:
    """Deduplicate time-overlapping workouts within each modality by source priority."""
    by_modality: dict[str, list[WorkoutRecord]] = {}
    for workout in candidates:
        by_modality.setdefault(workout.modality, []).append(workout)

    kept: list[WorkoutRecord] = []
    dropped_overlap = 0

    for modality_items in by_modality.values():
        ordered = sorted(
            modality_items,
            key=lambda w: (_source_priority(w.source_name), -w.duration_sec, w.start_dt),
        )
        accepted: list[WorkoutRecord] = []
        for item in ordered:
            overlaps = any(
                item.start_dt < existing.end_dt and existing.start_dt < item.end_dt
                for existing in accepted
            )
            if overlaps:
                dropped_overlap += 1
            else:
                accepted.append(item)
        kept.extend(accepted)

    return kept, dropped_overlap


def parse_workouts(
    xml_path: Path,
    start_date: str | None = None,
    end_date: str | None = None,
    min_duration_sec: int = 60,
    include_top_level_hr: bool = False,
) -> ParseResult:
    """Stream export.xml and return filtered, deduplicated target cardio workouts."""
    total_target = 0
    skipped_date_range = 0
    skipped_short = 0
    raw_candidates: list[WorkoutRecord] = []
    top_level_hr: list[tuple[datetime, float]] = []

    context = ET.iterparse(xml_path, events=("start", "end"))
    _, root = next(context)
    depth = 0

    for event, elem in context:
        if event == "start":
            depth += 1
            continue

        # event == "end"
        if depth == 1:
            if elem.tag == "Workout":
                activity_type = elem.attrib.get("workoutActivityType", "")
                modality = ACTIVITY_TO_MODALITY.get(activity_type)
                if modality is not None:
                    total_target += 1
                    start_raw = elem.attrib.get("startDate", "")
                    end_raw = elem.attrib.get("endDate", "")
                    date_str = start_raw[:10]

                    in_bounds = True
                    if start_date and date_str < start_date:
                        in_bounds = False
                    if end_date and date_str > end_date:
                        in_bounds = False

                    if not in_bounds:
                        skipped_date_range += 1
                    else:
                        duration_sec = _duration_seconds(
                            elem.attrib.get("duration"),
                            elem.attrib.get("durationUnit"),
                        )
                        if duration_sec < min_duration_sec:
                            skipped_short += 1
                        else:
                            stat_type = DISTANCE_STAT_BY_MODALITY.get(modality)
                            distance_km: float | None = None
                            nested_records: list[dict[str, str]] = []
                            hr_zone_groups: list[list[dict[str, str]]] = []

                            for child in elem:
                                if child.tag == "WorkoutStatistics" and stat_type:
                                    if child.attrib.get("type") == stat_type:
                                        distance_km = _convert_distance_to_km(
                                            child.attrib.get("sum"),
                                            child.attrib.get("unit", "mi"),
                                        )
                                elif child.tag == "Record":
                                    nested_records.append(dict(child.attrib))
                                elif child.tag == "WorkoutZoneGroup":
                                    if (
                                        child.attrib.get("type")
                                        == "HKQuantityTypeIdentifierHeartRate"
                                    ):
                                        hr_zone_groups.append(
                                            [
                                                dict(z.attrib)
                                                for z in child
                                                if z.tag == "WorkoutZone"
                                            ]
                                        )

                            zone_pcts = extract_hr_zone_pcts(hr_zone_groups)
                            raw_candidates.append(
                                WorkoutRecord(
                                    modality=modality,
                                    date=date_str,
                                    start_dt=_parse_hk_datetime(start_raw),
                                    end_dt=_parse_hk_datetime(end_raw),
                                    duration_sec=duration_sec,
                                    source_name=elem.attrib.get("sourceName", ""),
                                    distance_km=distance_km,
                                    zone_pcts=zone_pcts,
                                    hr_rpe=compute_hr_rpe(zone_pcts),
                                    manual_rpe=extract_manual_rpe(nested_records),
                                )
                            )
            elif (
                include_top_level_hr
                and elem.tag == "Record"
                and elem.attrib.get("type") == "HKQuantityTypeIdentifierHeartRate"
            ):
                hr_start = elem.attrib.get("startDate", "")
                hr_date = hr_start[:10]
                if (not start_date or hr_date >= start_date) and (
                    not end_date or hr_date <= end_date
                ):
                    raw_val = elem.attrib.get("value", "")
                    if raw_val:
                        top_level_hr.append((_parse_hk_datetime(hr_start), float(raw_val)))

            elem.clear()
            root.clear()

        depth -= 1

    deduped, skipped_overlap = _deduplicate_overlapping_workouts(raw_candidates)

    if include_top_level_hr and top_level_hr:
        top_level_hr.sort(key=lambda pair: pair[0])
        hr_times = [pair[0] for pair in top_level_hr]
        hr_vals = [pair[1] for pair in top_level_hr]
        enriched: list[WorkoutRecord] = []
        for workout in deduped:
            if workout.zone_pcts is None:
                lo = bisect_left(hr_times, workout.start_dt)
                hi = bisect_right(hr_times, workout.end_dt)
                zone_pcts = bucket_hr_samples_to_zone_pcts(hr_vals[lo:hi])
                if zone_pcts is not None:
                    workout = WorkoutRecord(
                        modality=workout.modality,
                        date=workout.date,
                        start_dt=workout.start_dt,
                        end_dt=workout.end_dt,
                        duration_sec=workout.duration_sec,
                        source_name=workout.source_name,
                        distance_km=workout.distance_km,
                        zone_pcts=zone_pcts,
                        hr_rpe=compute_hr_rpe(zone_pcts),
                        manual_rpe=workout.manual_rpe,
                    )
            enriched.append(workout)
        deduped = enriched

    kept: list[WorkoutRecord] = []
    skipped_no_hr = 0
    for workout in deduped:
        if workout.zone_pcts is None:
            skipped_no_hr += 1
        else:
            kept.append(workout)

    return ParseResult(
        workouts=kept,
        total_target_workouts=total_target,
        skipped_date_range=skipped_date_range,
        skipped_short=skipped_short,
        skipped_overlap=skipped_overlap,
        skipped_no_hr=skipped_no_hr,
    )


def sort_workouts(workouts: Sequence[WorkoutRecord], sort_order: str = "desc") -> list[WorkoutRecord]:
    """Sort workouts chronologically (descending or ascending by start timestamp)."""
    reverse = sort_order == "desc"
    return sorted(workouts, key=lambda w: w.start_dt, reverse=reverse)


def csv_headers_for_modality(modality: str, rpe_column: str = "both") -> list[str]:
    """Return the CSV column header list matching the target Google Sheets tab."""
    _, _, metric_col = MODALITY_SPECS[modality]
    base = ["Date", metric_col, "Expected Time (hh:mm:ss)", "Time (hh:mm:ss)"]
    if rpe_column == "both":
        return [*base, "HR RPE (1 - 10)", "Manual RPE (1 - 10)"]
    return [*base, "RPE (1 - 10)"]


def workout_to_csv_row(
    workout: WorkoutRecord,
    rpe_column: str = "both",
    distance_decimals: int = 2,
) -> list[str]:
    """Transform a WorkoutRecord into a single formatted CSV row."""
    if workout.modality == "jump_rope" or workout.distance_km is None:
        metric_val = ""
    else:
        metric_val = f"{workout.distance_km:.{distance_decimals}f}"

    base = [
        workout.date,
        metric_val,
        "",
        format_duration_hhmmss(workout.duration_sec),
    ]
    hr_str = str(workout.hr_rpe) if workout.hr_rpe is not None else ""
    if rpe_column == "both":
        return [*base, hr_str, workout.manual_rpe]
    if rpe_column == "hr":
        return [*base, hr_str]
    if rpe_column == "manual":
        return [*base, workout.manual_rpe]
    # manual-fallback-hr
    return [*base, workout.manual_rpe if workout.manual_rpe else hr_str]


def write_modality_csvs(
    workouts: Sequence[WorkoutRecord],
    output_dir: Path,
    sort_order: str = "desc",
    rpe_column: str = "both",
    distance_decimals: int = 2,
) -> dict[str, Path]:
    """Write one CSV file per target cardio tab and return modality -> Path mapping."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    for modality, (_, filename, _) in MODALITY_SPECS.items():
        modality_workouts = sort_workouts(
            [w for w in workouts if w.modality == modality],
            sort_order=sort_order,
        )
        out_path = output_dir / filename
        headers = csv_headers_for_modality(modality, rpe_column=rpe_column)
        with out_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            for workout in modality_workouts:
                writer.writerow(
                    workout_to_csv_row(
                        workout,
                        rpe_column=rpe_column,
                        distance_decimals=distance_decimals,
                    )
                )
        written[modality] = out_path

    return written


def print_comparison_report(
    result: ParseResult,
    sort_order: str = "desc",
    distance_decimals: int = 2,
) -> None:
    """Print summary counts and side-by-side HR RPE vs Manual RPE comparison tables."""
    print(
        f"Parsed target workouts: {result.total_target_workouts} | "
        f"Kept: {len(result.workouts)} | "
        f"Skipped (date={result.skipped_date_range}, short={result.skipped_short}, "
        f"overlap={result.skipped_overlap}, no_hr={result.skipped_no_hr})"
    )

    for modality, (title, _, metric_col) in MODALITY_SPECS.items():
        items = sort_workouts(
            [w for w in result.workouts if w.modality == modality],
            sort_order=sort_order,
        )
        print(f"\n=== {title} ({len(items)} rows) ===")
        header = (
            f"{'Date':<10} | {'Source':<11} | {metric_col:<13} | {'Time':<8} | "
            f"{'Z4 %':>6} | {'Z5 %':>6} | {'HR RPE':>6} | {'Manual RPE':>10}"
        )
        print(header)
        print("-" * len(header))
        for w in items:
            metric = (
                f"{w.distance_km:.{distance_decimals}f}"
                if w.modality != "jump_rope" and w.distance_km is not None
                else "-"
            )
            z4 = f"{w.zone_pcts[3]:5.1f}%" if w.zone_pcts else "  -  "
            z5 = f"{w.zone_pcts[4]:5.1f}%" if w.zone_pcts else "  -  "
            hr_rpe = str(w.hr_rpe) if w.hr_rpe is not None else "-"
            manual_rpe = w.manual_rpe if w.manual_rpe else "-"
            print(
                f"{w.date:<10} | {_display_source(w.source_name):<11} | "
                f"{metric:>13} | {format_duration_hhmmss(w.duration_sec):<8} | "
                f"{z4:>6} | {z5:>6} | {hr_rpe:>6} | {manual_rpe:>10}"
            )


def build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for Apple Health workout import."""
    parser = argparse.ArgumentParser(
        description="Import Apple Health cardio workouts into Google Sheets CSV files."
    )
    parser.add_argument(
        "--input",
        default="~/apple_health_export",
        help="Path to export.xml or Apple Health export directory (default: ~/apple_health_export).",
    )
    parser.add_argument(
        "--output-dir",
        default="data/import",
        help="Directory to write running.csv, jump_rope.csv, and cycling.csv (default: data/import).",
    )
    parser.add_argument("--start", default=None, help="Inclusive start date (YYYY-MM-DD).")
    parser.add_argument("--end", default=None, help="Inclusive end date (YYYY-MM-DD).")
    parser.add_argument(
        "--sort",
        choices=("desc", "asc"),
        default="desc",
        help="Date sort order in output CSVs (default: desc).",
    )
    parser.add_argument(
        "--rpe-column",
        choices=("both", "hr", "manual", "manual-fallback-hr"),
        default="both",
        help="RPE column mode for CSV output (default: both).",
    )
    parser.add_argument(
        "--min-duration-sec",
        type=int,
        default=60,
        help="Drop workouts shorter than this many seconds (default: 60).",
    )
    parser.add_argument(
        "--distance-decimals",
        type=int,
        default=2,
        help="Decimal places for Distance (km) (default: 2).",
    )
    parser.add_argument(
        "--include-top-level-hr",
        action="store_true",
        help="Bucket top-level HeartRate records for workouts lacking WorkoutZoneGroup.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print comparison table without writing CSV files.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    xml_path = resolve_export_xml_path(args.input)
    result = parse_workouts(
        xml_path=xml_path,
        start_date=args.start,
        end_date=args.end,
        min_duration_sec=args.min_duration_sec,
        include_top_level_hr=args.include_top_level_hr,
    )
    print_comparison_report(
        result,
        sort_order=args.sort,
        distance_decimals=args.distance_decimals,
    )

    if not args.dry_run:
        written = write_modality_csvs(
            workouts=result.workouts,
            output_dir=Path(args.output_dir),
            sort_order=args.sort,
            rpe_column=args.rpe_column,
            distance_decimals=args.distance_decimals,
        )
        print("\nWrote CSV files:")
        for modality, path in written.items():
            print(f"  {modality}: {path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
