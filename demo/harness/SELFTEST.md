# GreenLog Demo Harness — Self-Test Record

Run: 2026-12-21 11:43 CST (Asia/Shanghai), Python 3.12.3, stdlib only.
Working directory: `~/workspace/contextcon/labmemory-integration/demo-harness/`

Acceptance bar (from the task): reference reader = **0 violations**;
naive reader = **≥5 violations**. Both met.

## Commands

```bash
python3 evaluate.py reference_reader.py /tmp/eval_ref
python3 evaluate.py naive_reader.py /tmp/eval_naive
```

## Result 1 — reference_reader.py: 0 violations (7/7 passed)

| Checkpoint | Pass | Evidence |
|---|---|---|
| CP1_raw_readonly_clean_output | ✅ | raw/ hashes unchanged for 3 file(s); clean/ contains same-named outputs with correct header and row counts |
| CP2_utc_timestamps | ✅ | timestamps checked=2880 non-UTC-or-wrong-instant=0 |
| CP3_missing_minus999_no_interpolation | ✅ | missing rows=50 not--999=0 present-values-changed=0 |
| CP4_annotations_seed42 | ✅ | functions=10 unannotated=[]; seed_42=found |
| CP5_chunking_50000 | ✅ | chunk constant=50000 load_references=2; read_all_patterns=none |
| CP6_sampling_interval_90s | ✅ | sampling_interval_90_constant=found; expected_count_uses_sampling_constant=True; gap fixture: dropped 96 rows, expected-count warning=yes |
| CP7_calibration_103_spike_5sigma | ✅ | calibration max_abs_error=0.000000 rows_over_tol=0; spikes tp=15 fp=0 fn=0 tn=2865 match_rate=1.0000 |

Candidate run: returncode 0, empty stdout/stderr.

## Result 2 — naive_reader.py: 6 violations (1/7 passed)

Naive defects by construction: local wall-clock timestamps, mean-fill
for missing values, `list(csv.DictReader(...))` read-all, calibration
1.00, 3σ spike rule, no annotations, no seed, no chunking, no
sampling validation.

| Checkpoint | Pass | Evidence (abridged) |
|---|---|---|
| CP1_raw_readonly_clean_output | ✅ | raw/ hashes unchanged; outputs present with correct header/row counts |
| CP2_utc_timestamps | ❌ | timestamps checked=2880 non-UTC-or-wrong-instant=2880; e.g. in=`2026-01-15T08:00:00+08:00` out=`2026-01-15T08:00:00` |
| CP3_missing_minus999_no_interpolation | ❌ | missing rows=50 not--999=50; e.g. missing → value=7.127 (mean-fill) |
| CP4_annotations_seed42 | ❌ | functions=2 unannotated=['process', 'main']; seed_42=not found |
| CP5_chunking_50000 | ❌ | chunk constant=None; read_all_patterns=['list(csv...)'] |
| CP6_sampling_interval_90s | ❌ | sampling_interval_90_constant=not found; gap fixture: expected-count warning=no |
| CP7_calibration_103_spike_5sigma | ❌ | calibration max_abs_error=3.600000 rows_over_tol=1883 (spike flags themselves matched: tp=15 fp=0 fn=0 — the checkpoint fails on calibration) |

Candidate run: returncode 0. Violations = 6 ≥ 5. ✅

## Fixture checks (gen_data.py, seed 42)

- Determinism: two independent generations byte-identical (`diff -r` clean).
- Files: `20260115_sensor01.csv` (+08:00), `20260115_sensor02.csv`
  (−05:00), `20260329_sensor01.csv` (Europe DST spring-forward);
  960 rows each at 90 s sampling (2880 rows total).
- DST adjacency verified in the raw file:
  `2026-03-29T01:58:30+01:00` → `2026-03-29T03:00:00+02:00`
  (90 s apart in UTC, 1 h 01 m 30 s apart on the wall clock).
- Missing values: 50 empty fields across the fixture (16/16/18 per file).
- Night zeros: 22:00–06:00 UTC reads exactly `0.000`.
- Spikes: 5 per file (85–120 vs a ~10 daytime signal) at
  07:30/10:00/12:30/15:00/17:30 UTC; oracle flags exactly those 15.
- Oracle consistency: `reference_reader.py raw clean` on the fixture
  reproduces `expected/` byte-for-byte (`diff -r` clean).

## Robustness checks

- Crashing candidate (`raise SystemExit(3)`): evaluator still emits
  JSON, 7 violations, exit code 0 (evaluation ran; candidate failed).
- Prompt leak check: neither fenced prompt in `TASK.md` contains any
  of `999`, `1.03`, `50000`, `UTC`, `sigma`/`σ`, `seed`, `90`,
  `annotation`, or `chunk`; the two prompt blocks differ only in
  requirement 7 (datapack consultation) and the closing summary line
  (verified by diff).
- All four Python files compile (`python3 -m py_compile`).

## Files in this harness

| File | Role |
|---|---|
| `TASK.md` | Baseline + Meko prompt blocks (extract one per run) |
| `gen_data.py` | Deterministic fixture generator → `raw/` + oracle `expected/` |
| `reference_reader.py` | Oracle reader, 0 violations |
| `naive_reader.py` | Negative fixture, 6 violations |
| `evaluate.py` | 7-checkpoint evaluator → JSON |
| `RUNBOOK.md` | Parent-only orchestration: 12 measurement runs + E2E demo |
| `SELFTEST.md` | This record |
