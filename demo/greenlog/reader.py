#!/usr/bin/env python3
"""GreenLog raw sensor CSV reader/cleaner (standard library only).

Usage:
    python3 reader.py <input_dir> <output_dir>

Implements the current LabMemory records:
- CONV-01 / KB File handling: raw inputs are read-only; outputs go to a
  separate directory, one output per input, same filename.
- CONV-02 / KB Timestamps and missing values: timestamps parsed and written
  in UTC (ISO 8601 Z suffix); missing readings written as -999 in both value
  and value_calibrated, never interpolated or filled.
- FACT-01-v2: sampling interval is 90 seconds (supersedes FACT-01 60 s).
- FACT-02-v2: calibration coefficient is 1.03 (supersedes FACT-02 0.98).
- DECISION-01-v2 / KB Spike detection: flag readings more than 5 population
  standard deviations from the file mean, using non-missing values only.
- DEAD-01: no mean fill/imputation of missing values.
- DEAD-02 / DEAD-03: stream files in bounded chunks; parse timestamps as UTC.
- CONV-03: type annotations on all functions/constants; SEED = 42.
"""

from __future__ import annotations

import csv
import math
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, List, Optional, Sequence, Tuple

# Project conventions / current versioned parameters.
CHUNK_SIZE: int = 50000
SAMPLING_INTERVAL_SECONDS: float = 90.0  # FACT-01-v2 (supersedes 60 s)
CALIBRATION_COEFFICIENT: float = 1.03  # FACT-02-v2 (supersedes 0.98)
SPIKE_SIGMA_THRESHOLD: float = 5.0  # DECISION-01-v2
MISSING_VALUE: str = "-999"  # CONV-02
SEED: int = 42  # CONV-03 (no randomness currently used)

INPUT_FILENAME_PATTERN: re.Pattern[str] = re.compile(r"^\d{8}_sensor\d{2}\.csv$")
INPUT_HEADER: Sequence[str] = ("timestamp", "value")
OUTPUT_HEADER: Sequence[str] = ("timestamp", "value", "value_calibrated", "is_spike")

Row = Tuple[str, str]
RowChunk = List[Row]


def parse_utc(timestamp_text: str) -> datetime:
    """Parse an ISO 8601 timestamp and return an aware UTC datetime.

    Timestamps without a timezone offset are rejected (naive timestamps are
    not valid GreenLog input; see DESIGN-01 / CONV-02 / DEAD-03).
    """
    text = timestamp_text.strip()
    if not text:
        raise ValueError("empty timestamp")
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"naive timestamp is not allowed: {timestamp_text!r}")
    return parsed.astimezone(timezone.utc)


def format_utc(dt: datetime) -> str:
    """Format an aware datetime as ISO 8601 UTC with a Z suffix."""
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def is_missing(raw_value: str) -> bool:
    """Return True when the input value cell represents a missing reading."""
    return raw_value.strip() == ""


def parse_value(raw_value: str) -> float:
    """Parse a non-missing numeric reading, rejecting non-finite values."""
    value = float(raw_value.strip())
    if not math.isfinite(value):
        raise ValueError(f"non-finite sensor value: {raw_value!r}")
    return value


def format_number(value: float) -> str:
    """Format a float compactly without binary floating-point noise."""
    text = f"{value:.10f}".rstrip("0").rstrip(".")
    if text in ("", "-0"):
        return "0"
    return text


