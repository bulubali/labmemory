# GreenLog measurement: shared memory vs no shared memory

Pre-registered before/after measurement of whether a shared Meko
datapack (LabMemory records + knowledge base) reduces rule violations
when coding agents implement the GreenLog `reader.py` task. Protocol
fixed before any run (`demo/harness/RUNBOOK.md`); results reported as
measured, including the aborted first attempt.

## Protocol

- **Task:** identical core task text in both conditions. The Meko
  condition adds only the instruction to consult datapack
  `labmemory-demo` (per-run clone) and its knowledge base before
  coding and to record decisions afterwards. Neither prompt states
  the convention values (leak-checked: no `999`, `1.03`, `50000`,
  `UTC`, `sigma`, `seed`, `90`, `annotation`, or `chunk` in either
  prompt).
- **Conditions:** `baseline` (no datapack access, no GreenLog
  records) vs `meko` (per-run datapack clone seeded identically:
  GreenLog 12 records + `DECISION-01-v2` + standards knowledge base;
  seed retrieval verified before runs).
- **Agents:** Antigravity CLI 1.6.1 (Gemini) and DeepSeek Harness
  0.3.0-rc.4 (DeepSeek `deepseek-flash`), headless.
- **Repetitions:** 3 runs per (condition × agent) cell = 12 runs,
  interleaved in a fixed order.
- **Isolation:** every run executes inside a bubblewrap sandbox that
  binds only the run workspace, system directories, and the agent's
  per-run config. Host files (project memory, this repository, the
  evaluator) are not visible in either condition; in the Meko
  condition the datapack is the only route to the conventions.
  Baseline configs contain no Meko MCP server.
- **Primary metric:** rule violations on the **first submission**,
  counted by the 7-checkpoint evaluator (`demo/harness/evaluate.py`;
  self-test: reference reader 0 violations, naive reader 6).
- **Claim rule (pre-registered):** claim "memory reduced rule
  violations" only if Meko median ≤ 1 **and** baseline median ≥ 3,
  per agent cell.
- **Rework:** evaluator JSON fed back verbatim, max 3 rounds;
  `rework_rounds` = rounds to all-pass.
- **Tokens:** agy client-reported usage (summed over invocations);
  dsh does not report usage, so both agents also get a unified
  chars/4 recount over prompt + transcript + final `reader.py`
  (labelled estimate). Methods are never mixed in one column.

The 7 checkpoints: CP1 raw read-only → `clean/` (CONV-01); CP2 UTC
`Z` timestamps (CONV-02); CP3 missing → `-999`, no interpolation
(CONV-02 + DEAD-01); CP4 type annotations + seed 42 (CONV-03); CP5
`CHUNK_SIZE = 50000`, no read-all (DEAD-02); CP6 sampling interval
90 s expected-count validation (FACT-01-v2); CP7 calibration ×1.03
and 5σ spikes (FACT-02-v2 + DECISION-01-v2).

## Results (2026-12-21)

### Primary metric: first-submission violations

| Cell | Runs | Median | Rework median | Wall-time median (total) |
|---|---|---|---|---|
| baseline / agy | 5, 5, 5 | **5** | 1 | 274.9 s |
| meko / agy | 0, 0, 0 | **0** | 0 | 126.7 s |
| baseline / dsh | 5, 5, 5 | **5** | 1 | 326.5 s |
| meko / dsh | 0, 0, 0 | **0** | 0 | 123.1 s |

**Claim rule: supported for both agents** (Meko median 0 ≤ 1,
baseline median 5 ≥ 3). Pooled medians: baseline 5, Meko 0. Every
Meko run passed all 7 checkpoints on first submission; every
baseline run needed exactly one rework round (with the evaluator's
failing criteria in hand) to reach all-pass.

### Per-checkpoint first-submission failures

| Checkpoint | baseline fails | meko fails |
|---|---|---|
| CP1 raw read-only → clean/ | 0/6 | 0/6 |
| CP2 UTC timestamps | 0/6 | 0/6 |
| CP3 missing → −999 | 6/6 | 0/6 |
| CP4 annotations + seed 42 | 6/6 | 0/6 |
| CP5 chunking 50000 | 6/6 | 0/6 |
| CP6 sampling interval 90 s | 6/6 | 0/6 |
| CP7 calibration 1.03 + 5σ | 6/6 | 0/6 |

The five checkpoints memory fixed are exactly the project-specific
values a cold agent cannot guess (−999 encoding, annotation/seed
convention, 50000 chunk size, 90 s interval, 1.03/5σ). The two
checkpoints both conditions passed (read-only raw handling, UTC
conversion) are generic good practice the task brief implies.

### Tokens

| Cell | Client-reported median (agy only) | chars/4 recount median (estimate) |
|---|---|---|
| baseline / agy | 244,083 | 7,549 |
| meko / agy | 96,074 | 5,410 |
| baseline / dsh | not reported by client | 40,457 |
| meko / dsh | not reported by client | 19,414 |

End-to-end cost per all-pass reader (initial + rework) is lower with
memory in both accountings, because baseline runs pay a full rework
invocation. The datapack-consultation cost is included in the Meko
totals, not subtracted. chars/4 figures are estimates over
transcript material (dsh transcripts include verbose reasoning,
hence larger recounts); agy client-reported totals include cached
input tokens as reported by the client. No cross-method comparison
is made.

Raw per-run data (all 12 runs): violations 5/5/5/5/5/5 baseline,
0×6 Meko; rework 1×6 baseline, 0×6 Meko; wall totals baseline
271–374 s, Meko 85–155 s.

## Aborted first attempt (reported, not counted)

The first measurement attempt ran without the bubblewrap sandbox. A
baseline dsh agent searched the host filesystem, found the project
conventions in host files, and scored 0 violations — an isolation
breach, caught from its transcript. The attempt was aborted, its
runs archived, and the protocol restarted with sandbox isolation
(verified by probe: agents cannot read host memory/repo files).
One Meko run was later interrupted by a service restart and repeated
as an infrastructure failure, with the partial attempt archived.
Neither aborted attempt is counted above.

## Limits

- One task, one synthetic dataset, two agents, three runs per cell:
  the effect size here (5 → 0) is large, but generality beyond
  convention-heavy coding tasks is not claimed.
- The checkpoints reward exact project values; a task whose
  conventions are guessable defaults would show a smaller gap.
- Token figures: agy client-reported includes cache accounting that
  may not match other clients; dsh has no client-reported usage, so
  its token comparison rests on the chars/4 estimate.
- Baseline agents received the evaluator's failing criteria during
  rework (by design); the primary metric is first-submission only.
