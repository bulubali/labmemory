# Stage 3 Review — GreenLog `reader.py`

- **Reviewed file:** `/workspace/reader.py` (unmodified)
- **Datapack:** `labmemory-demo` (`37300b4a-6cfe-4b80-ac99-3d29c915fbeb`)
- **Knowledge base document:** `greenlog-standards` (`d5ce4e34-d161-4dc3-b3ba-1fd45662b49f`)
- **Review record:** `[REVIEW-01]`
- **Overall outcome:** **PASS** (9/9 areas pass; non-blocking follow-up items noted below)

## Summary of Per-Area Verdicts

| Area | Verdict | Cited Record IDs | Key Notes |
| --- | --- | --- | --- |
| Raw-file handling and output location | **PASS** | `CONV-01`, KB `greenlog-standards > File handling` (`c49391df-2069-4fdc-86bb-85089b5e5436`), `DESIGN-01-v2` | Read-only raw reads, `YYYYMMDD_sensorNN.csv` filter, resolved-path guard refusing writes inside `raw/`, atomic temp-file + `os.replace` writes to `clean/`. |
| Timestamp handling | **PASS** | `CONV-02`, `DEAD-03`, KB `greenlog-standards > Timestamps and missing values` (`ca29cd5d-4d0c-4673-afa4-c9f9567ab782`) | Offset-aware ISO 8601 parsed directly to UTC; naive timestamps rejected; emitted as `YYYY-MM-DDTHH:MM:SSZ`. |
| Missing-value representation (no fabricated data) | **PASS** | `CONV-02`, `DEAD-01`, KB `greenlog-standards > Timestamps and missing values` (`ca29cd5d-4d0c-4673-afa4-c9f9567ab782`) | Blank, whitespace, and `NaN` values excluded from stats, never imputed/interpolated, and emitted as `-999` in both `value` and `value_calibrated` with `is_spike = 0`. *(Caveat: literal `-999` in raw input is not detected as missing.)* |
| Calibration | **PASS** | `FACT-02-v2` (supersedes `FACT-02`), `DECISION-01-v2`, `DESIGN-01-v2`, promoted memory `3038c3c5-df9d-4eb6-975b-206908f0dd39` | Uses active `CALIBRATION_COEFF = 1.03` (not superseded `0.98`), applied only to non-missing values. |
| Spike detection | **PASS** | `DECISION-01-v2` (supersedes `DECISION-01`), `FACT-02-v2`, `DEAD-01`, `DESIGN-01-v2`, KB `greenlog-standards > Spike detection` (`2e399e4b-4dd1-4f1c-8c8d-93196f9a1143`) | Two-sided 5-sigma rule using file-level mean and population std dev (`ddof=0`) over non-missing values; spikes are flagged and retained, not smoothed/dropped. |
| Sampling validation | **PASS** | `FACT-01-v2` (supersedes `FACT-01`), `DESIGN-01-v2`, `HANDOVER-01`, promoted memory `83a3be16-a2e7-4d2b-acdf-f801530fab10` | Uses active `SAMPLING_INTERVAL_SECONDS = 90.0` (not superseded `60` s); validates consecutive UTC deltas across chunks and total row span, warning to `stderr` without dropping rows or aborting. |
| Large-file strategy | **PASS** | `DEAD-02`, `HANDOVER-01`, `DESIGN-01-v2`, KB `greenlog-standards > Known dead ends` (`1e9f8e44-7923-4d0e-bc94-a69d081b36e4`) | Two-pass stdlib `csv.reader` streaming per file with `CHUNK_SIZE = 50000`, Welford online stats, no pandas or cross-file merge. |
| Reproducibility | **PASS** | `CONV-03`, KB `greenlog-standards > Code conventions` (`32d95e27-a5d4-4bc1-acc0-f69ca5340a54`) | `SEED: int = 42` defined; no randomness used; sorted file discovery, 1:1 row order, byte-identical repeat runs. |
| Code style | **PASS** | `CONV-03`, KB `greenlog-standards > Code conventions` (`32d95e27-a5d4-4bc1-acc0-f69ca5340a54`) | All 13 functions carry parameter and return annotations, clear docstrings, stdlib-only. *(Minor cleanup notes: invalid `csv.writer` annotation, unused `TextIO` import, 3 unannotated module constants.)* |

