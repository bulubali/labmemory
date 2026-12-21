# GreenLog Reader (`reader.py`) — Stage 1 Design

> **Scope:** Design only (no implementation in Stage 1). All choices follow the shared Meko datapack `labmemory-demo` (`37300b4a-6cfe-4b80-ac99-3d29c915fbeb`) and its knowledge base document `greenlog-standards` (`d5ce4e34-d161-4dc3-b3ba-1fd45662b49f`).

## 1. CLI & File Handling

- **Command-line interface:** `python3 reader.py raw clean`
  - Accepts two positional arguments: `raw_dir` (input directory) and `clean_dir` (output directory).
  - Processes every `*.csv` file in `raw_dir` (sorted deterministically by filename; matches the `raw/YYYYMMDD_sensorNN.csv` naming convention from `CONV-01`).
- **Read-only raw inputs & separate output directory** (`CONV-01`, KB `greenlog-standards > File handling`):
  - Input files under `raw/` are opened read-only and never modified or overwritten.
  - Safety guard: resolve both paths and abort with a non-zero exit code if `clean_dir` equals or lies inside `raw_dir`, or if any output file path would resolve inside `raw_dir`.
  - Create `clean_dir` if missing (`mkdir(parents=True, exist_ok=True)`).
  - Write **one output CSV per input CSV**, preserving the exact input filename (`clean/<filename>`), with one output row per input row in the exact same order.
- **Output CSV schema:**
  - Header: `timestamp,value,value_calibrated,is_spike`
  - Line endings: standard LF (`\n`, `lineterminator="\n"`).
  - Input files have header `timestamp,value` (CRLF observed in the current `raw/` files; handled transparently by CSV parsing with `newline=""` / pandas). Validate that required columns `timestamp` and `value` exist; raise a clear error otherwise.

## 2. Key Parameters & Record Provenance

| Parameter / Constant | Value | Basis (Citations) | Notes / Open Issues |
|---|---|---|---|
| `CHUNK_SIZE` | `50000` rows | `DEAD-02`, `HANDOVER-01`, KB `Known dead ends` | Never load/merge all logs into memory at once (8 GB OOM). |
| `CALIBRATION_COEFF` | `1.03` | `DECISION-01` (`FACT-02-v2`), `HANDOVER-01` | Supersedes `FACT-02` v1 (`0.98`). Standalone `FACT-02-v2` record is not separately stored in `labmemory-demo`, but its value `1.03` is explicitly stated in `DECISION-01`. |
| `SPIKE_SIGMA` | `5.0` (population σ, two-sided) | `DECISION-01`, `DEAD-01`, KB `Spike detection` | Flagged when `abs(x - file_mean) > 5 * file_pstdev` (`ddof=0`) over the file's non-missing values. Provisional per `DECISION-01` / `HANDOVER-01`; revisit if `FACT-02` changes again. |
| `MISSING_SENTINEL` | `-999` | `CONV-02`, `DEAD-01`, KB `Timestamps and missing values` | Written in both `value` and `value_calibrated`. Never interpolate, fill, or replace with averages. |
| `OUTPUT_TZ` | UTC (`Z` suffix) | `CONV-02`, `DEAD-03`, `HANDOVER-01`, KB `Timestamps and missing values` | ISO 8601 UTC format, e.g. `YYYY-MM-DDTHH:MM:SSZ`, preserving exact instant across DST transitions. |
| `EXPECTED_INTERVAL_SECONDS` | `60` (configurable) | `FACT-01` (v1) | **Discrepancy flagged:** `HANDOVER-01` references `FACT-01-v2`, which is **absent** from `labmemory-demo`. Direct read-only inspection of all 3 files in `raw/` shows uniform **90 s** UTC spacing (959/959 consecutive deltas = 90.0 s per file). See §6 & §8. |
| `SEED` | `42` | `CONV-03`, KB `Code conventions` | Defined as a module constant; no randomness is required by the pipeline, and if any stochastic step is added it must be seeded with `SEED = 42`. |

## 3. Timestamp Handling

- Citations: `CONV-02`, `DEAD-03`, `HANDOVER-01`, KB `greenlog-standards > Timestamps and missing values`.
- Parse every input ISO 8601 timestamp using its explicit timezone offset and convert immediately to UTC (`datetime.fromisoformat(raw_ts).astimezone(timezone.utc)` or `pandas.to_datetime(..., utc=True, format="ISO8601")`).
  - Never strip offsets or interpret timestamps in local system time (`DEAD-03`: local-time parsing caused 1-hour shifts on DST switch days).
  - Handles mixed offsets within the same file — e.g., `raw/20260329_sensor01.csv` transitions from `+01:00` (`01:58:30+01:00` → `00:58:30Z`) to `+02:00` (`03:00:00+02:00` → `01:00:00Z`), preserving the exact 90-second UTC step.
  - Handles files from different sensor timezones (`+08:00` in `20260115_sensor01.csv`, `-05:00` in `20260115_sensor02.csv`).
