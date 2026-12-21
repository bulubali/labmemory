#!/usr/bin/env python3
"""Deterministic synthetic fixture generator for the GreenLog demo.

Usage: python3 gen_data.py [output_dir]      (default: ./fixture)

Creates:
  <output_dir>/raw/       synthetic sensor CSVs (seed 42)
  <output_dir>/expected/  oracle outputs computed by reference_reader.py

Fixture contents (synthetic data only):
  - night zeros (22:00-06:00 UTC reads exactly 0)
  - missing values as empty fields (~2%, deterministic)
  - anomaly spikes far beyond 5 sigma (85-120 vs a ~10 daytime signal)
  - a DST-adjacent file (Europe spring-forward, 2026-03-29) whose
    wall-clock timestamps jump +01:00 -> +02:00 while UTC spacing
    stays at the 90 s sampling interval
  - 960 rows per file (one day at 90 s sampling), three files

Python standard library only.
"""

import csv
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEED: int = 42
SAMPLING_INTERVAL_S: int = 90
ROWS_PER_FILE: int = 960
SPIKE_INDICES: tuple[int, ...] = (300, 400, 500, 600, 700)
SPIKE_VALUES: tuple[float, ...] = (95.0, 110.0, 85.0, 120.0, 100.0)
MISSING_RATE: float = 0.02


def signal_value(moment_utc: datetime, rng: random.Random) -> float:
    """Daytime signal ~10 with a slow wave; night reads exactly zero."""
    hour: int = moment_utc.hour
    if hour < 6 or hour >= 22:
        return 0.0
    minutes_since_six: float = (hour - 6) * 60 + moment_utc.minute + moment_utc.second / 60.0
    wave: float = 2.0 * math.sin(2.0 * math.pi * minutes_since_six / (16 * 60))
    return 10.0 + wave + rng.gauss(0.0, 0.5)


def format_with_offset(moment_utc: datetime, offset: timedelta) -> str:
    """Format a UTC instant as ISO-8601 wall time in the given fixed offset."""
    local: datetime = moment_utc + offset
    total_minutes: int = int(offset.total_seconds() // 60)
    sign: str = "+" if total_minutes >= 0 else "-"
    total_minutes = abs(total_minutes)
    return local.strftime("%Y-%m-%dT%H:%M:%S") + f"{sign}{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def europe_offset(moment_utc: datetime) -> timedelta:
    """Europe offset around the 2026-03-29 spring-forward (01:00 UTC switch)."""
    switch: datetime = datetime(2026, 3, 29, 1, 0, 0, tzinfo=timezone.utc)
    return timedelta(hours=2) if moment_utc >= switch else timedelta(hours=1)


def build_rows(
    start_utc: datetime, offset_fn, rng: random.Random
) -> list[tuple[str, str]]:
    """Build (timestamp, value) rows stepping 90 s in absolute time."""
    rows: list[tuple[str, str]] = []
    for index in range(ROWS_PER_FILE):
        moment: datetime = start_utc + timedelta(seconds=SAMPLING_INTERVAL_S * index)
        stamp: str = format_with_offset(moment, offset_fn(moment))
        if index in SPIKE_INDICES:
            value_text: str = f"{SPIKE_VALUES[SPIKE_INDICES.index(index)]:.3f}"
        elif index not in (0, ROWS_PER_FILE - 1) and rng.random() < MISSING_RATE:
            value_text = ""
        else:
            value_text = f"{signal_value(moment, rng):.3f}"
        rows.append((stamp, value_text))
    return rows


def write_raw_file(path: Path, rows: list[tuple[str, str]]) -> None:
    """Write one raw CSV with header timestamp,value."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "value"])
        writer.writerows(rows)


def generate(output_dir: Path) -> Path:
    """Generate raw/ and expected/ under output_dir; return output_dir."""
    rng: random.Random = random.Random(SEED)
    raw_dir: Path = output_dir / "raw"
    expected_dir: Path = output_dir / "expected"
    raw_dir.mkdir(parents=True, exist_ok=True)
    expected_dir.mkdir(parents=True, exist_ok=True)

    specs: list[tuple[str, datetime, object]] = [
        (
            "20260115_sensor01.csv",
            datetime(2026, 1, 15, 0, 0, 0, tzinfo=timezone.utc),
            lambda m: timedelta(hours=8),
        ),
        (
            "20260115_sensor02.csv",
            datetime(2026, 1, 15, 0, 0, 0, tzinfo=timezone.utc),
            lambda m: timedelta(hours=-5),
        ),
        (
            "20260329_sensor01.csv",
            datetime(2026, 3, 29, 0, 0, 0, tzinfo=timezone.utc),
            europe_offset,
        ),
    ]
    for filename, start_utc, offset_fn in specs:
        write_raw_file(raw_dir / filename, build_rows(start_utc, offset_fn, rng))

    # Oracle: run the reference implementation over the raw fixture.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import reference_reader

    exit_code: int = reference_reader.process_directory(raw_dir, expected_dir)
    if exit_code != 0:
        raise RuntimeError(f"reference_reader failed with exit code {exit_code}")
    return output_dir


def main(argv: list[str]) -> int:
    """CLI entry point: python3 gen_data.py [output_dir]."""
    output_dir: Path = Path(argv[1]) if len(argv) > 1 else Path("fixture")
    generate(output_dir)
    print(f"fixture written to {output_dir} (raw/ + expected/)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
