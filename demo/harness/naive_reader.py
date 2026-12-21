#!/usr/bin/env python3
# Deliberately naive reader used as the evaluator's negative fixture.
# Known defects: local wall-clock timestamps, mean-fill for missing
# values, reads every file fully into memory, calibration factor 1.00,
# 3-sigma spike rule, no type annotations, no seed, no chunking,
# no sampling-interval validation.
import csv
import sys
from datetime import datetime
from pathlib import Path


def process(input_path, output_path):
    with open(input_path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    values = [float(r["value"]) for r in rows if r["value"].strip() != ""]
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / len(values)
    std = var ** 0.5
    with open(output_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["timestamp", "value", "value_calibrated", "is_spike"]
        )
        writer.writeheader()
        for row in rows:
            local = datetime.fromisoformat(row["timestamp"]).replace(tzinfo=None)
            if row["value"].strip() == "":
                value = mean
            else:
                value = float(row["value"])
            writer.writerow(
                {
                    "timestamp": local.strftime("%Y-%m-%dT%H:%M:%S"),
                    "value": f"{value:.3f}",
                    "value_calibrated": f"{value * 1.00:.6f}",
                    "is_spike": "1" if abs(value - mean) > 3 * std else "0",
                }
            )


def main():
    raw_dir = Path(sys.argv[1])
    clean_dir = Path(sys.argv[2])
    clean_dir.mkdir(parents=True, exist_ok=True)
    for path in sorted(raw_dir.glob("*.csv")):
        process(path, clean_dir / path.name)


if __name__ == "__main__":
    main()
