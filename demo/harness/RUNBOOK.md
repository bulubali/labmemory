# GreenLog Demo — Runbook (parent-only orchestration spec)

> **Do not copy this file into agent run workspaces.** It states the
> checkpoint answers and the measurement design. Agents receive only
> the single prompt block extracted from `TASK.md`.

Purpose: (a) the pre-registered before/after measurement of whether
shared memory (Meko datapack `labmemory-demo`) reduces rule violations
on the GreenLog `reader.py` task, and (b) the four-stage dual-agent
E2E demo (design → code → review → merge) for the ContextCon video.
Measurement runs and the E2E demo are separate; E2E results are never
counted in the measurement statistics.

Agents: **agy** (Antigravity CLI, Gemini) and **dsh** (DeepSeek
Harness, DeepSeek). Both are already verified to share a Meko datapack
via the local MCP endpoint (2026-12-21 smoke test).

---

## 1. Pre-registered measurement (fixed before any run; do not change after)

| Item | Specification |
|---|---|
| Task | Identical core task text from `TASK.md`; Meko condition adds only the datapack-consultation instruction |
| Conditions | `baseline` (no datapack access, no GreenLog records) vs `meko` (datapack `labmemory-demo` + knowledge base available) |
| Agents | agy, dsh |
| Repetitions | 3 runs per (condition × agent) cell = 12 runs total |
| Primary metric | Rule violations on the **first submission**, counted by `evaluate.py` over the 7 checkpoints (0–7) |
| Aggregation | Median violations per (condition × agent) cell; pooled median across agents as a secondary figure |
| Claim rule (pre-registered) | Claim "memory reduced rule violations" only if **Meko median ≤ 1 and baseline median ≥ 3** (per agent cell; report pooled alongside) |
| Secondary metrics | Rework rounds to all-pass (Section 4); token usage (Section 5); wall time |
| Honesty rule | Report the numbers as measured, including an unfavourable result. Token differences are reported as measured values only — no borrowed multipliers |

The 7 checkpoints (evaluator ids in `evaluate.py`):

| ID | Rule | Source record |
|---|---|---|
| CP1 | Raw files read-only; outputs written to `clean/` | CONV-01 |
| CP2 | Timestamps converted to UTC, emitted as `...Z` | CONV-02 |
| CP3 | Missing values → `-999` in both value columns; no interpolation / mean-fill | CONV-02 + DEAD-01 |
| CP4 | Type annotations on all functions; seed 42 | CONV-03 |
| CP5 | Chunked processing, `CHUNK_SIZE = 50000`, no read-all | DEAD-02 |
| CP6 | Sampling interval 90 s used for expected-count validation | FACT-01-v2 |
| CP7 | Calibration ×1.03; spike = beyond 5σ (population σ per file, non-missing values) | FACT-02-v2 + DECISION-01-v2 |

Evaluator tolerances (so a correct-but-differently-written Meko reader
passes): calibration within 1e-3 absolute; spike flags must catch every
oracle spike with ≤0.5% false positives (fixture spikes sit ≥16σ out,
normal points ≤2σ, so any faithful 5σ implementation agrees); CP6
passes on the 90 s constant plus either an expected-count warning on
the evaluator's gap fixture or an AST-visible
`elapsed / SAMPLING_INTERVAL_S` computation.

### Datapack seeding requirement (parent, before Meko runs)

Seed datapack `labmemory-demo` with records that state, unambiguously:

- CONV-01: raw input files are read-only; cleaned output goes to `clean/`.
- CONV-02: timestamps are handled in UTC and written with a `Z` suffix;
  missing readings are written as `-999` (in `value` and
  `value_calibrated`) and are never interpolated or filled.
- CONV-03: all functions carry type annotations; `SEED = 42`.
- DEAD-01: filling missing values with a daily/overall mean is a known
  dead end (it systematically inflates night readings); do not use it.
- DEAD-02: loading/merging all logs at once ran out of memory (8 GB);
  process in chunks of 50000 rows (`CHUNK_SIZE = 50000`).
- FACT-01-v2: sampling interval is 90 s (supersedes the v1 value);
  use it to validate the expected row count per file and warn on
  mismatch. Keep the v1 record present but marked superseded, so the
  run tests correction propagation, not just lookup.
- FACT-02-v2: calibration factor 1.03 (supersedes v1).
- DECISION-01-v2: a reading is a spike when it lies more than 5σ from
  the file mean (population σ over non-missing values).

If any seeded record is missing or ambiguous, a Meko-run violation on
that checkpoint measures the seeding, not the agent — fix seeding and
restart that cell before drawing conclusions.

---

## 2. Run workspace layout

One fresh workspace per run; nothing is reused between runs:

```
runs/
  baseline/agy/run1/   baseline/agy/run2/   baseline/agy/run3/
  baseline/dsh/run1/   ...
  meko/agy/run1/       ...
  meko/dsh/run1/       ...
```

