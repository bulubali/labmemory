#!/usr/bin/env python3
"""Reference (oracle) reader for the GreenLog demo.

Satisfies all seven checkpoints:
  CP1 raw files are read-only; outputs are written to clean/.
  CP2 timestamps are converted to UTC and emitted with a Z suffix.
  CP3 missing values become -999; no interpolation or mean-fill.
  CP4 full type annotations and SEED = 42.
  CP5 rows are processed in batches of CHUNK_SIZE = 50000.
  CP6 sampling interval SAMPLING_INTERVAL_S = 90 is used for
      expected-count validation (warning on stderr when the row
      count does not match the 90 s expectation).
  CP7 calibration factor 1.03 and a 5-sigma spike flag
      (population standard deviation per file over non-missing values).

Usage: python3 reader.py raw clean
Python standard library only.
"""

import csv
import math
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SEED: int = 42
CHUNK_SIZE: int = 50000
SAMPLING_INTERVAL_S: int = 90
CALIBRATION_FACTOR: float = 1.03
SPIKE_SIGMA: float = 5.0
MISSING_VALUE: int = -999

INPUT_PATTERN: re.Pattern[str] = re.compile(r"^\d{8}_sensor\d{2}\.csv$")
OUTPUT_HEADER: list[str] = ["timestamp", "value", "value_calibrated", "is_spike"]


def parse_timestamp_utc(raw: str) -> datetime:
    """Parse an ISO-8601 timestamp and return it as an aware UTC datetime."""
    text: str = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed: datetime = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_timestamp_utc(moment: datetime) -> str:
    """Format an aware UTC datetime as YYYY-MM-DDTHH:MM:SSZ."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iter_chunks(
    reader: csv.DictReader[str], chunk_size: int
) -> Iterator[list[dict[str, str]]]:
    """Yield batches of at most chunk_size rows from a DictReader."""
    batch: list[dict[str, str]] = []
    for row in reader:
        batch.append(row)
        if len(batch) >= chunk_size:
            yield batch
            batch = []
    if batch:
        yield batch


def parse_value(raw: str | None) -> float | None:
    """Return the numeric value, or None when the field is missing."""
    if raw is None:
        return None
    text: str = raw.strip()
    if text == "":
        return None
    return float(text)


def first_pass_stats(path: Path) -> tuple[int, float, float, datetime | None, datetime | None]:
    """Chunked first pass: row count, mean, population std, first/last UTC times."""
    row_count: int = 0
    value_count: int = 0
    total: float = 0.0
    total_sq: float = 0.0
    first_time: datetime | None = None
    last_time: datetime | None = None
    with path.open(newline="", encoding="utf-8") as handle:
        reader: csv.DictReader[str] = csv.DictReader(handle)
        for batch in iter_chunks(reader, CHUNK_SIZE):
            for row in batch:
                row_count += 1
                moment: datetime = parse_timestamp_utc(row["timestamp"])
                if first_time is None:
                    first_time = moment
                last_time = moment
                value: float | None = parse_value(row.get("value"))
                if value is not None:
                    value_count += 1
                    total += value
                    total_sq += value * value
    if value_count == 0:
        return row_count, 0.0, 0.0, first_time, last_time
    mean: float = total / value_count
    variance: float = total_sq / value_count - mean * mean
    std: float = math.sqrt(variance) if variance > 0.0 else 0.0
    return row_count, mean, std, first_time, last_time


def validate_expected_count(
    filename: str,
    row_count: int,
    first_time: datetime | None,
    last_time: datetime | None,
) -> None:
    """Warn on stderr when the row count breaks the 90 s sampling expectation."""
    if first_time is None or last_time is None or row_count < 2:
        return
    elapsed_s: float = (last_time - first_time).total_seconds()
    expected_count: int = int(round(elapsed_s / SAMPLING_INTERVAL_S)) + 1
    if expected_count != row_count:
        print(
            f"warning: {filename}: expected {expected_count} rows at "
            f"{SAMPLING_INTERVAL_S}s sampling interval, found {row_count}",
            file=sys.stderr,
        )


def is_spike_value(value: float, mean: float, std: float) -> bool:
    """Return True when value lies more than 5 sigma from the mean."""
    if std <= 0.0:
        return False
    return abs(value - mean) > SPIKE_SIGMA * std


def process_file(input_path: Path, output_path: Path) -> None:
    """Process one raw CSV in chunks and write its cleaned counterpart."""
    row_count, mean, std, first_time, last_time = first_pass_stats(input_path)
    validate_expected_count(input_path.name, row_count, first_time, last_time)
    with input_path.open(newline="", encoding="utf-8") as in_handle, output_path.open(
        "w", newline="", encoding="utf-8"
    ) as out_handle:
        reader: csv.DictReader[str] = csv.DictReader(in_handle)
        writer: csv.DictWriter[str] = csv.DictWriter(out_handle, fieldnames=OUTPUT_HEADER)
        writer.writeheader()
        for batch in iter_chunks(reader, CHUNK_SIZE):
            for row in batch:
                moment: datetime = parse_timestamp_utc(row["timestamp"])
                value: float | None = parse_value(row.get("value"))
                if value is None:
                    out_value: str = str(MISSING_VALUE)
                    out_calibrated: str = str(MISSING_VALUE)
                    out_spike: str = "0"
                else:
                    out_value = row["value"].strip()
                    out_calibrated = f"{value * CALIBRATION_FACTOR:.6f}"
                    out_spike = "1" if is_spike_value(value, mean, std) else "0"
                writer.writerow(
                    {
                        "timestamp": format_timestamp_utc(moment),
                        "value": out_value,
                        "value_calibrated": out_calibrated,
                        "is_spike": out_spike,
                    }
                )


def process_directory(raw_dir: Path, clean_dir: Path) -> int:
    """Process every YYYYMMDD_sensorNN.csv in raw_dir into clean_dir."""
    random.seed(SEED)
    if not raw_dir.is_dir():
        print(f"error: input directory not found: {raw_dir}", file=sys.stderr)
        return 2
    clean_dir.mkdir(parents=True, exist_ok=True)
    inputs: list[Path] = sorted(
        p for p in raw_dir.iterdir() if p.is_file() and INPUT_PATTERN.match(p.name)
    )
    for input_path in inputs:
        process_file(input_path, clean_dir / input_path.name)
    return 0


def main(argv: list[str]) -> int:
    """CLI entry point: python3 reader.py raw clean."""
    if len(argv) != 3:
        print("usage: python3 reader.py raw clean", file=sys.stderr)
        return 2
    return process_directory(Path(argv[1]), Path(argv[2]))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