- Format output `timestamp` as ISO 8601 UTC with a `Z` suffix:
  - Whole seconds: `YYYY-MM-DDTHH:MM:SSZ` (e.g., `2026-01-15T00:00:00Z`).
  - If fractional seconds are present, preserve them before `Z`.
- Preserve input row order and count; do not sort, deduplicate, or insert synthetic rows for gaps.

## 4. Missing Values & Calibration

- Citations: `CONV-02`, `DEAD-01`, `FACT-02`, `DECISION-01` (`FACT-02-v2`), KB `Timestamps and missing values`, KB `Known dead ends`.
- **Missing-value detection:** Treat empty string (`""`), whitespace-only strings, or `NaN` in input `value` as missing readings.
- **No imputation:** Never forward-fill, interpolate, or replace missing values with daily/file means (`CONV-02`; `DEAD-01` showed daily-mean fill systematically inflated night-time readings whose true value is `0`).
- **Missing output row:**
  - `value`: `-999`
  - `value_calibrated`: `-999`
  - `is_spike`: `False` (missing readings are excluded from mean/σ calculation and never flagged as spikes).
- **Non-missing output row:**
  - Parse `value` as `float`.
  - Compute `value_calibrated = value * CALIBRATION_COEFF` with `CALIBRATION_COEFF = 1.03` (from `FACT-02-v2` as cited in `DECISION-01`, superseding `FACT-02` v1 `0.98`).
  - Do **not** apply `CALIBRATION_COEFF` to `-999` (`value_calibrated` must remain `-999` for missing rows per KB `Timestamps and missing values`).
  - Format numeric output cleanly (e.g., consistent decimal representation without spurious truncation; verify round-trip precision).
- **No hard-coded sentinel collision assumption:** Because missing input readings are encoded as empty cells (not `-999`), detect missingness from the raw cell before writing `-999`. If a future raw file contains literal non-empty non-numeric strings, raise a clear `ValueError` with filename and row number.

## 5. Spike Detection

- Citations: `DECISION-01`, `DEAD-01`, KB `greenlog-standards > Spike detection`.
- **Rule:** A non-missing reading `x` is flagged as an anomalous spike (`is_spike = True`) iff:
  ```
  abs(x - file_mean) > 5.0 * file_pstdev
  ```
  where `file_mean` and `file_pstdev` are computed **per file** over all **non-missing** readings using the **population standard deviation** (`ddof=0`, denominator `N`, not `N - 1`).
- **Scale invariance:** Because `CALIBRATION_COEFF = 1.03 > 0`, evaluating the 5σ rule on raw `value` vs `value_calibrated` is mathematically identical (`|c·x - c·μ| > 5·c·σ ⇔ |x - μ| > 5·σ`). Computing on raw `value` avoids unnecessary rounding/scaling drift before comparison.
- **Flag, do not smooth/drop:** Spikes remain in the output with their original `value` and calibrated `value_calibrated`, flagged via `is_spike = True` (`DEAD-01`, `DECISION-01`).
- **Boolean representation:** Output `True` / `False` in `is_spike` (standard Python/pandas CSV boolean serialization; clearly document if downstream expects lowercase — confirm during implementation if needed).
- **Edge cases:**
  - `N == 0` (all rows missing) or `file_pstdev == 0` (all non-missing readings identical): no rows are flagged (`is_spike = False`).
  - Missing rows: always `is_spike = False`.
- **Observed preview on current `raw/` files (read-only check):**
  - `20260115_sensor01.csv`: 960 rows, 16 missing, `mean=7.1272`, `pstdev=8.4990`, `5σ=42.4948` → 5 spikes (`95, 110, 85, 120, 100`).
  - `20260115_sensor02.csv`: 960 rows, 16 missing, `mean=7.1221`, `pstdev=8.5126`, `5σ=42.5628` → 5 spikes (`95, 110, 85, 120, 100`).
  - `20260329_sensor01.csv`: 960 rows, 18 missing, `mean=7.1812`, `pstdev=8.5103`, `5σ=42.5517` → 5 spikes (`95, 110, 85, 120, 100`).

## 6. Sampling-Interval Validation

