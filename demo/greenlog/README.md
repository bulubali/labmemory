# GreenLog dual-agent demo

One feature — the GreenLog `reader.py` — taken from design to merged
code by two different coding agents sharing one Meko datapack
(`labmemory-demo`), with LabMemory's three mechanisms active.
Run 2026-12-21; transcripts and traces are kept with the integration
records (not in this repo). Reproduce with `demo/run_e2e.py` against
a local Meko (see `docs/meko-integration-plan.md` for setup facts).

## What happened, stage by stage

**Seed (pre-correction state).** The datapack held CONV-01..03,
DEAD-01..03, FACT-01 (60 s) and FACT-02 (0.98) as active v1 facts,
DECISION-01, HANDOVER-01, plus the GreenLog standards document in
the knowledge base. The v2 fact records did not exist yet.

**Stage 1 — design (Antigravity CLI / Gemini).** The design agent
consulted memory + knowledge and wrote `design.md`, recording a
`[DESIGN-01]` memory. It caught a real inconsistency: FACT-01 says
60 s, but HANDOVER-01 references a missing FACT-01-v2 and the raw
files show uniform 90 s spacing; FACT-02 says 0.98, but DECISION-01
quotes the corrected 1.03. It designed calibration at 1.03, kept
the interval configurable, and flagged both missing v2 records.

**Correction event (LabMemory lead agent).** FACT-01-v2 (90 s) and
FACT-02-v2 (1.03) were added as superseding versions.
`propagate_correction` flagged the dependents: FACT-01 →
DESIGN-01, HANDOVER-01; FACT-02 → DECISION-01, DESIGN-01,
HANDOVER-01. DECISION-01-v2 (5σ, population σ, under 1.03) and
DESIGN-01-v2 were reissued, and both correction lessons were
promoted to shared knowledge as summary copies (canonical records
stayed in memory search). Decision turns with plan + reasoning were
logged to the datapack conversation.

**Stage 2 — code (DeepSeek Harness / DeepSeek, fresh session).**
The coding agent read the design and the corrected records from
the datapack — no access to the design agent's conversation — and
implemented `reader.py` against the v2 values. First evaluation:
1 violation (CP6: the 90 s validation warned correctly, but the
interval constant's form wasn't machine-detectable). One rework
round → 0 violations.

**Stage 3 — review (Antigravity CLI, fresh session + LabMemory
guard).** The reviewer checked 9 areas against the datapack and
knowledge base (`review.md`): 9/9 pass, citing record ids per area,
including the promoted correction summaries. A deliberate
mean-fill "simplification" proposal was run through the guard:
**blocked** by DEAD-01 (raw similarity 0.561), with the verdict
logged as a decision trace.

**Stage 4 — merge.** `reader.py` merged here with `design.md` and
`review.md`; final evaluation 0 violations (7/7 checkpoints). A
handover memo was generated from current store state and stored as
a Meko artifact (SHA-256 verified, read-back byte-equal). Traces
replay captured: call log (tool/agent/latency + which memory ids
each search returned), conversation decision turns, and datapack
metrics (Meko's own accounting: 11,652 context tokens, 60% saved
vs raw). Call contents (query text) are off in the local Meko and
owner-gated in Settings; the replay shows ids and decision turns,
not query text — stated, not faked.

## The cross-agent moments to watch

1. A decision learned in one agent is followed by the other: the
   design agent's flagged discrepancy → correction records → the
   coding agent implements 90 s / 1.03 without ever seeing the
   design conversation.
2. Correction propagation names its dependents (DECISION-01,
   DESIGN-01, HANDOVER-01) instead of silently leaving stale
   decisions in place.
3. The guard blocks a repeat of DEAD-01 with the recorded reason.
4. The reviewer independently cites the promoted correction
   summaries — the learning loop is visible to a third session.

## Files

- `reader.py` — merged implementation (stdlib only).
- `design.md` — stage-1 design with per-choice record citations.
- `review.md` — stage-3 per-area verdicts with record citations.
- `../harness/` — fixture generator, 7-checkpoint evaluator,
  reference/naive readers, task prompts, runbook, self-test.
- `../run_e2e.py`, `../run_measurements.py` — orchestration
  (bubblewrap-sandboxed agents; datapack is the only route to
  conventions).
- Measurement results: `../../docs/measurements.md`.
