# GreenLog Reader (`reader.py`) — Design Document

> **Stage 1 deliverable (design only — no implementation code yet).**
> Grounded in shared Meko datapack `labmemory` (`48487d51-b8fb-423d-990a-35eefb68843b`) and its Knowledge Base document **GreenLog data standards** (`b2b2aa1a-637a-4aa3-909f-75e38ff2af6c`).

---

## 1. Purpose, CLI, and I/O Contract

- **CLI**: `python3 reader.py <raw_dir> <clean_dir>` (e.g., `python3 reader.py raw clean`).
- **Input format**: Read-only CSV files named `raw/YYYYMMDD_sensorNN.csv` (`CONV-01`; KB: *File handling*) with header `timestamp,value`, ISO 8601 timestamps carrying timezone offsets, and empty values denoting missing readings. Raw files in the workspace use CRLF (`\r\n`) line endings, so files are opened with universal newline handling (`newline=""` / pandas CSV reader).
- **Output format**: One cleaned CSV per input file in `<clean_dir>`, preserving the exact input filename (`CONV-01`; KB: *File handling*), header `timestamp,value,value_calibrated,is_spike`, one output row per input row in the exact same order, and LF (`\n`) line endings.
- **Safety guard**: Before processing, resolve both paths and abort with a non-zero exit status if `<clean_dir>` equals `<raw_dir>` or resides inside `<raw_dir>`, ensuring raw logs are never overwritten or modified in place (`CONV-01`; KB: *File handling*).
- **Directory creation & atomic write**: Create `<clean_dir>` if missing. Write each file to a temporary sibling file inside `<clean_dir>` (e.g., `.<filename>.tmp`) and atomically replace `<clean_dir>/<filename>` on success so partial failures never corrupt existing outputs (`CONV-01`).
- **Deterministic file ordering**: Process input files matching `*.csv` in sorted filename order, one file at a time — never concatenating or merging across files (`CONV-03`, `DEAD-02`; KB: *File handling*).

---

## 2. Configuration Constants & Datapack Version Status

| Parameter | Chosen Value | Source / Record Citation | Status & Version Notes |
|---|---|---|---|
| `CHUNK_SIZE` | `50000` rows | `DEAD-02`, `HANDOVER-01`; KB: *Known dead ends* | Active |
| `SAMPLING_INTERVAL_SECONDS` | `90` seconds | `FACT-01` (v1, superseded), `HANDOVER-01` (cites `FACT-01-v2`), raw data verification | **Discrepancy flagged** — see §2.1 |
| `CALIBRATION_COEFF` | `1.03` | `FACT-02-v2` via `DECISION-01`, `HANDOVER-01` (supersedes `FACT-02` v1 = `0.98`) | **Standalone v2 missing** — see §2.2 |
| `SPIKE_SIGMA` | `5.0` | `DECISION-01`; KB: *Spike detection* | Provisional (`HANDOVER-01`) |
| `MISSING_SENTINEL` | `-999` | `CONV-02`, `DEAD-01`; KB: *Timestamps and missing values* | Active |
| `SEED` | `42` | `CONV-03`; KB: *Code conventions* | Active |

### 2.1 Sampling Interval Discrepancy (`FACT-01` vs `FACT-01-v2` vs Raw Data)
- Only `FACT-01` v1 (60 seconds, "assumed... based on the initial project brief") is stored directly in `labmemory` (`memory_count = 10`).
- However, `HANDOVER-01` explicitly references `FACT-01-v2`, indicating that v1 has been superseded, even though the standalone `FACT-01-v2` record is **not present** in the datapack.
- Inspection of all three files currently under `raw/` (`20260115_sensor01.csv`, `20260115_sensor02.csv`, `20260329_sensor01.csv`) shows **960 rows each** spanning exactly `00:00:00Z` to `23:58:30Z` with uniform consecutive UTC deltas of **90.0 seconds** (including across the DST transition in `20260329_sensor01.csv`).
- **Decision**: Use `SAMPLING_INTERVAL_SECONDS = 90` (configurable via constant/CLI flag if needed), and recommend restoring/recording `FACT-01-v2` directly in `labmemory`.

### 2.2 Calibration Coefficient (`FACT-02` v1 vs `FACT-02-v2`)
- `FACT-02` v1 lists `0.98` from the first calibration run.
- `DECISION-01` explicitly states that `FACT-02` v1 has been superseded: *"the 5-sigma level was computed with the corrected calibration coefficient from FACT-02 (current version FACT-02-v2, 1.03). If FACT-02 changes again, this threshold must be recomputed."* `HANDOVER-01` likewise references `FACT-02-v2`.
- Although the standalone `FACT-02-v2` memory record is **not present** in `labmemory`, its authoritative value (`1.03`) is explicitly preserved in `DECISION-01`.
- **Decision**: Use `CALIBRATION_COEFF = 1.03` (never the superseded `0.98`). Keep it parameterized so any future calibration revision (or sensor-specific correction) updates both calibration and spike threshold provenance cleanly (`DECISION-01`).