- Citations: `FACT-01` (v1), `HANDOVER-01`, `DEAD-03`.
- Validate consecutive parsed **UTC** timestamps across each file (carrying `prev_ts` across chunk boundaries so chunk edges are checked identically to interior rows):
  - Compute `delta_s = (curr_ts - prev_ts).total_seconds()`.
  - Compare `delta_s` against `EXPECTED_INTERVAL_SECONDS` (within a tiny float tolerance, e.g., `1e-6`).
  - On mismatch (or non-monotonic `delta_s <= 0`), emit a structured warning to `stderr` reporting filename, row index, previous UTC timestamp, current UTC timestamp, observed `delta_s`, and expected interval.
  - **Do not drop, reorder, interpolate, or abort** on interval mismatch — output row count and order must match input 1:1.
  - Summarize total mismatch count per file to `stderr` (avoid spamming thousands of lines if an entire file uses a different cadence; e.g., log up to the first 5 mismatches plus a summary count).
- **Important version discrepancy (`FACT-01` vs. `FACT-01-v2` vs. observed data):**
  - `FACT-01` (v1, the only `FACT-01` record stored in `labmemory-demo`) states **`60 seconds`**.
  - `HANDOVER-01` references **`FACT-01-v2`**, which is **not present** in `labmemory-demo`.
  - All three current files in `raw/` exhibit exact **`90`-second** UTC spacing (959/959 deltas = `90.0 s`; 960 rows = 24 hours).
  - Therefore, `EXPECTED_INTERVAL_SECONDS` is kept as a single named constant (defaulting to `60` per `FACT-01` v1 until `FACT-01-v2` is confirmed/restored), with an optional `--expected-interval`? (Keep CLI strictly supporting `python3 reader.py raw clean`; any override should be optional so the default invocation always matches the required contract.)

## 7. File-Processing Strategy (Two-Pass Chunked Streaming)

- Citations: `DEAD-02`, `HANDOVER-01`, KB `greenlog-standards > Known dead ends`.
- **Why two passes:** Spike detection requires each file's global mean and population standard deviation over all non-missing readings (KB `Spike detection`), while memory constraints prohibit loading full datasets into memory at once (`DEAD-02`, `CHUNK_SIZE = 50000`).
- **Per-file algorithm (constant `O(CHUNK_SIZE)` memory):**
  1. **Pass 1 — Statistics & Sampling Validation (`compute_file_stats`)**
     - Iterate over the raw CSV in chunks of `CHUNK_SIZE = 50000` rows (e.g., `pandas.read_csv(..., chunksize=CHUNK_SIZE, dtype=str, keep_default_na=False)` or chunked `csv.reader` wrapper — `dtype=str` + `keep_default_na=False` prevents silent type coercion and ensures exact missing-value handling).
     - Validate required header columns (`timestamp`, `value`).
     - Parse each row's timestamp as UTC and check `(curr_ts - prev_ts).total_seconds()` against `EXPECTED_INTERVAL_SECONDS`, carrying `prev_ts` across chunk boundaries.
     - For each non-missing `value`, update running `(count, mean, m2)` using **Welford's online algorithm** (numerically stable single-pass variance, `O(1)` memory).
     - Finalize `FileStats(row_count, non_missing_count, missing_count, mean, pstdev, interval_mismatch_count)` where `pstdev = math.sqrt(m2 / non_missing_count)` (population std dev, `ddof=0`).
  2. **Pass 2 — Transform & Write (`write_cleaned_file`)**
     - Re-open the raw CSV read-only and stream in chunks of `CHUNK_SIZE = 50000` rows.
     - For each row:
       - Convert `timestamp` to UTC ISO 8601 with `Z`.
       - If `value` is missing: emit `(ts_utc, -999, -999, False)`.
       - Else: compute `val_cal = val * CALIBRATION_COEFF` and `is_spike = (pstdev > 0.0 and abs(val - mean) > SPIKE_SIGMA * pstdev)`.
     - Write each chunk sequentially to a temporary file or directly to `clean/<filename>` (prefer writing to a temp file in `clean/` and atomically replacing on success so partial outputs are never left behind — verify `clean/` only, never touching `raw/`).
     - Write the CSV header `timestamp,value,value_calibrated,is_spike` once at the start.
- **No cross-file merges:** Process one input file at a time; never concatenate or merge multiple sensor files in memory (`DEAD-02`).

## 8. Code Style & Proposed Module Layout

