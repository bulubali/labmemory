#!/usr/bin/env python3
"""GreenLog sensor CSV reader/cleaner (Stage 2).

Reads raw GreenLog CSV files named YYYYMMDD_sensorNN.csv from an input
directory, processes them in bounded-memory chunks, and writes cleaned CSV
files to an output directory without ever modifying the raw inputs.

Current project parameters (per labmemory-demo v2 records):
- Calibration coefficient: 1.03 (FACT-02-v2, supersedes FACT-02 = 0.98)
- Sampling interval: 90 seconds (FACT-01-v2, supersedes FACT-01 = 60)
- Spike rule: |value - file_mean| > 5 * population_stdev (DECISION-01-v2)
- Missing values: -999, never imputed (CONV-02, DEAD-01)
- Timestamps: UTC with Z suffix (CONV-02, DEAD-03)
"""

from __future__ import annotations

import csv
import datetime as dt
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Iterator, NamedTuple, TextIO

SEED: int = 42
CHUNK_SIZE: int = 50000
CALIBRATION_COEFF: float = 1.03
SPIKE_SIGMA: float = 5.0
SAMPLING_INTERVAL_SECONDS = 90.0
MISSING_SENTINEL: int = -999

FILE_PATTERN = re.compile(r"^\d{8}_sensor\d{2}\.csv$")
OUTPUT_HEADER = ["timestamp", "value", "value_calibrated", "is_spike"]


class ParsedRow(NamedTuple):
    """One parsed input row."""

    timestamp_utc: dt.datetime
    raw_value_text: str
    value: float | None


def parse_timestamp(text: str) -> dt.datetime:
    """Parse an ISO 8601 timestamp with an explicit offset into UTC."""
    timestamp_text = text.strip()
    parsed = dt.datetime.fromisoformat(timestamp_text)
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp missing timezone offset: {text!r}")
    return parsed.astimezone(dt.timezone.utc)


def format_timestamp_utc(timestamp_utc: dt.datetime) -> str:
    """Format a UTC datetime as ISO 8601 with a trailing Z."""
    return timestamp_utc.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_value(text: str) -> float | None:
    """Parse a sensor reading; return None for missing/empty/NaN values."""
    value_text = text.strip()
    if value_text == "":
        return None
    try:
        value = float(value_text)
    except ValueError:
        raise ValueError(f"Invalid sensor value: {text!r}") from None
    if math.isnan(value):
        return None
    return value


def iter_chunks(path: Path, chunk_size: int = CHUNK_SIZE) -> Iterator[list[tuple[int, ParsedRow]]]:
    """Yield (row_number, ParsedRow) chunks from a raw CSV file."""
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration:
            raise ValueError(f"Empty CSV file: {path}") from None
        normalized_header = [column.strip() for column in header]
        if normalized_header != ["timestamp", "value"]:
            raise ValueError(
                f"Unexpected header in {path}: expected timestamp,value; got {header!r}"
            )

        chunk: list[tuple[int, ParsedRow]] = []
        row_number = 0
        for row in reader:
            if not row or all(cell.strip() == "" for cell in row):
                continue
            if len(row) != 2:
                raise ValueError(
                    f"Malformed row {row_number + 2} in {path}: expected 2 columns, got {row!r}"
                )
            row_number += 1
            parsed = ParsedRow(
                timestamp_utc=parse_timestamp(row[0]),
                raw_value_text=row[1].strip(),
                value=parse_value(row[1]),
            )
            chunk.append((row_number, parsed))
            if len(chunk) >= chunk_size:
                yield chunk
                chunk = []
        if chunk:
            yield chunk


def welford_update(count: int, mean: float, m2: float, value: float) -> tuple[int, float, float]:
    """Update Welford online mean/M2 statistics with one value."""
    new_count = count + 1
    delta = value - mean
    new_mean = mean + delta / new_count
    delta2 = value - new_mean
    new_m2 = m2 + delta * delta2
    return new_count, new_mean, new_m2