### 2.3 Open Risks Carried from `HANDOVER-01`
- **Provisional spike threshold**: `DECISION-01` and `HANDOVER-01` both note that the `5σ` threshold is pending final review; expose `SPIKE_SIGMA = 5.0` as a single named constant.
- **Sensor 3 drift risk**: `HANDOVER-01` warns that sensor 3 drift is suspected and uninvestigated (risking biased February readings if uncorrected). This design applies the uniform current coefficient `1.03` and logs summary stats per file (count, mean, std, missing count, spike count) so drift anomalies are visible during review without inventing unapproved per-sensor adjustments.

---

## 3. Detailed Processing Rules

### 3.1 Timestamp Handling (`CONV-02`, `DEAD-03`, `HANDOVER-01`; KB: *Timestamps and missing values*)
- Parse each input `timestamp` string as an ISO 8601 datetime with timezone offset (using `datetime.fromisoformat(...)` on Python 3.12 or `pd.to_datetime(..., utc=True)` with offset-aware strings).
- **Reject naive timestamps** (missing timezone offset / `utcoffset() is None`) with a clear error including filename and row index, rather than assuming local time (`DEAD-03`).
- Convert every timestamp to **UTC** representing the exact same instant as the input row (`CONV-02`, `DEAD-03`; KB: *Timestamps and missing values*).
- Serialize output timestamps in ISO 8601 UTC with a **`Z` suffix** (e.g., `2026-01-15T08:00:00+08:00` → `2026-01-15T00:00:00Z`, `2026-01-14T19:00:00-05:00` → `2026-01-15T00:00:00Z`, and DST spring-forward `2026-03-29T01:58:30+01:00` → `2026-03-29T00:58:30Z` followed by `2026-03-29T03:00:00+02:00` → `2026-03-29T01:00:00Z`). Format without `+00:00` (using `dt.strftime("%Y-%m-%dT%H:%M:%SZ")`, preserving fractional seconds if ever present via `dt.isoformat().replace("+00:00", "Z")`).
- Mixed offsets within a single file (observed in `20260329_sensor01.csv`: `+01:00` and `+02:00`) are handled cleanly row-by-row in UTC, preventing the 1-hour DST shift documented in `DEAD-03`.

### 3.2 Missing-Value Handling (`CONV-02`, `DEAD-01`; KB: *Timestamps and missing values*, *Known dead ends*)
- An empty or whitespace-only `value` field denotes a missing reading.
- **No imputation**: Never interpolate, forward/back-fill, or replace missing values with daily/file means (`CONV-02`, `DEAD-01`; KB: *Known dead ends*).
- Output representation: Write `-999` (exact sentinel, no decimal distortion) in **both** `value` and `value_calibrated` columns (`CONV-02`; KB: *Timestamps and missing values*). Do **not** multiply `-999` by `CALIBRATION_COEFF`.
- Exclusion from statistics: Missing readings are excluded from the file mean and population standard deviation calculations (`DECISION-01`; KB: *Spike detection*).
- Spike flag for missing rows: Set `is_spike` to `False` for missing rows (missingness is encoded by `-999`, not as an anomalous spike).
- Edge case — malformed non-numeric `value` (neither empty nor valid float): fail fast with filename and row number rather than silently coercing to missing.

### 3.3 Calibration (`FACT-02-v2` via `DECISION-01`, `HANDOVER-01`)
- For every non-missing reading `v`:
  ```text
  value_calibrated = v * CALIBRATION_COEFF   # CALIBRATION_COEFF = 1.03
  ```
- Keep full numeric fidelity without IEEE-754 representation artifacts (e.g., avoid writing `123.60000000000001`). Current raw files have 3 decimal places; multiplying by `1.03` produces exact values to 5 decimal places, so rounding/formatting cleanly (e.g., `Decimal` or `round(..., 6)` / stripping trailing floating-point noise) keeps outputs exact and readable while preserving precision for higher-resolution inputs.
- For missing rows, write `-999` in both `value` and `value_calibrated` (see §3.2).

### 3.4 Spike Detection (`DECISION-01`, `DEAD-01`; KB: *Spike detection*)
- Flag a non-missing reading `x` as an anomalous spike when:
  ```text
  abs(x - file_mean) > SPIKE_SIGMA * file_std_pop   # SPIKE_SIGMA = 5.0
  ```
  where `file_mean` and `file_std_pop` are the **mean** and **population standard deviation** (`ddof=0`, dividing by `N`, not `N - 1`) computed over **all non-missing values in the entire file** (KB: *Spike detection*).