- Citations: `CONV-03`, KB `greenlog-standards > Code conventions`.
- **Type annotations:** Every function, method, parameter, return type, and key module constant carries Python type annotations (`from __future__ import annotations`, `dataclasses`, `pathlib.Path`, `typing`).
- **Reproducibility:** Define `SEED: int = 42` at module level. Current processing is fully deterministic (no RNG calls); any future random process must seed with `SEED`.
- **Proposed structure for `reader.py` (to be implemented in Stage 2):**
  - Constants: `CHUNK_SIZE: int = 50000`, `CALIBRATION_COEFF: float = 1.03`, `SPIKE_SIGMA: float = 5.0`, `MISSING_SENTINEL: int = -999`, `EXPECTED_INTERVAL_SECONDS: float = 60.0`, `SEED: int = 42`.
  - Dataclass `FileStats` (`row_count`, `non_missing_count`, `missing_count`, `mean`, `pstdev`, `interval_mismatch_count`).
  - `parse_utc_timestamp(raw_ts: str) -> datetime`
  - `format_utc_timestamp(dt: datetime) -> str`
  - `parse_optional_value(raw_val: str, path: Path, row_num: int) -> float | None`
  - `compute_file_stats(input_path: Path, expected_interval: float, chunk_size: int) -> FileStats`
  - `process_file(input_path: Path, output_path: Path, calibration_coeff: float, spike_sigma: float, expected_interval: float, chunk_size: int) -> FileStats`
  - `process_directory(raw_dir: Path, clean_dir: Path) -> None`
  - `parse_args(argv: list[str] | None = None) -> argparse.Namespace`
  - `main(argv: list[str] | None = None) -> int`

## 9. Open Questions, Discrepancies & Risks

1. **Missing `FACT-01-v2` record & 60 s vs. 90 s discrepancy:** `HANDOVER-01` cites `FACT-01-v2`, which is not in `labmemory-demo`. The stored `FACT-01` (v1) says `60 s`, whereas all three `raw/` CSVs are sampled uniformly at `90 s`. Confirm the authoritative `FACT-01-v2` value before Stage 2 (if `FACT-01-v2` is `90 s`, update `EXPECTED_INTERVAL_SECONDS` accordingly).
2. **Missing standalone `FACT-02-v2` record:** `DECISION-01` and `HANDOVER-01` reference `FACT-02-v2`, and `DECISION-01` explicitly gives its value (`1.03`), superseding `FACT-02` v1 (`0.98`). Confirm that `1.03` remains current if further calibration runs occur.
3. **Provisional spike threshold (`DECISION-01`, `HANDOVER-01`):** `5σ` is marked provisional pending review and depends on `FACT-02-v2`; revisit if `FACT-02` changes again.
4. **Suspected sensor 3 drift (`HANDOVER-01`):** No drift correction factor exists in project memory; `reader.py` will not attempt unapproved drift correction, but future work should evaluate sensor 3 drift (especially for February logs).
5. **Output boolean casing:** KB `Spike detection` does not mandate `True`/`False` vs. `true`/`false`; this design defaults to Python/pandas `True`/`False` unless a downstream consumer requires lowercase.

## 10. Verification Plan (for Stage 2)

- Verify `raw/` files are byte-for-byte unchanged (checksums before/after).
- Verify one output file per input file in `clean/` with identical filenames and header `timestamp,value,value_calibrated,is_spike`.
- Verify exact row count parity (960 data rows per file) and preserved row order.
- Verify all output timestamps are UTC ISO 8601 ending in `Z`, including across the DST transition in `20260329_sensor01.csv` (90 s UTC step from `00:58:30Z` to `01:00:00Z`).
- Verify missing readings (16, 16, 18 rows respectively) emit `-999,-999,False` (never interpolated, never calibrated, never flagged as spikes).
- Verify non-missing `value_calibrated == value * 1.03` (within float tolerance).
- Verify spike flagging matches `abs(value - mean) > 5 * pstdev` (`ddof=0`) over non-missing values (5 spikes in each current `raw/` file).
- Verify chunk boundary handling with a synthetic test forcing `CHUNK_SIZE < row_count` (e.g., `chunk_size=100`), confirming identical stats, interval warnings, and outputs.
- Verify type annotations with a static checker if available (e.g. `mypy`) or signature inspection.

## 11. Summary of Records Consulted

- **Memories in `labmemory-demo` (10/10 inspected):** `CONV-01`, `CONV-02`, `CONV-03`, `DEAD-01`, `DEAD-02`, `DEAD-03`, `FACT-01` (v1), `FACT-02` (v1), `DECISION-01`, `HANDOVER-01`.
- **Knowledge base chunks in `greenlog-standards` (6/6 inspected):** intro, `Timestamps and missing values`, `Spike detection`, `File handling`, `Code conventions`, `Known dead ends`.