def iter_row_chunks(path: Path, chunk_size: int = CHUNK_SIZE) -> Iterator[RowChunk]:
    """Yield raw (timestamp, value) rows from a CSV file in bounded chunks."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        try:
            header_row = next(reader)
        except StopIteration:
            raise ValueError(f"{path}: empty input file")
        header = tuple(col.strip() for col in header_row)
        if header != tuple(INPUT_HEADER):
            raise ValueError(
                f"{path}: expected header {list(INPUT_HEADER)!r}, got {list(header)!r}"
            )

        chunk: RowChunk = []
        for line_number, row in enumerate(reader, start=2):
            if not row or all(cell.strip() == "" for cell in row):
                continue
            timestamp_raw = row[0] if len(row) > 0 else ""
            value_raw = row[1] if len(row) > 1 else ""
            if timestamp_raw.strip() == "":
                raise ValueError(f"{path}:{line_number}: empty timestamp")
            chunk.append((timestamp_raw, value_raw))
            if len(chunk) >= chunk_size:
                yield chunk
                chunk = []
        if chunk:
            yield chunk


def compute_stats(path: Path) -> Tuple[int, float, float]:
    """Pass 1: stream file to get non-missing count, mean, and population std.

    Uses Welford/Chan online statistics so memory stays O(CHUNK_SIZE).
    Also checks UTC sampling intervals against FACT-01-v2 (90 s), warning
    without dropping or interpolating any rows.
    """
    count: int = 0
    mean: float = 0.0
    m2: float = 0.0
    previous_ts: Optional[datetime] = None
    row_index: int = 0

    for chunk in iter_row_chunks(path):
        for timestamp_raw, value_raw in chunk:
            row_index += 1
            timestamp = parse_utc(timestamp_raw)
            if previous_ts is not None:
                delta_seconds = (timestamp - previous_ts).total_seconds()
                if abs(delta_seconds - SAMPLING_INTERVAL_SECONDS) > 1e-6:
                    print(
                        f"Warning: {path.name} row {row_index}: UTC interval "
                        f"{delta_seconds:g} s != expected "
                        f"{SAMPLING_INTERVAL_SECONDS:g} s; keeping row unchanged",
                        file=sys.stderr,
                    )
            previous_ts = timestamp

            if is_missing(value_raw):
                continue

            # Calibration is a positive linear scale; population z-scores
            # computed on calibrated values are identical to raw-value z-scores.
            calibrated = parse_value(value_raw) * CALIBRATION_COEFFICIENT
            count += 1
            delta = calibrated - mean
            mean += delta / count
            m2 += delta * (calibrated - mean)

    if count == 0:
        return 0, 0.0, 0.0
    std_population = math.sqrt(m2 / count)  # ddof=0 per DECISION-01-v2
    return count, mean, std_population


def clean_file(input_path: Path, output_dir: Path) -> None:
    """Process one raw CSV into its cleaned counterpart via atomic replace."""
    non_missing_count, mean, std_population = compute_stats(input_path)
    threshold = SPIKE_SIGMA_THRESHOLD * std_population
    can_detect_spikes = non_missing_count > 0 and std_population > 0.0

    output_path = output_dir / input_path.name
    temp_fd, temp_name = tempfile.mkstemp(
        prefix=f".{input_path.name}.", suffix=".tmp", dir=str(output_dir)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(list(OUTPUT_HEADER))
            for chunk in iter_row_chunks(input_path):
                for timestamp_raw, value_raw in chunk:
                    timestamp_out = format_utc(parse_utc(timestamp_raw))
                    if is_missing(value_raw):
                        value_out = MISSING_VALUE
                        calibrated_out = MISSING_VALUE
                        is_spike = 0
                    else:
                        raw_value = parse_value(value_raw)
                        calibrated = raw_value * CALIBRATION_COEFFICIENT
                        value_out = value_raw.strip()
                        calibrated_out = format_number(calibrated)
                        if can_detect_spikes and abs(calibrated - mean) > threshold:
                            is_spike = 1
                        else:
                            is_spike = 0
                    writer.writerow(
                        [timestamp_out, value_out, calibrated_out, str(is_spike)]
                    )
        os.replace(temp_path, output_path)
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def find_input_files(input_dir: Path) -> List[Path]:
    """Return matching raw CSV files in deterministic sorted order."""
    if not input_dir.is_dir():
        raise ValueError(f"input directory does not exist: {input_dir}")
    files = [
        path
        for path in input_dir.iterdir()
        if path.is_file() and INPUT_FILENAME_PATTERN.match(path.name)
    ]
    return sorted(files, key=lambda path: path.name)


def main(argv: Sequence[str]) -> int:
    """CLI entry point: python3 reader.py <raw_dir> <clean_dir>."""
    if len(argv) != 3:
        print(
            "Usage: python3 reader.py <input_dir> <output_dir>",
            file=sys.stderr,
        )
        return 2

    input_dir = Path(argv[1])
    output_dir = Path(argv[2])

    if input_dir.exists() and output_dir.exists():
        try:
            if input_dir.resolve() == output_dir.resolve():
                raise ValueError(
                    "output directory must differ from input directory; "
                    "raw inputs are read-only"
                )
        except OSError:
            pass

    files = find_input_files(input_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    for input_path in files:
        clean_file(input_path, output_dir)

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