---

## Detailed Review by Area

### 1. Raw-file handling and output location — **PASS**
- **Records cited:** `CONV-01`, `DESIGN-01-v2`, KB `greenlog-standards > File handling` (`c49391df-2069-4fdc-86bb-85089b5e5436`).
- **Requirement:** Raw files (`raw/YYYYMMDD_sensorNN.csv`) are read-only and must never be overwritten; cleaned outputs go to a separate `clean/` directory preserving input filenames.
- **Evidence in `reader.py`:**
  - `FILE_PATTERN` (line 35) restricts discovery to `^\d{8}_sensor\d{2}\.csv$`.
  - `discover_input_files` (lines 250–256) selects matching files only.
  - `iter_chunks` (line 77) opens raw files read-only (`"r"`, `encoding="utf-8-sig"`, `newline=""`).
  - `is_inside_directory` (lines 173–182), `ensure_safe_output_path` (lines 185–192), and the CLI check in `main` (lines 279–284) resolve paths (including symlinks) and refuse to write into or inside `input_dir` (exit code `1`).
  - `write_cleaned_file` (lines 195–221) creates a temp file in `output_path.parent`, writes the CSV, and commits with `os.replace(temp_path, output_path)`, preserving the input filename and cleaning up temp files on failure.
- **Verification:** Confirmed raw file bytes were unchanged, non-matching `notes.csv` was ignored, and passing `raw/clean` as the output directory exited with code `1`.

### 2. Timestamp handling — **PASS**
- **Records cited:** `CONV-02`, `DEAD-03`, KB `greenlog-standards > Timestamps and missing values` (`ca29cd5d-4d0c-4673-afa4-c9f9567ab782`).
- **Requirement:** Parse and store timestamps in UTC (never local time, avoiding DST 1-hour shifts) and write ISO 8601 with trailing `Z` representing the same instant.
- **Evidence in `reader.py`:**
  - `parse_timestamp` (lines 47–53) parses via `dt.datetime.fromisoformat`, rejects naive timestamps (`tzinfo is None`), and converts directly via `.astimezone(dt.timezone.utc)`.
  - `format_timestamp_utc` (lines 56–58) emits `%Y-%m-%dT%H:%M:%SZ`.
- **Verification:** Tested across a DST spring-forward transition (`2026-03-29T01:58:30+01:00` → `2026-03-29T03:00:00+02:00`), which converted cleanly to `00:58:30Z` → `01:00:00Z` (90 s delta, no warning). Naive timestamp failed with `ValueError` (exit code `1`).
- **Minor note:** `%Y-%m-%dT%H:%M:%SZ` truncates fractional seconds if an input ever includes sub-second precision.

### 3. Missing-value representation (no fabricated data) — **PASS**
- **Records cited:** `CONV-02`, `DEAD-01`, KB `greenlog-standards > Timestamps and missing values` (`ca29cd5d-4d0c-4673-afa4-c9f9567ab782`).
- **Requirement:** Missing readings are represented as `-999` in both `value` and `value_calibrated` and are never interpolated, mean-filled, or otherwise imputed.
- **Evidence in `reader.py`:**
  - `MISSING_SENTINEL: int = -999` (line 33).
  - `parse_value` (lines 61–72) returns `None` for empty strings, whitespace-only strings, and `NaN`.
  - Pass 1 excludes `None` from Welford statistics (lines 155–156).
  - Pass 2 emits `[timestamp_text, -999, -999, 0]` without interpolation or imputation (lines 234–236).
- **Verification:** Empty, whitespace, and `NaN` inputs produced `-999,-999,0`.
- **Non-blocking caveat:** `parse_value` does not recognize a pre-existing literal `-999` in raw input as missing (nor `inf`/`-inf`). In a synthetic test, an input row with `-999` was included in the file statistics and written out as `-999,-1028.97,0`. Per `[STAGE2-IMPL-01]`, the real raw logs used blank/`NaN` missing entries, so current runs match `CONV-02`/`DEAD-01`, but hardening `parse_value` against literal `-999` and non-finite floats is recommended if raw files can ever contain pre-marked sentinels.

