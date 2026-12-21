# LabMemory

A cross-agent research memory layer: conventions, recorded dead ends, versioned facts, decisions, and handovers that survive across agent sessions — so a fresh agent doesn't re-try failed approaches, doesn't compute with stale values, and doesn't need the previous agent's chat transcript to continue the work.

> **Status (2026-12-21): working Meko integration + dual-agent demo.** `MekoStore` is implemented against a local Meko 1.20261215.0 instance and the full test suite passes against it (35 tests, including GreenLog round-trip field equality, cross-agent supersession, guard calibration on real Meko scores, knowledge upload/search, artifact round-trip, correction-learning promotion, and decision-trace checks). Two different coding agents (Antigravity CLI / Gemini and DeepSeek Harness / DeepSeek) share one Meko datapack in the GreenLog demo under `demo/greenlog/`. This repository is being built as a ContextCon entry (theme 01, "Remember Everything"; submission deadline 18 January 2027, 01:30 Asia/Shanghai). All data is synthetic (GreenLog); nothing here is production software, and there are no users to report. Measured results are labelled with their method; estimates are labelled estimates.

## The problem

Multi-agent research work loses context in three specific, expensive ways:

1. **Repeated failures.** Agent B tries the approach Agent A already proved wrong, because the failure lived only in A's transcript.
2. **Stale facts.** A measurement gets corrected (a sampling interval is 90s, not 60s), but decisions computed from the old value are never revisited — nothing tracks what depended on it.
3. **Cold starts.** A new agent (or the same agent next week) must either re-read the entire history — paying full token cost, with stale and current values side by side — or start blind and re-ask settled questions.

LabMemory stores memory as typed, versioned records instead of chat text, and builds one mechanism against each failure mode.

## The three mechanisms

### 1. Dead-end guard — "we tried that; here's why it failed"

Failed approaches are stored as `dead_end` records with the observed failure and the conclusion. Before executing, an agent describes its proposed approach in keywords; the guard matches it against recorded dead ends and returns **blocked / warn / clear**, always carrying the matching records and their reasons so the verdict is auditable.

*Demo moment:* Agent A tries filling missing light values with the daily mean; night readings (true value 0) inflate, so A records `DEAD-01`. Agent B, cold-started later, proposes the same mean-fill — and is blocked with DEAD-01's reason before running anything. A compliant alternative (batch processing, gaps marked `-999`) clears.

### 2. Correction propagation — "that fact changed; what did it invalidate?"

Facts are versioned: a correction creates a new version that *supersedes* the old one, which is kept and marked `superseded` rather than deleted. Records declare what they depend on via `references`. When a fact is corrected, propagation walks the version chain and lists every dependent record with the old → new values and a concrete re-check action.

*Demo moment:* `FACT-02` (calibration coefficient) is corrected 0.98 → 1.03. Propagation flags `DECISION-01` (the 5-sigma anomaly threshold), which referenced FACT-02. Agent A re-derives the threshold under 1.03 and re-issues the decision as `DECISION-01-v2`; the original stays in the store as an audit trail. Retrieval always returns current versions, so Agent B computes with 90s / 1.03 and never sees 60s / 0.98 as current.

### 3. Handover memos — generated, not hand-written

A handover memo is generated from the store's current state: goal, done, open questions, risks (from the latest handover record), key facts at their current versions with superseded values noted, conventions, dead ends, and decisions with rationale. Because it is generated, correcting a fact updates the next memo automatically — the memo can't silently drift out of date.

*Demo moment:* Agent C reads only the generated memo and picks up the open item "sensor 3 drift suspected but not yet investigated", planning the check with the current sampling interval and calibration coefficient from the memo's key-facts section.

## Architecture

```
                ┌─────────────────────────────────────────────┐
   Agent A ───► │  labmemory package (Python stdlib only)     │
   Agent B ───► │                                             │
   Agent C ───► │  guard.py        dead-end guard             │
                │  corrections.py  correction propagation     │
                │  handover.py     handover memo generation   │
                │  tokens.py       context-assembly compare   │
                │                                             │
                │  store.py        MemoryStore protocol       │
                │       │                                     │
                │       ├── InMemoryStore   (reference impl)  │
                │       └── MekoStore       (Meko MCP + REST) │
                └─────────────────────────────────────────────┘
   Records: MemoryRecord (models.py) — id, kind
   (convention / dead_end / fact / handover / decision), title, body,
   version, supersedes, status (active / superseded), tags,
   created_by, references.
```

