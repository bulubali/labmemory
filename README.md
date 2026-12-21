# LabMemory

A cross-agent research memory layer: conventions, recorded dead ends, versioned facts, decisions, and handovers that survive across agent sessions — so a fresh agent doesn't re-try failed approaches, doesn't compute with stale values, and doesn't need the previous agent's chat transcript to continue the work.

> **Status (2026-12-21): working Meko integration on local Meko and Meko Cloud + three-agent demo.** `MekoStore` is implemented against a local Meko 1.20261215.0 instance and against Meko Cloud (`backend="cloud"`); the full test suite passes on both (35 tests in-memory/local including GreenLog round-trip field equality, cross-agent supersession, guard calibration on real Meko scores, knowledge upload/search, artifact round-trip, correction-learning promotion, and decision-trace checks; 9/9 integration tests on Meko Cloud). Three different coding agents share one datapack in the GreenLog demo under `demo/greenlog/` — Antigravity CLI (Gemini) and DeepSeek Harness (DeepSeek) on the VM, and Codex (GPT) on the owner's own Windows PC against the same Meko Cloud datapack (demo of record on cloud): Codex read the corrected values from memory, reviewed the merged reader, wrote its review back, and blocked a mean-fill proposal citing the recorded dead end — both write-backs verified by independent read-back. This repository is being built as a ContextCon entry (theme 01, "Remember Everything"; submission deadline 18 January 2027, 01:30 Asia/Shanghai). All data is synthetic (GreenLog); nothing here is production software, and there are no users to report. Measured results are labelled with their method; estimates are labelled estimates.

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

### Meko Cloud (measured 2026-12-21)

`MekoStore(..., backend="cloud")` runs the same record model against Meko Cloud's MCP endpoint (stateless Streamable HTTP, SSE responses). Agents on this machine reach it through a local relay that injects the credential from the vault surrogate — no API key exists in any file or agent config. Semantic differences from local Meko, each measured by probe before the adapter relied on it:

- **Every tool needs `conversation_id`** (the server returns `conversation_id_required` otherwise); `conversation_create` bootstraps without a datapack. Record enumeration uses `memory_get_all` pagination (works on cloud, page_size ≤100); listing rows carry text but no metadata, so records parse from the text record line, with a metadata fallback on direct fetch.
- **`memory_update` is not writer-isolated on cloud**: a second agent_id under the same account replaced another agent's memory text and the change persisted (locally this returns `not_found`). LabMemory still never edits in place; `get()` additionally recovers records whose text marker was stripped by a foreign edit, rebuilding from metadata via the known UUID.
- **No keep-as-memory on cloud.** Canonical-record protection is the never-promote discipline alone (correction lessons still promote as summary copies; promotion moves a memory out of memory search, verified on cloud). Platform self-learning auto-promotion is a documented residual risk.
- **Knowledge upload is a presigned-URL flow**: `knowledgebase_upload_document` returns a single-object S3 POST (deduplicated by content hash); the adapter uploads, polls to `COMPLETED`, and never logs or returns the presigned fields.
- **Guard calibration transfers**: the cloud calibration test passes with the local thresholds unchanged (block ≥0.43 + action overlap, warn ≥0.28); the demo's mean-fill proposal blocked at raw 0.595 (local: 0.561).
- **Traces are richer on cloud**: the self-learning query log carries query text, band, and best score per search by default (locally, call contents are owner-gated); `track_token_usage` records per-stage markers; metrics come from `datapack_describe` + `selflearning_status` (no REST call log on cloud).
- **Free-tier datapack quota**: datapack creation is capped and deletion is queued, so the cloud test suite reuses one datapack with wipe-and-reseed rotation instead of create/delete churn.
- **Postgres**: Meko's documentation states a YugabyteDB (Postgres-compatible) backend. Measured on the shared tier: `datapack_describe` exposes connection fields but they are empty, and no SQL surface is available to agents. The claim made here is therefore only *storage via Meko's memory/knowledge/artifact APIs on a Postgres-compatible backend* — no direct Postgres use is claimed.

### Meko context coverage