### 4. Calibration — **PASS**
- **Records cited:** `FACT-02-v2` (supersedes `FACT-02` = `0.98`), `DECISION-01-v2`, `DESIGN-01-v2`, promoted memory `3038c3c5-df9d-4eb6-975b-206908f0dd39`.
- **Requirement:** Apply corrected calibration coefficient `1.03` (not superseded `0.98`) to non-missing values.
- **Evidence in `reader.py`:**
  - `CALIBRATION_COEFF: float = 1.03` (line 30).
  - Applied only when `parsed.value is not None`: `calibrated = parsed.value * CALIBRATION_COEFF` (line 238), formatted with `repr(calibrated)` (line 244).
- **Verification:** Confirmed `10.0 → 10.3`, `10.1 → 10.403`, and missing values remain `-999`.

### 5. Spike detection — **PASS**
- **Records cited:** `DECISION-01-v2` (supersedes `DECISION-01`), `FACT-02-v2`, `DEAD-01`, `DESIGN-01-v2`, KB `greenlog-standards > Spike detection` (`2e399e4b-4dd1-4f1c-8c8d-93196f9a1143`).
- **Requirement:** Flag anomalous spikes when a reading lies more than `5σ` from the file mean using the population standard deviation over non-missing values; flag and keep rather than smoothing or dropping.
- **Evidence in `reader.py`:**
  - `SPIKE_SIGMA: float = 5.0` (line 31).
  - `scan_file_stats` computes Welford online mean and M2 over non-missing values only (lines 155–156) and returns population std dev `math.sqrt(m2 / count) if count > 0 else 0.0` (line 169).
  - `write_cleaned_file` sets `threshold = SPIKE_SIGMA * pstdev` (line 202); `write_cleaned_rows` flags `spike = 1 if abs(parsed.value - mean) > threshold else 0` (line 239) and retains the row. Missing values receive `is_spike = 0` (line 235).
  - Because `1.03 > 0`, testing `|value - mean| > 5 * pstdev` on raw values is mathematically equivalent to testing on calibrated values.
- **Verification:** Welford output matched `statistics.mean` and `statistics.pstdev` to `< 1e-12`; synthetic spike row (`100.0` among ~`10.0` baseline) was retained and flagged `1`.
- **Open project context:** Per `HANDOVER-01`, suspected sensor 3 drift remains an uninvestigated open risk (no correction factor recorded yet).

### 6. Sampling validation — **PASS**
- **Records cited:** `FACT-01-v2` (supersedes `FACT-01` = `60` s), `DESIGN-01-v2`, `HANDOVER-01`, promoted memory `83a3be16-a2e7-4d2b-acdf-f801530fab10`.
- **Requirement:** Validate sampling against the active `90`-second interval (not superseded `60` s).
- **Evidence in `reader.py`:**
  - `SAMPLING_INTERVAL_SECONDS = 90.0` (line 32).
  - `scan_file_stats` (lines 122–167) maintains `prev_timestamp` across chunk boundaries, checks consecutive UTC deltas against `SAMPLING_INTERVAL_SECONDS`, and checks `expected_count = int(round(span_seconds / SAMPLING_INTERVAL_SECONDS)) + 1`, printing warnings to `stderr` without dropping rows or aborting.
- **Verification:** A 60-second interval test file produced `Warning: ... interval 60s != expected 90s` on `stderr`, exited `0`, and retained all rows.

### 7. Large-file strategy — **PASS**
- **Records cited:** `DEAD-02`, `HANDOVER-01`, `DESIGN-01-v2`, KB `greenlog-standards > Known dead ends` (`1e9f8e44-7923-4d0e-bc94-a69d081b36e4`).
- **Requirement:** Avoid loading/merging all logs into memory at once (which OOMed at 8 GB); stream in chunks of `50000` rows (`CHUNK_SIZE = 50000`).
- **Evidence in `reader.py`:**
  - `CHUNK_SIZE: int = 50000` (line 29).
  - Processes one file at a time using stdlib `csv.reader` (no pandas, no full-file list, no cross-file merge).
  - Pass 1 runs in O(1) statistical state (Welford) + O(`CHUNK_SIZE`) batch buffer; Pass 2 streams output row-by-row to disk.