The `MemoryStore` protocol (`add`, `get`, `search` with relevance scores, `supersede`, `list_all`, `current_version`, `version_chain`) is the only seam the mechanisms depend on. Search in the reference implementation is a transparent keyword-overlap heuristic (title hits weigh 3, tag-token hits 2, body hits 1) — simple and inspectable by design. `MekoStore` provides Meko's semantic search behind the same interface (see below).

## Meko integration (measured 2026-12-21)

`MekoStore` (`labmemory/meko_adapter.py`) maps LabMemory records onto a local Meko datapack over MCP (Streamable HTTP) plus the REST API where MCP has no surface. Design decisions forced by measurement, not assumption:

- **Identity:** each record is one Meko memory whose text carries a `[LabMemory <id>]` header plus a machine-readable record line; Meko metadata mirrors id/kind/version/supersedes/tags/references, so metadata filters (`labmemory_id` exact, `labmemory_tags` contains) work server-side.
- **Supersession never edits in place.** A cross-agent `memory_update` test (agent B updating agent A's memory) returned `not_found` — Meko scopes updates to the writing agent. Corrections therefore add the new version with a `supersedes` link and compute status/version chains client-side, which also keeps the audit trail intact.
- **Enumeration uses REST pagination.** MCP `memory_get_all` returns only the 20 newest memories (page arguments ignored); `list_all` pages `GET /memories?scope=memories&page_size=100` instead. Verified complete and order-preserving beyond 20 records.
- **Canonical records are kept on add.** New Meko memories start as learnings; `add` immediately calls `POST /keep-as-memory`, making canonical records promote-proof. Promotion moves a memory out of memory search, so correction lessons are promoted as *summary copies* only — the canonical version chain is never promoted.
- **Guard thresholds are calibrated on Meko's raw cosine similarity** (`raw_similarity_score`, stable across datapacks; the reranked score drifts with the candidate set). Measured on GreenLog dead ends: true repeats raw 0.454–0.653, weak overlaps 0.302–0.479, compliant/unrelated approaches ≤0.338. Thresholds: block ≥0.43 with ≥2 action-token overlap with the dead end's title/tags, warn ≥0.28. The action-overlap condition exists because semantic search also matches a dead end's *conclusion* text — the compliant approach "process in batches and mark gaps -999" must clear, and does.

### Meko context coverage

| Meko context part | LabMemory use | Demonstrated |
|---|---|---|
| Memory | Typed records (conventions, dead ends, versioned facts, decisions, handovers) with metadata filters; guard + correction machinery read memory search | Test suite + demo |
| Knowledge | GreenLog standards document uploaded to the knowledge base; agents consult it via knowledge/context search alongside memory | Test suite + demo |
| Learning | Canonical records kept on add; correction lessons promoted as summary copies to collective knowledge; weak-search gaps readable via the questions API | Test suite + demo |
| Artifacts | Generated handover memos stored as content-addressed artifacts, SHA-256 verified on read-back | Test suite + demo |
| Conversations | One conversation per store session; decision turns carry plan + reasoning + LabMemory metadata | Demo |
| Decision traces | Call log (`/calls`, including which memory ids each search returned) + conversation decision turns + datapack metrics. Call *contents* (query text/scores) are off locally and settable only by the owner in Settings — the demo narrates this limit instead of faking query text | Demo |
| Postgres inside context | **Not available in the local Meko edition** (measured: SQLite + sqlite-vec storage, no connection fields, no SQL tool). No Postgres claim is made; the local structured-retrieval equivalent is metadata-filtered memory/KB/conversation search | Documented finding |
| Sharing | Two different coding agents read/write one datapack; promoted summaries are visible to all agents as collective knowledge with provenance. Team sharing beyond the machine is Meko Cloud (not linked) | Demo |

## Quickstart

Requires Python 3.10+. No dependencies, nothing to install.

```bash
python3 demo.py                          # narrated three-agent demo (in-memory)
python3 -m unittest discover -s tests -v # 35 tests (Meko integration tests skip without a server)
LABMEMORY_BACKEND=meko python3 -m unittest discover -s tests -v  # full suite against local Meko
```

The demo builds the GreenLog store in code (the same records are in `data/greenlog.json` as a loadable snapshot: 10 logical entries stored as 12 records, since each corrected fact keeps its superseded v1). The Meko-backed suite runs against throwaway `labmemory-test-*` datapacks it creates and deletes. `MekoStore` reads its Bearer token at runtime from `MEKO_TOKEN`/`MEKO_API_KEY` or the local MCP config file; tokens are never committed (see `.gitignore`).

The GreenLog dual-agent demo (`demo/greenlog/`: design → correction → code → review → merge across two coding agents sharing one datapack) and the pre-registered baseline-vs-memory measurement are documented in `docs/measurements.md`.

## Measured results (2026-12-21)

Pre-registered measurement, 12 sandboxed runs (3 per condition ×
agent; protocol and raw numbers in `docs/measurements.md`):

- **First-submission rule violations:** baseline median **5/7**,
  Meko median **0/7** — for both agents (Antigravity CLI/Gemini and
  DeepSeek Harness/DeepSeek). The pre-registered claim rule (Meko
  median ≤1 and baseline ≥3) is **supported**.
- **Rework:** baseline runs each needed 1 rework round to reach
  all-pass; Meko runs needed 0. Wall-time medians: baseline
  275–327 s vs Meko 123–127 s per all-pass reader.
- **Tokens:** agy client-reported medians 244,083 (baseline) vs
  96,074 (Meko) per all-pass reader; unified chars/4 recount
  (estimate) agrees in direction for both agents. Methods and
  limits are stated in `docs/measurements.md` — including an
  aborted first attempt whose isolation breach was caught and
  fixed with sandboxing before the counted runs.

## Token comparison: method and limits

`tokens.py` assembles an agent briefing two ways — a full-history dump (every record, including superseded versions) versus memory-retrieved context (standing conventions + current fact versions + top-k relevant records + guard warnings) — and compares estimated token counts.

- **Estimator:** `ceil(chars / 4)`, a rough English-text heuristic. It is **not a real tokenizer**; every number is labelled an estimate. Both sides use the same estimator, so the ratio is more meaningful than the absolute counts.
- **Demo run (2026-12-18, task "clean February logs"):** full-history dump ≈ **1,025 tokens (estimate)** vs memory-retrieved ≈ **427 tokens (estimate)** — about **58% fewer tokens (estimate)**. These figures come from the 13-record demo store; they demonstrate the mechanism, not a benchmark.
- **Limits:** the saving grows with history length and shrinks when a task genuinely needs most of the history; retrieval quality (here, keyword overlap) bounds how small k can be without losing needed context; and the comparison measures briefing size only — it says nothing about answer quality, which is the metric that ultimately matters and is not measured here.

One qualitative difference matters as much as size: the full-history dump contains the stale values ("Sampling interval is 60 seconds") next to the current ones, while the memory-retrieved briefing structurally excludes superseded versions.

## Data hygiene

All demo data is synthetic. "GreenLog" is a fictional greenhouse light-sensor log-cleaning pipeline; every device, number, and outcome is invented. No real research data is in this repository, and the design intent is that real lab data stays out of any shared datapack unless its owner deliberately puts it there (Meko's own FAQ notes it does not anonymise data automatically).

## Roadmap to 18 January 2027

Done (2026-12-21): Meko smoke + `MekoStore` implementation, guard
calibration, dual-agent E2E demo, pre-registered measurements.
Remaining:

1. **Demo video** (<5 min): guard block, correction propagation,
   cross-agent design→code, Traces replay. Decide whether to enable
   Meko Keep-call-contents in Settings before recording (owner-only
   toggle; without it, traces show ids/turns/metrics, not query
   text).
2. **Presentation + submission package:** slides, working demo
   link, public repo with setup instructions, metrics doc
   (`docs/measurements.md`). Publication is the owner's decision.
3. **Hardening:** mirror-direction demo run (dsh designs, agy
   codes) as supporting evidence; a third coding agent (Codex) when
   quota allows.

## Layout

```
labmemory/   models.py  store.py  guard.py  corrections.py
             handover.py  tokens.py  meko_adapter.py
data/        greenlog.json — synthetic dataset snapshot
demo.py      three-agent end-to-end demo (in-memory)
demo/        greenlog/ (merged dual-agent demo), harness/
             (fixture, evaluator, prompts, runbook),
             run_e2e.py, run_measurements.py
tests/       test_labmemory.py (unittest, 35 tests)
docs/        meko-integration-plan.md, measurements.md
```