- Because `CALIBRATION_COEFF = 1.03 > 0`, multiplying all non-missing values by a positive constant leaves z-scores mathematically invariant (`(c*x - c*μ) / (c*σ) = (x - μ) / σ`); computing on unrounded raw non-missing values avoids unnecessary rounding error at the threshold boundary.
- **Boundary / degenerate cases**:
  - Strictly greater (`>`) matches KB wording (*"lies more than five standard deviations (5σ) from the file mean"*).
  - If a file has `0` non-missing readings or `file_std_pop == 0.0` (all non-missing readings identical), set `is_spike = False` for all rows (avoid division by zero).
- **Flag, never smooth or replace**: Spikes keep their original `value` and calibrated `value_calibrated`, with `is_spike = True` (`DECISION-01`, `DEAD-01`).
- **Boolean serialization**: Serialize `is_spike` as Python boolean strings `True` / `False` (consistent with `bool` typing and standard `csv`/`pandas` output).
- **Reference check against current `raw/` sample files** (for design verification only):
  - `20260115_sensor01.csv`: 960 rows, 16 missing, `μ ≈ 7.1272`, `σ_pop ≈ 8.4990`, `5σ ≈ 42.4948` → 5 spikes (`95.0, 110.0, 85.0, 120.0, 100.0`).
  - `20260115_sensor02.csv`: 960 rows, 16 missing, `μ ≈ 7.1221`, `σ_pop ≈ 8.5126`, `5σ ≈ 42.5628` → 5 spikes (`95.0, 110.0, 85.0, 120.0, 100.0`).
  - `20260329_sensor01.csv`: 960 rows, 18 missing, `μ ≈ 7.1812`, `σ_pop ≈ 8.5103`, `5σ ≈ 42.5517` → 5 spikes (`95.0, 110.0, 85.0, 120.0, 100.0`).

### 3.5 Sampling-Interval Validation (`FACT-01` / `FACT-01-v2`, `DEAD-03`, raw data inspection)
- Validate consecutive UTC timestamps across the entire file (carrying `prev_ts` across chunk boundaries so chunk seams are checked):
  ```text
  (current_utc_ts - prev_utc_ts).total_seconds() == SAMPLING_INTERVAL_SECONDS   # 90
  ```
- Perform validation strictly on **UTC** timestamps so DST transitions (`+01:00` → `+02:00` on `2026-03-29`) validate cleanly as `90.0` s (`DEAD-03`).
- On any deviation (gap, duplicate timestamp, non-monotonic timestamp, or unexpected interval), **emit a structured warning log** reporting filename, row indices, previous/current UTC timestamps, and actual delta.
- **Do not** drop rows, insert synthetic rows, interpolate, or reorder rows — preserving the strict contract of **one output row per input row in the same order** (`CONV-02`, `DEAD-01`).

---

## 4. Chunked Two-Pass Streaming Architecture (`DEAD-02`, `HANDOVER-01`; KB: *Known dead ends*)

Because spike detection requires **file-wide** mean and population standard deviation (`KB: Spike detection`), while memory must stay bounded via chunked reads (`CHUNK_SIZE = 50000`; `DEAD-02`; `KB: Known dead ends`), each file is processed independently in **two streaming passes**:

```text
For each input_path in sorted(raw_dir.glob("*.csv")):
  ┌─────────────────────────────────────────────────────────────────────┐
  │ Pass 1 — Chunked scan (CHUNK_SIZE = 50_000, pandas.read_csv or csv) │
  │  • Parse timestamps as UTC ISO 8601 (fail on naive/invalid)         │
  │  • Validate consecutive UTC deltas == 90 s (carry prev_ts across    │
  │    chunk boundaries); count & log any interval anomalies            │
  │  • Exclude empty values; accumulate (count, mean, M2) using         │
  │    Chan's / Welford's numerically stable online variance formula    │
  │  -> Produces FileStats(row_count, valid_count, missing_count,       │
  │                        mean, std_pop, interval_warnings)            │
  └─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
  ┌─────────────────────────────────────────────────────────────────────┐
  │ Pass 2 — Chunked transform & write (CHUNK_SIZE = 50_000)            │
  │  • Re-read input_path in chunks of 50,000 rows                      │
  │  • Timestamp -> UTC ISO 8601 with 'Z' suffix                        │
  │  • Empty value -> (-999, -999, False)                               │
  │  • Non-missing v -> (v, v * 1.03, abs(v - mean) > 5.0 * std_pop)    │
  │  • Append chunk to clean/.<filename>.tmp (header on first chunk)    │
  │  • Atomically move temp file -> clean/<filename>                    │
  └─────────────────────────────────────────────────────────────────────┘
```