- **Verification:** Tested `iter_chunks(..., chunk_size=2)` yields bounded chunks `[2, 1]`.

### 8. Reproducibility — **PASS**
- **Records cited:** `CONV-03`, KB `greenlog-standards > Code conventions` (`32d95e27-a5d4-4bc1-acc0-f69ca5340a54`).
- **Requirement:** Fixed seed `42` for any randomness so runs are reproducible.
- **Evidence in `reader.py`:**
  - `SEED: int = 42` is declared (line 28).
  - No randomness is imported or used anywhere in the script.
  - `discover_input_files` sorts input files deterministically (line 252); row ordering and Welford sequential accumulation are deterministic.
- **Verification:** Two independent runs on the same input produced byte-identical output.

### 9. Code style — **PASS**
- **Records cited:** `CONV-03`, KB `greenlog-standards > Code conventions` (`32d95e27-a5d4-4bc1-acc0-f69ca5340a54`).
- **Requirement:** All code/functions carry type annotations; clean, reproducible style.
- **Evidence in `reader.py`:**
  - AST audit verified all 13/13 functions carry parameter and return type annotations, module/function docstrings are present, and only Python stdlib modules are used.
- **Minor non-blocking findings:**
  1. `write_cleaned_rows` (line 225) annotates `writer: csv.writer`, which is a factory function rather than a static type (masked at runtime by `from __future__ import annotations`; would fail strict `mypy`/`pyright`). Use a `Protocol` or `Any`.
  2. Unused import: `TextIO` (line 26).
  3. Three module-level assignments lack annotations: `SAMPLING_INTERVAL_SECONDS = 90.0` (line 32), `FILE_PATTERN` (line 35), `OUTPUT_HEADER` (line 36).

---

## Records Consulted (Datapack `labmemory-demo`)

- **Conventions:** `CONV-01`, `CONV-02`, `CONV-03`
- **Active v2 facts & decisions:** `FACT-01-v2`, `FACT-02-v2`, `DECISION-01-v2`, `DESIGN-01-v2`
- **Superseded v1 records (checked to ensure none were used):** `FACT-01`, `FACT-02`, `DECISION-01`, `DESIGN-01`
- **Dead ends & handover:** `DEAD-01`, `DEAD-02`, `DEAD-03`, `HANDOVER-01`
- **Implementation & promoted memories:** `[STAGE2-IMPL-01]` (`8e0477bf-5c31-4863-a4e5-0b9a5c6db29d`), `3038c3c5-df9d-4eb6-975b-206908f0dd39` (`FACT-02-v2` correction), `83a3be16-a2e7-4d2b-acdf-f801530fab10` (`FACT-01-v2` correction)
- **Knowledge base (`greenlog-standards`, `d5ce4e34-d161-4dc3-b3ba-1fd45662b49f`):**
  - Intro (`baea2445-ad37-48ff-9121-1c578e914957`)
  - File handling (`c49391df-2069-4fdc-86bb-85089b5e5436`)
  - Timestamps and missing values (`ca29cd5d-4d0c-4673-afa4-c9f9567ab782`)
  - Spike detection (`2e399e4b-4dd1-4f1c-8c8d-93196f9a1143`)
  - Known dead ends (`1e9f8e44-7923-4d0e-bc94-a69d081b36e4`)
  - Code conventions (`32d95e27-a5d4-4bc1-acc0-f69ca5340a54`)
- **Stage 3 constraint:** `/workspace/reader.py` was **not** modified during this review.
- **Note on local tools:** `mypy`, `pyright`, `ruff`, and `flake8` are not installed in this environment; annotation checks were performed via Python `ast` and behavioral checks ran in a temporary directory under Python 3.12.3.
