# GreenLog dual-agent demo

One feature — the GreenLog `reader.py` — taken from design to merged
code by two different coding agents sharing one Meko datapack, with
LabMemory's three mechanisms active. The demo of record ran
2026-12-21 on **Meko Cloud** (datapack `labmemory`); an earlier
identical run on a local Meko instance is summarised at the end.
Transcripts and traces are kept with the integration records (not
in this repo). Reproduce with `demo/run_e2e_cloud.py` (Meko Cloud,
via the surrogate relay described in `labmemory/meko_adapter.py`)
or `demo/run_e2e.py` (local Meko).

## Cloud run, stage by stage (2026-12-21)

**Seed (pre-correction state).** The cloud datapack held
CONV-01..03, DEAD-01..03, FACT-01 (60 s) and FACT-02 (0.98) as
active v1 facts, DECISION-01, HANDOVER-01, plus the GreenLog
standards document in the knowledge base (uploaded via Meko
Cloud's presigned-URL knowledge upload). The v2 fact records did
not exist yet.

**Stage 1 — design (Antigravity CLI / Gemini, 123 s).** The design
agent consulted cloud memory + knowledge through the relay and
wrote `design.md`, recording a `[DESIGN-01]` memory with the key
parameters and the record ids behind them.

**Correction event (LabMemory lead agent).** FACT-01-v2 (90 s)
and FACT-02-v2 (1.03) were added as superseding versions.
`propagate_correction` flagged the dependents: FACT-01 →
DESIGN-01, HANDOVER-01; FACT-02 → DECISION-01, DESIGN-01,
HANDOVER-01. DECISION-01-v2 (5σ, population σ, under 1.03) and
DESIGN-01-v2 were reissued, and both correction lessons were
promoted to shared knowledge as summary copies (canonical records
stayed in memory search — on cloud there is no keep-as-memory, so
the never-promote-canonical discipline is what protects them).
Decision turns with plan + reasoning were logged to the datapack
conversation.

**Stage 2 — code (DeepSeek Harness / DeepSeek, fresh session,
82 s).** The coding agent read the design and the corrected
records from the cloud datapack — no access to the design agent's
conversation — and implemented `reader.py` against the v2 values.
Its transcript shows it explicitly detecting the superseded v1
values ("FACT-01 v1 says 60 seconds; FACT-01-v2 says 90 seconds
supersedes") and reasoning through the spike rule's scale
invariance under the 1.03 calibration. First evaluation:
**0 violations** (7/7 checkpoints), no rework round needed.

**Stage 3 — review (Antigravity CLI, fresh session, 148 s +
LabMemory guard).** The reviewer checked 9 areas against the
cloud datapack and knowledge base (`review.md`): 9/9 pass, citing
record ids and cloud memory/KB-chunk UUIDs per area, including
the promoted correction summaries. A deliberate mean-fill
"simplification" proposal was run through the guard: **blocked**
by DEAD-01 (raw similarity 0.595 on cloud scores), with the
verdict logged as a decision trace.

**Stage 4 — merge.** `reader.py` merged here with `design.md`
and `review.md`; final evaluation 0 violations (7/7 checkpoints:
2880 timestamps verified UTC, 50 missing rows at -999, spikes
15 TP / 0 FP / 0 FN, calibration max error 0). A handover memo
was generated from current store state and stored as a Meko
artifact (SHA-256 verified, read-back byte-equal). Traces replay
captured: the cloud self-learning query log (query text, band,
best score per search — cloud keeps call contents by default,
unlike the local edition's owner-gated toggle), conversation
decision turns, per-stage token-usage markers, and datapack
metrics. Final datapack state: 15 LabMemory records (12 GreenLog
+ DESIGN-01, DESIGN-01-v2, DECISION-01-v2), knowledge document,
handover artifact.

## The cross-agent moments to watch

1. A decision learned in one agent is followed by the other: the
   design agent's recorded design → correction records → the
   coding agent implements 90 s / 1.03 without ever seeing the
   design conversation, and says so in its transcript.
2. Correction propagation names its dependents (DECISION-01,
   DESIGN-01, HANDOVER-01) instead of silently leaving stale
   decisions in place.
3. The guard blocks a repeat of DEAD-01 with the recorded reason
   (cloud raw similarity 0.595; local run measured 0.561 — same
   thresholds, no recalibration needed).
4. The reviewer independently cites the promoted correction
   summaries — the learning loop is visible to a third session.
5. A third agent (Codex, on the owner's own Windows machine)
   reviewed this merged reader against the same cloud datapack:
   it read the corrected values from memory (90 s / 1.03, citing
   `FACT-01-v2` / `FACT-02-v2`), passed all review areas, wrote
   the review back as `[CODEX-REVIEW-01]`, and blocked the
   mean-fill proposal citing `DEAD-01` + `CONV-02`
   (`[CODEX-GUARD-CHECK]`) — both write-backs verified by
   independent read-back. Its 3+3 measurement cells are reported
   in `../../docs/measurements.md` (baseline median 6, Meko
   median 2; the pre-registered claim rule is not met for Codex,
   both remaining failures form-level).

## Local run (2026-12-21, superseded by the cloud run)

The same script ran first against a local Meko 1.20261215.0
(datapack `labmemory-demo`): design caught the v1/v2
inconsistency itself; correction propagation flagged the same
dependents; coding needed one rework round (CP6 constant form)
to reach 0 violations; review 9/9; guard blocked mean-fill at
raw 0.561; handover artifact SHA-256 verified. Local traces
showed call ids/turns/metrics but not query text (owner-gated
Keep-call-contents). The cloud run above is the demo of record;
the local run remains the basis of the pre-registered
measurements in `../../docs/measurements.md`.

## Files

- `reader.py` — merged implementation (stdlib only).
- `design.md` — stage-1 design with per-choice record citations.
- `review.md` — stage-3 per-area verdicts with record citations.
- `../harness/` — fixture generator, 7-checkpoint evaluator,
  reference/naive readers, task prompts, runbook, self-test.
- `../run_e2e_cloud.py`, `../run_e2e.py`, `../run_measurements.py`
  — orchestration (bubblewrap-sandboxed agents; datapack is the
  only route to conventions).
- Measurement results: `../../docs/measurements.md`.