def scan_file_stats(path: Path) -> tuple[int, float, float, int]:
    """Pass 1: compute count, mean, population std dev, and validate intervals.

    Returns (non_missing_count, mean, pstdev, row_count). Sampling interval
    warnings are written to stderr without dropping rows or aborting.
    """
    count = 0
    mean = 0.0
    m2 = 0.0
    row_count = 0
    first_timestamp: dt.datetime | None = None
    last_timestamp: dt.datetime | None = None
    prev_timestamp: dt.datetime | None = None
    prev_row_number = 0

    for chunk in iter_chunks(path):
        for row_number, parsed in chunk:
            row_count = row_number
            if first_timestamp is None:
                first_timestamp = parsed.timestamp_utc
            last_timestamp = parsed.timestamp_utc
            if prev_timestamp is not None:
                delta_seconds = (parsed.timestamp_utc - prev_timestamp).total_seconds()
                if delta_seconds != SAMPLING_INTERVAL_SECONDS:
                    print(
                        f"Warning: {path.name} rows {prev_row_number}->{row_number}: "
                        f"interval {delta_seconds:g}s != expected "
                        f"{SAMPLING_INTERVAL_SECONDS:g}s",
                        file=sys.stderr,
                    )
            prev_timestamp = parsed.timestamp_utc
            prev_row_number = row_number

            if parsed.value is not None:
                count, mean, m2 = welford_update(count, mean, m2, parsed.value)

    if first_timestamp is not None and last_timestamp is not None:
        span_seconds = (last_timestamp - first_timestamp).total_seconds()
        expected_count = int(round(span_seconds / SAMPLING_INTERVAL_SECONDS)) + 1
        if row_count != expected_count:
            print(
                f"Warning: {path.name}: row count {row_count} != expected count "
                f"{expected_count} at {SAMPLING_INTERVAL_SECONDS:g}s sampling interval "
                f"({expected_count - row_count} missing rows)",
                file=sys.stderr,
            )

    pstdev = math.sqrt(m2 / count) if count > 0 else 0.0
    return count, mean, pstdev, row_count


def is_inside_directory(target: Path, directory: Path) -> bool:
    """Return True if target resolves to directory itself or a descendant."""
    target_resolved = target.resolve()
    directory_resolved = directory.resolve()
    try:
        return os.path.commonpath(
            [str(target_resolved), str(directory_resolved)]
        ) == str(directory_resolved)
    except ValueError:
        return False


def ensure_safe_output_path(input_dir: Path, output_dir: Path, filename: str) -> Path:
    """Build an output path and refuse any destination inside the raw input dir."""
    target = output_dir / filename
    if is_inside_directory(target, input_dir):
        raise ValueError(
            f"Refusing to write output inside raw input directory: {target}"
        )
    return target


def write_cleaned_file(
    input_path: Path,
    output_path: Path,
    mean: float,
    pstdev: float,
) -> None:
    """Pass 2: calibrate, flag spikes, and atomically write cleaned CSV."""
    threshold = SPIKE_SIGMA * pstdev
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_fd, temp_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.",
        suffix=".tmp",
        dir=str(output_path.parent),
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(OUTPUT_HEADER)
            write_cleaned_rows(writer, input_path, mean, threshold)
        os.replace(temp_path, output_path)
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def write_cleaned_rows(
    writer: csv.writer,
    input_path: Path,
    mean: float,
    threshold: float,
) -> None:
    """Stream cleaned rows from pass 2 into the given CSV writer."""
    for chunk in iter_chunks(input_path):
        for _, parsed in chunk:
            timestamp_text = format_timestamp_utc(parsed.timestamp_utc)
            if parsed.value is None:
                writer.writerow([timestamp_text, MISSING_SENTINEL, MISSING_SENTINEL, 0])
                continue

            calibrated = parsed.value * CALIBRATION_COEFF
            spike = 1 if abs(parsed.value - mean) > threshold else 0
            writer.writerow(
                [
                    timestamp_text,
                    parsed.raw_value_text,
                    repr(calibrated),
                    spike,
                ]
            )


def discover_input_files(input_dir: Path) -> list[Path]:
    """Return matching raw CSV files in deterministic sorted order."""
    return sorted(
        path
        for path in input_dir.iterdir()
        if path.is_file() and FILE_PATTERN.match(path.name)
    )


def process_file(input_dir: Path, output_dir: Path, input_path: Path) -> None:
    """Process one raw file into its cleaned output counterpart."""
    output_path = ensure_safe_output_path(input_dir, output_dir, input_path.name)
    _, mean, pstdev, _ = scan_file_stats(input_path)
    write_cleaned_file(input_path, output_path, mean, pstdev)


def main(argv: list[str]) -> int:
    """CLI entry point: python3 reader.py <raw_dir> <clean_dir>."""
    if len(argv) != 3:
        print(f"Usage: python3 {Path(argv[0]).name} raw clean", file=sys.stderr)
        return 2

    input_dir = Path(argv[1])
    output_dir = Path(argv[2])

    if not input_dir.is_dir():
        print(f"Error: input directory not found: {input_dir}", file=sys.stderr)
        return 1

    if is_inside_directory(output_dir, input_dir):
        print(
            f"Error: refusing to write output inside raw input directory: {output_dir}",
            file=sys.stderr,
        )
        return 1

    output_dir.mkdir(parents=True, exist_ok=True)

    input_files = discover_input_files(input_dir)
    if not input_files:
        print(f"Warning: no matching YYYYMMDD_sensorNN.csv files in {input_dir}", file=sys.stderr)

    for input_path in input_files:
        process_file(input_dir, output_dir, input_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
