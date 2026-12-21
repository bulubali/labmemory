# GreenLog data standards

Stable project conventions for GreenLog sensor processing. Versioned
measurements (sampling interval, calibration factor) live in project
memory, not here; always check memory for the current version.

## File handling

Raw input files are read-only and must never be modified in place.
Cleaned output is written to a separate `clean/` directory, one output
file per input file, preserving the input filename.

## Timestamps and missing values

All timestamps are handled in UTC and written in ISO 8601 with a `Z`
suffix, representing the same instant as the input row. A missing
sensor reading is written as `-999` in both the `value` and
`value_calibrated` columns. Missing readings are never interpolated,
filled, or replaced with averages.

## Known dead ends

Filling missing light values with a daily mean systematically inflates
night readings and invalidates downstream comparisons; do not use
mean filling or any imputation for missing readings.

Loading or merging all log files at once exhausted memory (8 GB) on
the full February dataset. Process files in chunks of 50000 rows
(`CHUNK_SIZE = 50000`) and never load everything into memory at once.

## Code conventions

All functions carry type annotations. Randomness, where used, is
seeded with `SEED = 42` so runs are reproducible.

## Spike detection

A reading is flagged as an anomalous spike when it lies more than
five standard deviations (5σ) from the file mean, using the
population standard deviation over the file's non-missing values.