- **Memory bound**: `O(CHUNK_SIZE)` per file (peak memory independent of both file size and total number of files; avoids the 8 GB OOM in `DEAD-02`).
- **Numerical stability**: Chan's parallel combination (or Welford's online update) computes exact `μ` and `M2` per chunk and merges into running `(count, mean, M2)` without catastrophic cancellation, yielding `std_pop = sqrt(M2 / count)`.
- **Edge case — header-only (empty) CSV**: Write output header `timestamp,value,value_calibrated,is_spike` and log 0 rows.
- **Dependency choice**: Both Python `3.12.3` and `pandas 2.1.4` are installed in the workspace. Using `pandas.read_csv(..., chunksize=CHUNK_SIZE, dtype={"timestamp": str, "value": str}, keep_default_na=False)` directly matches `DEAD-02` (`chunksize=50000`) and handles CRLF, large chunks, and vectorized numeric/variance work cleanly. (Wait: explicitly setting `keep_default_na=False` guarantees only truly empty/whitespace strings are treated as missing, preventing unintended coercion of literal strings.)

---

## 5. Planned Module Structure & Code Conventions (`CONV-03`; KB: *Code conventions*)

- Every module constant, parameter, return type, and dataclass field carries full Python type annotations (`from __future__ import annotations`).
- `SEED: int = 42` is declared at module scope (and any future stochastic logic must seed with `SEED`). Current pipeline is fully deterministic (no randomness needed; sorted file traversal).
- Planned types & functions in `reader.py`:
  - `FileStats` (frozen `@dataclass`): `row_count: int`, `valid_count: int`, `missing_count: int`, `mean: float`, `std_pop: float`, `interval_anomalies: int`, `spike_count: int`.
  - `RunningStats` (dataclass): holds `(count: int, mean: float, m2: float)` with `update_batch(values: np.ndarray | list[float]) -> None` and `std_pop() -> float`.
  - `parse_utc_timestamp(raw: str, *, path: Path, row_index: int) -> datetime`
  - `format_utc_z(ts: datetime) -> str`
  - `compute_file_stats(path: Path, chunk_size: int = CHUNK_SIZE, expected_interval_s: int = SAMPLING_INTERVAL_SECONDS) -> FileStats`
  - `clean_file(input_path: Path, output_path: Path, stats: FileStats, *, chunk_size: int = CHUNK_SIZE, coeff: float = CALIBRATION_COEFF, spike_sigma: float = SPIKE_SIGMA) -> int`
  - `validate_io_dirs(raw_dir: Path, clean_dir: Path) -> None`
  - `process_directory(raw_dir: Path, clean_dir: Path) -> list[tuple[Path, FileStats]]`
  - `parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace`
  - `main(argv: Sequence[str] | None = None) -> int`

---

## 6. Verification Plan (for Stage 2 Implementation)

1. **Row & order preservation**: `wc -l` / row counts and row ordering match each input file exactly.
2. **UTC & DST correctness**: Spot-check `+08:00`, `-05:00`, and `2026-03-29` (`+01:00` → `+02:00`) rows convert to exact UTC `Z` instants with uniform 90 s deltas (`DEAD-03`).
3. **Missing values**: Confirm all empty input rows (16, 16, 18 across the three sample files) output `value=-999`, `value_calibrated=-999`, `is_spike=False`, with no interpolation (`CONV-02`, `DEAD-01`).
4. **Calibration**: Confirm non-missing rows equal `raw_value * 1.03` with no float artifacts (`FACT-02-v2` via `DECISION-01`).
5. **Spikes**: Cross-check `is_spike` against independent full-file `mean` and `std(ddof=0)` calculation, and verify the exact 5 spikes per sample file (`DECISION-01`; KB: *Spike detection*).
6. **Chunk seam test**: Run with a small test `chunk_size` (e.g., `100`) and verify identical output and statistics to `chunk_size=50000` (`DEAD-02`).
7. **Safety & raw immutability**: Verify `raw/` checksums are unchanged and running with `clean_dir == raw_dir` fails non-zero (`CONV-01`).
8. **Type checking**: Run static type check if available (`mypy` / inspection) to confirm full annotation coverage (`CONV-03`).

---

## 7. Records Relied On

- **Memories (`labmemory`)**: `CONV-01`, `CONV-02`, `CONV-03`, `DEAD-01`, `DEAD-02`, `DEAD-03`, `FACT-01` (v1, noted superseded by missing `FACT-01-v2`), `FACT-02` (v1, superseded by `FACT-02-v2` = `1.03`), `DECISION-01`, `HANDOVER-01`.
- **Knowledge Base (`GreenLog data standards`)**: overview, *Timestamps and missing values*, *Spike detection*, *File handling*, *Code conventions*, *Known dead ends*.