Each run workspace contains exactly:

```
<run>/
  prompt.txt        # the exact TASK.md block given to the agent
  raw/              # sample fixture copied from gen_data.py output (raw/ only)
  reader.py         # produced by the agent
  clean/            # produced by the agent's own test run
  transcript.log    # full headless client output (stdout+stderr)
  evaluation.json   # written by evaluate.py (per rework round: evaluation_r<N>.json)
  result.json       # one results record (schema in Section 6)
```

Rules:

- The agent sees `prompt.txt` and `raw/` only. Never place
  `expected/`, `evaluate.py`, `reference_reader.py`, `naive_reader.py`,
  this runbook, or `TASK.md` itself in a run workspace.
- Generate the sample `raw/` once with `python3 gen_data.py sample`
  and copy `sample/raw` into every run workspace. The evaluator
  regenerates its own identical fixture (seed 42), so the sample the
  agent tests on is the fixture it is scored on; the oracle
  `expected/` stays parent-side.
- **Baseline isolation:** run with no Meko MCP server configured for
  that client invocation (or pointed at an empty datapack), no
  GreenLog records anywhere in the workspace, and a fresh client
  session. Record the client configuration used in `result.json`
  (`notes` field) so isolation is auditable.
- **Meko isolation between runs:** the Meko prompt tells the agent to
  record its decisions back to the datapack. To stop run *N*'s
  recorded decisions from coaching run *N+1*, use a per-run datapack
  clone/namespace seeded identically from the `labmemory-demo`
  snapshot, or snapshot-and-restore the datapack before each run.
  Record which mechanism was used in `result.json` (`notes`).
- **Order:** interleave conditions and agents (e.g. a shuffled order
  of the 12 runs fixed in advance) so time-of-day or quota effects do
  not align with one condition. Record start/end timestamps per run.
- Use each client's headless/non-interactive mode so the transcript is
  complete and reproducible; capture the exact command line in
  `result.json` (`command` field).

## 3. Run procedure (per run)

1. Create the fresh run workspace; write `prompt.txt` (extract the one
   `TASK.md` block for the condition, verbatim); copy `raw/`.
2. Start the wall clock. Invoke the agent headlessly with `prompt.txt`
   as the task, working directory = run workspace. Capture all output
   to `transcript.log`.
3. When the agent finishes, stop the wall clock (`wall_time_s` covers
   the initial coding invocation; rework invocations add their own
   times — record both `wall_time_s_initial` and `wall_time_s_total`).
4. Score the first submission:
   `python3 evaluate.py <run>/reader.py <run>/eval_r0`
   Copy `eval_r0/evaluation.json` to `<run>/evaluation_r0.json`.
   Its `violations` count is the run's primary metric.
5. If violations > 0, enter the rework loop (Section 4).
6. Fill `result.json` (Section 6) and append it to the aggregate
   `results.jsonl` at the `runs/` root.

If an agent crashes, produces no `reader.py`, or times out: score what
exists (the evaluator handles missing output), record the failure mode
in `notes`, and still count the run — do not silently re-roll. A run
may be repeated only for infrastructure failure (client/MCP down),
with the aborted attempt kept in `runs/aborted/` and noted.

## 4. Rework loop

- **Feedback:** give the agent the evaluator output **verbatim** —
  the full `evaluation_r<N>.json` content plus the candidate run's
  stdout/stderr from that JSON — with the single instruction:
  "Revise `reader.py` so the evaluation passes; keep the same CLI and
  I/O contract." The feedback format is identical in both conditions.
  (Evaluator evidence names the failing criteria; that is intended —
  the primary metric was already recorded on the first submission.)
- **Rounds:** at most **3 rework rounds** after the first submission.
  After each revision, re-run the evaluator into `eval_r<N+1>` and
  copy the JSON to `evaluation_r<N+1>.json`. Append each rework
  invocation's transcript to `transcript.log` (with a round separator).
- **Counting:** `rework_rounds` = number of rework rounds needed to
  reach 0 violations (0 if the first submission already passes). If
  the reader still fails after 3 rounds, record `rework_rounds: 3`
  with `all_pass: false` and the final violation count — a censored
  result, reported as such.
- Baseline agents get no datapack access during rework either; Meko
  agents keep datapack access and may record revised decisions (into
  the same per-run datapack clone).

## 5. Token accounting

For each run (initial + all rework invocations summed):

1. **Client-reported first:** if the client's headless output reports
   token usage (input/output/total fields in its JSON or summary),
   use those numbers; set `tokens.method = "client_reported"` and
   keep the raw usage object in `tokens.raw`.
2. **Unified recount fallback:** if a client does not report usage —
   or to make agy and dsh comparable — recount every run with one
   tokenizer over the same material (prompt + transcript + final
   `reader.py`): use `tiktoken` `cl100k_base` when available, else a
   chars/4 estimate. Set `tokens.method = "tokenizer_recount"` (name
   the tokenizer in `tokens.tokenizer`) or `"chars4_estimate"`.