| Meko context part | LabMemory use | Demonstrated |
|---|---|---|
| Memory | Typed records (conventions, dead ends, versioned facts, decisions, handovers) with metadata filters; guard + correction machinery read memory search | Test suite + demo |
| Knowledge | GreenLog standards document uploaded to the knowledge base; agents consult it via knowledge/context search alongside memory | Test suite + demo |
| Learning | Canonical records kept on add (local) / never promoted (cloud, where keep-as-memory does not exist); correction lessons promoted as summary copies to collective knowledge; weak-search gaps readable via the questions API (local) / self-learning status (cloud) | Test suite + demo (both backends) |
| Artifacts | Generated handover memos stored as content-addressed artifacts, SHA-256 verified on read-back | Test suite + demo |
| Conversations | One conversation per store session; decision turns carry plan + reasoning + LabMemory metadata | Demo |
| Decision traces | Local: call log (`/calls`, including which memory ids each search returned) + conversation decision turns + datapack metrics; call *contents* are owner-gated in Settings. Cloud: self-learning query log carries query text/band/best score by default + conversation turns + `track_token_usage` markers + describe/status metrics | Demo (both backends) |
| Postgres inside context | Local edition: not available (measured: SQLite + sqlite-vec, no SQL tool). Cloud: vendor-documented YugabyteDB (Postgres-compatible) backend; measured connection fields empty on the shared tier and no SQL surface exposed, so the claim is API-level storage on a Postgres-compatible backend only — no direct Postgres use claimed | Documented finding (both backends) |
| Sharing | Two different coding agents read/write one datapack (local and cloud); promoted summaries are visible to all agents as collective knowledge with provenance. On cloud the same datapack is reachable from another machine: a third agent (Codex, on the owner's Windows PC) read the corrected values from the cloud datapack, reviewed the merged reader, and wrote its review and a guard-block verdict back — both verified by independent read-back | Demo (three agents, two machines, one cloud datapack) |

## Quickstart

Requires Python 3.10+. No dependencies, nothing to install.

```bash
python3 demo.py                          # narrated three-agent demo (in-memory)
python3 -m unittest discover -s tests -v # 35 tests (Meko integration tests skip without a server)
LABMEMORY_BACKEND=meko python3 -m unittest discover -s tests -v       # full suite against local Meko
LABMEMORY_BACKEND=meko-cloud python3 -m unittest discover -s tests -v # integration suite against Meko Cloud (via relay)
```

The demo builds the GreenLog store in code (the same records are in `data/greenlog.json` as a loadable snapshot: 10 logical entries stored as 12 records, since each corrected fact keeps its superseded v1). The local Meko suite runs against throwaway `labmemory-test-*` datapacks it creates and deletes; the cloud suite reuses one datapack with wipe-and-reseed rotation (free-tier create quota). `MekoStore` reads its Bearer token at runtime from `MEKO_TOKEN`/`MEKO_API_KEY` or the local MCP config file; on cloud it talks to a local relay that injects the credential, so no key is present in agent configs. Tokens are never committed (see `.gitignore`).

The GreenLog three-agent demo (`demo/greenlog/`: design → correction → code → review → merge across two coding agents sharing one datapack, then a third agent reviewing from another machine against the cloud datapack) and the pre-registered baseline-vs-memory measurement are documented in `docs/measurements.md`.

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
- **Third agent (Codex, cloud):** measured under the same
  protocol on Meko Cloud (3 + 3 runs, first submission only):
  baseline median **6/7**, Meko median **2/7**. The
  pre-registered claim rule (Meko median ≤1) is therefore
  **not met for Codex** — both remaining failures are form-level
  (a required-but-unused `SEED = 42` constant not declared; the
  90 s interval written as `timedelta(seconds=90)`, which the
  checker does not recognise, while the behavioural gap warning
  fired). Every value checkpoint passes with memory (calibration
  error 0.000000, spikes tp=15 fp=0 fn=0). Codex with memory used
  *more* client-reported tokens (median 43,026 vs 28,641;
  memory-search overhead, no rework loop to offset it). Full
  Codex table and isolation notes in `docs/measurements.md`.

## Token comparison: method and limits

`tokens.py` assembles an agent briefing two ways — a full-history dump (every record, including superseded versions) versus memory-retrieved context (standing conventions + current fact versions + top-k relevant records + guard warnings) — and compares estimated token counts.

- **Estimator:** `ceil(chars / 4)`, a rough English-text heuristic. It is **not a real tokenizer**; every number is labelled an estimate. Both sides use the same estimator, so the ratio is more meaningful than the absolute counts.
- **Demo run (2026-12-18, task "clean February logs"):** full-history dump ≈ **1,025 tokens (estimate)** vs memory-retrieved ≈ **427 tokens (estimate)** — about **58% fewer tokens (estimate)**. These figures come from the 13-record demo store; they demonstrate the mechanism, not a benchmark.
- **Limits:** the saving grows with history length and shrinks when a task genuinely needs most of the history; retrieval quality (here, keyword overlap) bounds how small k can be without losing needed context; and the comparison measures briefing size only — it says nothing about answer quality, which is the metric that ultimately matters and is not measured here.

One qualitative difference matters as much as size: the full-history dump contains the stale values ("Sampling interval is 60 seconds") next to the current ones, while the memory-retrieved briefing structurally excludes superseded versions.

## Data hygiene

All demo data is synthetic. "GreenLog" is a fictional greenhouse light-sensor log-cleaning pipeline; every device, number, and outcome is invented. No real research data is in this repository, and the design intent is that real lab data stays out of any shared datapack unless its owner deliberately puts it there (Meko's own FAQ notes it does not anonymise data automatically).

## Roadmap to 18 January 2027

Done (2026-12-21): Meko smoke + `MekoStore` implementation (local and
cloud backends), guard calibration, dual-agent E2E demo (local, then
cloud as demo of record), pre-registered measurements (local), and
the third-agent segment: Codex reviewed the merged reader and
returned a guard-block verdict against the cloud datapack from the
owner's own machine (write-backs verified by read-back), plus 3+3
Codex measurement cells under the same protocol (results in
`docs/measurements.md`; claim rule not met for Codex — median 2,
both failures form-level). Remaining:

1. **Demo video** (<5 min): guard block, correction propagation,
   cross-agent design→code, Traces replay. On cloud, traces carry
   query text by default (self-learning query log), so no
   owner-toggle decision is needed before recording.
2. **Presentation + submission package:** slides, working demo
   link, public repo with setup instructions, metrics doc
   (`docs/measurements.md`). Publication is the owner's decision.
3. **Hardening:** mirror-direction demo run (dsh designs, agy
   codes) as supporting evidence.

## Layout

```
labmemory/   models.py  store.py  guard.py  corrections.py
             handover.py  tokens.py  meko_adapter.py
data/        greenlog.json — synthetic dataset snapshot
demo.py      three-agent end-to-end demo (in-memory)
demo/        greenlog/ (merged dual-agent demo), harness/
             (fixture, evaluator, prompts, runbook),
             run_e2e.py, run_e2e_cloud.py, run_measurements.py
tests/       test_labmemory.py (unittest, 35 tests)
docs/        meko-integration-plan.md, measurements.md
```
