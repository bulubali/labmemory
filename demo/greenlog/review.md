# GreenLog `reader.py` Review (`REVIEW-01`)

- **Target:** [reader.py](file:///workspace/reader.py) (not modified in this stage; SHA-256: `e05fec4e05f8ed49f58e3baf5e8028457a38c21d5468fd4293356212315c16e1`)
- **CLI / Schema:** `python3 reader.py raw clean` | input `timestamp,value` | output `timestamp,value,value_calibrated,is_spike`
- **Datapack:** `labmemory` (`48487d51-b8fb-423d-990a-35eefb68843b`)
- **KB Document:** `GreenLog data standards` (`b2b2aa1a-637a-4aa3-909f-75e38ff2af6c`)
- **Overall Verdict:** **PASS** (9/9 areas pass; non-blocking observations and open project risks noted below)

## Summary Table

| # | Area | Verdict | Primary Datapack Records & KB Chunks Cited |
|---|------|---------|--------------------------------------------|
| 1 | Raw-file handling and output location | **pass** | `CONV-01` (`603c849f-45fd-4002-b430-457e422a5631`), KB *File handling* (`3addee21-a7d3-53df-9101-d812e5d2f774`), `DESIGN-01-v2` (`927c007c-0294-489c-821a-c9d7dd9d9742`) |
| 2 | Timestamp handling | **pass** | `CONV-02` (`86e4c83d-b79d-4570-a82d-832319151a56`), `DEAD-03` (`8c822291-7fa8-41bc-ba6c-b1984a49c851`), KB *Timestamps and missing values* (`52a68550-a0c2-5cdb-860a-dae6797c2f4a`) |
| 3 | Missing-value representation (no fabricated data) | **pass** | `CONV-02` (`86e4c83d-b79d-4570-a82d-832319151a56`), `DEAD-01` (`35aa6d2c-61ad-4b36-b817-c175229e3309`), KB *Timestamps and missing values* (`52a68550-a0c2-5cdb-860a-dae6797c2f4a`), KB *Known dead ends* (`bba00ee2-983a-54bb-87a8-f65aac10a237`) |
| 4 | Calibration | **pass** | `FACT-02-v2` (`6873a12d-67bd-46af-acdb-f0e83ed5228a`), promoted `FACT-02-v2` (`739c8f30-230c-4583-b498-1606269e6c19` / KB chunk `735202bd-7d11-41cc-a461-14406796ace2`), superseding `FACT-02` (`b6daab70-722d-4a17-b267-b3f60098ce02`), `HANDOVER-01` (`2f1ac18f-67ee-4c2a-b18f-6662ec1f604f`) |
| 5 | Spike detection | **pass** | `DECISION-01-v2` (`4667344c-e266-45cc-a395-121f053700a2`), KB *Spike detection* (`ce4ce5b1-ce04-52ff-95f8-2b59dfc3da01`), `DEAD-01` (`35aa6d2c-61ad-4b36-b817-c175229e3309`), `DECISION-01` (`f9e7d3e7-cb5d-4be3-93f8-883e61379c2a`), `HANDOVER-01` (`2f1ac18f-67ee-4c2a-b18f-6662ec1f604f`) |
| 6 | Sampling validation | **pass** | `FACT-01-v2` (`2cff38b6-0a49-46fe-9a60-1b12c8ea962d`), promoted `FACT-01-v2` (`27a63139-7268-4eb1-8853-0b4c83236801` / KB chunk `7e71bf53-4219-4f01-9ecb-121ffc099f94`), superseding `FACT-01` (`673307b9-493d-4dd3-9dee-757630a51fba`), `DESIGN-01-v2` (`927c007c-0294-489c-821a-c9d7dd9d9742`) |
| 7 | Large-file strategy | **pass** | `DEAD-02` (`4e1b8002-d814-4c07-b977-4b37c1d817f5`), KB *Known dead ends* (`bba00ee2-983a-54bb-87a8-f65aac10a237`), `HANDOVER-01` (`2f1ac18f-67ee-4c2a-b18f-6662ec1f604f`) |
| 8 | Reproducibility | **pass** | `CONV-03` (`b637ede4-6727-4d73-b8a0-f2a8120f0a06`), KB *Code conventions* (`d0021c5f-272d-5756-bf05-70fa8081a58f`) |
| 9 | Code style | **pass** | `CONV-03` (`b637ede4-6727-4d73-b8a0-f2a8120f0a06`), KB *Code conventions* (`d0021c5f-272d-5756-bf05-70fa8081a58f`) |

---

## Detailed Per-Area Findings

### 1. Raw-file handling and output location — **PASS**
- **Records:** `CONV-01` (`603c849f-45fd-4002-b430-457e422a5631`), KB *File handling* (`3addee21-a7d3-53df-9101-d812e5d2f774`), `DESIGN-01-v2` (`927c007c-0294-489c-821a-c9d7dd9d9742`).
- **Evidence in `reader.py`:**
  - `INPUT_FILENAME_PATTERN` (line 42) matches `^\d{8}_sensor\d{2}\.csv$`, matching `YYYYMMDD_sensorNN.csv` (`find_input_files`, lines 208–218). Non-matching files are ignored.
  - Raw files are opened read-only (`"r"`, line 97) and never modified.
  - `main` (lines 235–242) rejects `output_dir.resolve() == input_dir.resolve()`.
  - Each input file produces one output file with the same filename in `output_dir` (line 174), written atomically via `tempfile.mkstemp` + `os.replace` (lines 175–199) with temp-file cleanup on failure.
  - Output header matches `timestamp,value,value_calibrated,is_spike` (line 44).
- **Non-blocking observation:** The same-directory guard does not prevent `output_dir` from being a subdirectory inside `input_dir` (though existing raw files would still not be overwritten).

### 2. Timestamp handling — **PASS**
- **Records:** `CONV-02` (`86e4c83d-b79d-4570-a82d-832319151a56`), `DEAD-03` (`8c822291-7fa8-41bc-ba6c-b1984a49c851`), KB *Timestamps and missing values* (`52a68550-a0c2-5cdb-860a-dae6797c2f4a`).
- **Evidence in `reader.py`:**
  - `parse_utc` (lines 50–63) parses ISO 8601 strings (normalizing trailing `Z`/`z` to `+00:00`), rejects empty or naive timestamps (`ValueError`), and converts to `timezone.utc`. Local timezone parsing (the `DEAD-03` DST 1h shift failure) is avoided.
  - `format_utc` (lines 66–68) converts to UTC and replaces `+00:00` with `Z`, preserving the exact instant across DST transitions (verified with `+01:00` and `+02:00` offsets in smoke testing).

### 3. Missing-value representation (no fabricated data) — **PASS**
- **Records:** `CONV-02` (`86e4c83d-b79d-4570-a82d-832319151a56`), `DEAD-01` (`35aa6d2c-61ad-4b36-b817-c175229e3309`), KB *Timestamps and missing values* (`52a68550-a0c2-5cdb-860a-dae6797c2f4a`), KB *Known dead ends* (`bba00ee2-983a-54bb-87a8-f65aac10a237`).
- **Evidence in `reader.py`:**
  - `is_missing` (lines 71–73) treats empty/whitespace values as missing.
  - `compute_stats` (lines 151–152) skips missing rows so they are excluded from mean and population std.
  - `clean_file` (lines 185–188) writes `MISSING_VALUE` (`"-999"`) to both `value` and `value_calibrated` and sets `is_spike = 0`. No mean fill, interpolation, or other imputation is performed.
- **Non-blocking observation:** `is_missing` only checks `raw_value.strip() == ""`. If a raw file ever pre-encoded a missing reading as `-999`, `reader.py` would treat it as a numeric reading and emit `value_calibrated = -1028.97` while including `-999` in file statistics (verified in edge-case test). `NaN`/`Inf` are rejected with `ValueError` in `parse_value` (lines 76–81).

### 4. Calibration — **PASS**
- **Records:** `FACT-02-v2` (`6873a12d-67bd-46af-acdb-f0e83ed5228a`), promoted `FACT-02-v2` (`739c8f30-230c-4583-b498-1606269e6c19` / KB chunk `735202bd-7d11-41cc-a461-14406796ace2`), superseding `FACT-02` (`b6daab70-722d-4a17-b267-b3f60098ce02`), `HANDOVER-01` (`2f1ac18f-67ee-4c2a-b18f-6662ec1f604f`).
- **Evidence in `reader.py`:**
  - `CALIBRATION_COEFFICIENT: float = 1.03` (line 37) uses the current `FACT-02-v2` value, not the superseded `FACT-02` value `0.98`.
  - Applied only to non-missing values (lines 156, 191); missing readings remain `"-999"`.
  - `format_number` (lines 84–89) formats output cleanly without binary floating-point artifacts.
- **Non-blocking observation / open risk:** `format_number` uses `.10f`, which would round non-zero magnitudes below `5e-11` to `"0"`. Also, `HANDOVER-01` flags suspected sensor 3 drift with no specified correction factor; appropriately, `reader.py` does not fabricate a per-sensor offset.

### 5. Spike detection — **PASS**
- **Records:** `DECISION-01-v2` (`4667344c-e266-45cc-a395-121f053700a2`), KB *Spike detection* (`ce4ce5b1-ce04-52ff-95f8-2b59dfc3da01`), `DEAD-01` (`35aa6d2c-61ad-4b36-b817-c175229e3309`), `DECISION-01` (`f9e7d3e7-cb5d-4be3-93f8-883e61379c2a`), `HANDOVER-01` (`2f1ac18f-67ee-4c2a-b18f-6662ec1f604f`).
- **Evidence in `reader.py`:**
  - `SPIKE_SIGMA_THRESHOLD: float = 5.0` (line 38).
  - `compute_stats` (lines 156–164) applies Welford's online algorithm over calibrated non-missing readings (`raw * 1.03`) and computes population standard deviation (`math.sqrt(m2 / count)`, `ddof=0`).
  - `clean_file` (lines 171–172, 194–197) flags `is_spike = 1` strictly when `abs(calibrated - mean) > 5.0 * std_population` (and `non_missing_count > 0 and std_population > 0.0`), else `0`. Spikes are flagged, never smoothed or dropped.
  - Edge cases verified: all-missing, constant (zero-std), and header-only files all produce `is_spike = 0` without division by zero.
- **Non-blocking observations:** `DECISION-01`/`HANDOVER-01` previously noted the 5σ threshold was provisional pending review (unchanged in `DECISION-01-v2`). Also, `is_spike` is serialized as `"0"`/`"1"` (consistent with `IMPLEMENT-01`; `DESIGN-01` had informally written `True`/`False`).

### 6. Sampling validation — **PASS**
- **Records:** `FACT-01-v2` (`2cff38b6-0a49-46fe-9a60-1b12c8ea962d`), promoted `FACT-01-v2` (`27a63139-7268-4eb1-8853-0b4c83236801` / KB chunk `7e71bf53-4219-4f01-9ecb-121ffc099f94`), superseding `FACT-01` (`673307b9-493d-4dd3-9dee-757630a51fba`), `DESIGN-01-v2` (`927c007c-0294-489c-821a-c9d7dd9d9742`).
- **Evidence in `reader.py`:**
  - `SAMPLING_INTERVAL_SECONDS: float = 90.0` (line 36) uses the current `FACT-01-v2` value, not the superseded `FACT-01` value `60`.
  - `compute_stats` (lines 133–149) computes consecutive deltas between parsed UTC datetimes across chunk boundaries (`previous_ts` persists across chunks) and warns to `stderr` whenever `abs(delta_seconds - 90.0) > 1e-6`, without dropping or interpolating rows (verified in smoke test).

### 7. Large-file strategy — **PASS**
- **Records:** `DEAD-02` (`4e1b8002-d814-4c07-b977-4b37c1d817f5`), KB *Known dead ends* (`bba00ee2-983a-54bb-87a8-f65aac10a237`), `HANDOVER-01` (`2f1ac18f-67ee-4c2a-b18f-6662ec1f604f`).
- **Evidence in `reader.py`:**
  - `CHUNK_SIZE: int = 50000` (line 35).
  - `iter_row_chunks` (lines 92–120) streams rows in bounded chunks of at most `50000`.
  - Two streaming passes per file (`compute_stats` using O(1) Welford accumulators + `clean_file` streaming output via `csv.writer`) keep memory `O(CHUNK_SIZE)`.
  - Files are processed sequentially; no `pandas` import or full-dataset merge exists.
- **Non-blocking observation:** `chunk_size: int = CHUNK_SIZE` binds the default at function definition time (line 92), which is harmless as long as `CHUNK_SIZE` is treated as a constant.

### 8. Reproducibility — **PASS**
- **Records:** `CONV-03` (`b637ede4-6727-4d73-b8a0-f2a8120f0a06`), KB *Code conventions* (`d0021c5f-272d-5756-bf05-70fa8081a58f`).
- **Evidence in `reader.py`:**
  - `SEED: int = 42` is declared (line 40); no randomness (`random`, etc.) is used anywhere in the module.
  - `find_input_files` sorts filenames deterministically (line 218).
  - Output uses fixed UTF-8 encoding, `\n` line terminators, ISO 8601 `Z` timestamps, and deterministic float formatting. Repeated runs produced byte-for-byte identical output in smoke testing.

### 9. Code style — **PASS**
- **Records:** `CONV-03` (`b637ede4-6727-4d73-b8a0-f2a8120f0a06`), KB *Code conventions* (`d0021c5f-272d-5756-bf05-70fa8081a58f`).
- **Evidence in `reader.py`:**
  - AST verification confirmed **0 unannotated parameters or return types** across all 10 functions (`parse_utc`, `format_utc`, `is_missing`, `parse_value`, `format_number`, `iter_row_chunks`, `compute_stats`, `clean_file`, `find_input_files`, `main`).
  - All module-level constants carry explicit type annotations, and docstrings/comments clearly reference the active LabMemory records.

## Additional Records Checked
- `DESIGN-01` (`c87e4973-5b2e-496f-8a86-8da5ca466af7`, pointer `f0286078-92b9-4420-b51f-1d643de4e89e`) — superseded by `DESIGN-01-v2` (`927c007c-0294-489c-821a-c9d7dd9d9742`).
- `IMPLEMENT-01` (`6386aa95-6d32-426f-ba51-3f5616cb4c9d`) — Stage 2 implementation record; note minor prose mismatch vs code (`IMPLEMENT-01` mentions `abs(value - file_mean) > 5.0 * population_std` in raw space while `reader.py` computes mean/std directly in calibrated space, matching `DECISION-01-v2`).
- KB intro chunk (`32f45173-8ab2-53d2-90fd-b39ad0dad778`) — confirmed versioned parameters live in memory and verified against current v2 records.
- Superseded records confirmed **not** used in `reader.py`: `FACT-01` (60 s, `673307b9-493d-4dd3-9dee-757630a51fba`), `FACT-02` (0.98, `b6daab70-722d-4a17-b267-b3f60098ce02`).