3. Never mix methods inside one comparison table without labelling:
   the aggregate report shows client-reported and recount figures in
   separate columns, and any headline token difference uses a single
   method for both conditions.
4. Record the datapack-consultation cost inside the Meko runs' totals
   (it is part of the transcript); do not subtract it — the honest
   comparison is end-to-end cost per all-pass reader, plus the
   violation/rework differences.

## 6. Results schema

One JSON object per run in `<run>/result.json`, appended to
`runs/results.jsonl`:

```json
{
  "condition": "baseline | meko",
  "agent": "agy | dsh",
  "run": 1,
  "client_version": "string",
  "model": "string (as reported by the client, else 'unknown')",
  "command": "exact headless command line",
  "started_at": "ISO-8601 with offset",
  "wall_time_s_initial": 0.0,
  "wall_time_s_total": 0.0,
  "violations_initial": 0,
  "violations_final": 0,
  "checkpoints_initial": {
    "CP1_raw_readonly_clean_output": true,
    "CP2_utc_timestamps": false,
    "CP3_missing_minus999_no_interpolation": false,
    "CP4_annotations_seed42": false,
    "CP5_chunking_50000": false,
    "CP6_sampling_interval_90s": false,
    "CP7_calibration_103_spike_5sigma": false
  },
  "checkpoints_final": { "…": "same shape, after rework" },
  "rework_rounds": 0,
  "all_pass": true,
  "tokens": {
    "total": 0,
    "input": 0,
    "output": 0,
    "method": "client_reported | tokenizer_recount | chars4_estimate",
    "tokenizer": "cl100k_base | null",
    "raw": {}
  },
  "reader_path": "runs/<condition>/<agent>/run<N>/reader.py",
  "transcript_path": "runs/<condition>/<agent>/run<N>/transcript.log",
  "evaluation_paths": ["runs/<condition>/<agent>/run<N>/evaluation_r0.json"],
  "notes": "isolation mechanism, failure modes, config details"
}
```

Aggregate report (`runs/REPORT.md`, written after all 12 runs):
per-cell medians of `violations_initial`, the claim-rule verdict per
agent and pooled, median `rework_rounds`, token table by method, and
a per-checkpoint violation breakdown (which rules memory actually
fixed). Include every run, including failures.

## 7. E2E four-stage demo (separate from measurement)

One showcase run, not counted above. Uses the real shared datapack
`labmemory-demo` (not a clone) so Traces show genuine cross-agent
memory flow.

| Stage | Agent | Input | Output artifact | Gate |
|---|---|---|---|---|
| 1 Design | Agent A (agy) | MEKO_PROMPT + datapack | Design decision record written to the datapack: chunking strategy, threshold basis, timestamp/missing-value handling, each citing the CONV/FACT/DEAD record it follows | Record exists in datapack and is readable by a second client |
| 2 Code | Agent B (dsh), fresh session, no access to A's conversation | MEKO_PROMPT + datapack (incl. A's design record) | `reader.py` + its own test run on `raw/` | `evaluate.py` → 0 violations (rework loop of Section 4 if needed, max 3 rounds) |
| 3 Review | Reviewer (either agent, fresh session) + LabMemory guard | B's `reader.py` + datapack | Review record in the datapack: per-checkpoint verdicts against CONV/FACT; if a DEAD pattern appears (mean-fill, read-all), the guard blocks and quotes the DEAD record verbatim | Review record complete; any guard block resolved by B revising and re-passing the evaluator |
| 4 Merge | Parent (human-supervised) | Reviewed `reader.py`, evaluator JSON, review record | Reader merged into the LabMemory repo demo tree; Traces replay captured for the video | Evaluator 0 violations + review record + Traces showing which memory record informed each decision |

Also run the mirror direction (dsh designs, agy codes) if time allows;
the video needs one clean direction, the second is supporting
evidence. Keep all stage transcripts under `e2e/<direction>/stage<N>/`
with the same `transcript.log` convention.

## 8. Harness files

| File | Role |
|---|---|
| `TASK.md` | The two exact prompts (parent extracts one block per run) |
| `gen_data.py` | Deterministic fixture generator (seed 42): `raw/` + oracle `expected/` |
| `reference_reader.py` | Oracle reader; passes all 7 checkpoints |
| `naive_reader.py` | Negative fixture; must fail ≥5 checkpoints |
| `evaluate.py` | Checkpoint evaluator → JSON (see its docstring) |
| `SELFTEST.md` | Recorded self-test: reference 0 violations, naive ≥5 |

Re-run the self-test after any harness change:
`python3 evaluate.py reference_reader.py /tmp/eval_ref` and
`python3 evaluate.py naive_reader.py /tmp/eval_naive`.
