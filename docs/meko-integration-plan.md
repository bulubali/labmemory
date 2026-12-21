# Meko integration plan — as implemented (measured 2026-12-21)

This document records how LabMemory maps onto Meko and the measured
answers to the eight questions the original plan left open. Everything
below was verified against a running local Meko **1.20261215.0**
(commit `073f3bb`): MCP `http://127.0.0.1:7777/mcp` (Streamable HTTP,
Bearer token), REST `http://127.0.0.1:7777/api/v1`, 40 MCP tools,
SQLite 3.53.4 + sqlite-vec storage, Cloud not linked. Synthetic
GreenLog data only.

## The eight smoke questions, answered

1. **Install/start/datapack/ports.** Home-directory install (no sudo),
   service on `127.0.0.1:7777`. Datapacks are created per call
   (`datapack_create`); most tools require a `conversation_id` from
   `conversation_create` — including `datapack_list`/`datapack_create`
   and, in practice, `datapack_describe`/`datapack_metrics`, despite
   schemas marking it optional. Datapack selection is per call
   (`datapack_id`), not per connection. Persistence verified across
   sessions.
2. **`memory_add` schema.** `text` + `metadata` (JSON object passed as
   a string); returns `results[0].id` (UUID). No caller-chosen ids —
   LabMemory ids live in metadata (`labmemory_id`) and in a
   `[LabMemory <id>]` text header. Metadata values round-trip
   faithfully (arrays and ints included); exact-match and `contains`
   metadata filters work server-side.
3. **Search.** `memory_search` returns `score` (0–1, reranked) and
   `raw_similarity_score` (cosine). Weak matches (cosine < ~0.2) are
   omitted. `context_search` returns memory/knowledge/conversation
   buckets plus Meko's own token-savings accounting. Tag/kind
   filtering is done with metadata filters where possible and
   post-filtered client-side for status. Missing-information handling
   is the gaps/teach loop (weak searches surface as open questions).
4. **Mutability.** `memory_update` exists but is scoped to the writing
   agent: a cross-agent update test (agent B updating agent A's
   memory) returned `{"error": "not_found", ...}`; the writer's own
   update succeeds. Promoted memories reject edits. LabMemory
   therefore never edits in place: supersession adds the new version
   with a `supersedes` link and computes status/version chains
   client-side.
5. **Enumeration.** MCP `memory_get_all` returns only the 20 newest
   memories; `page`/`page_size` arguments are ignored. Full
   enumeration uses REST `GET /memories?datapack_id=…&scope=memories`
   with `page_size ≤ 100` pagination (verified complete, insertion
   order preserved, beyond 20 records).
6. **Traces.** Programmatic locally: `GET /calls` (tool, agent,
   latency, ok/error, and `steps[].ids` — which memory ids each
   search returned), conversation turns carrying `plan`/`reasoning`/
   metadata exactly, and datapack metrics (context size, efficiency,
   relevance). Call *contents* (query text, per-result scores) are
   off (`keep: false`, 7-day retention) and settable only by the
   owner in Web UI Settings — an agent-token `PUT` returns 403.
   LabMemory events (guard blocks, corrections) attach as
   conversation decision turns + decision memories.
7. **Datapack scoping.** Per call; two different MCP clients (and two
   different agent identities) share one datapack by id. Conversation
   reads are creator-scoped (`agent_id_mismatch` otherwise); memory
   search is datapack-wide across agents.
8. **Local vs cloud.** Local edition: no Postgres (SQLite storage, no
   connection fields, no SQL tool — "Postgres inside context" cannot
   be claimed locally); team sharing is Cloud-only; local
   cross-agent sharing works via datapack-wide search and collective
   (promoted) knowledge. Cloud not linked.

## Operation mapping (implemented in `labmemory/meko_adapter.py`)

| LabMemory operation | Meko mapping |
|---|---|
| `add` | `memory_add` with headed text + record-JSON line + metadata mirror; then `POST /keep-as-memory` (canonical = promote-proof) |
| `get` | REST enumeration to resolve id → UUID, verified via `memory_get_by_id` |
| `search` | `memory_search` with namespace/kind metadata filters; status post-filter; tag boost; blank-query+tags enumerates |
| `supersede` | `add` of new version with `supersedes`; status computed from links (never `memory_update`) |
| `list_all` | REST `/memories?scope=memories` pagination |
| `current_version` / `version_chain` | Resolved from `supersedes` links over `list_all` |
| Guard | Thresholds on `raw_similarity_score` (block ≥0.43 + ≥2 action-token overlap; warn ≥0.28); calibration below |
| Knowledge | `knowledgebase_upload_file` + status poll; `knowledgebase_search`; delete works |
| Learning | Keep canonicals; promote correction *summary copies* only (`promote_correction_summary`); gaps/teach via `/questions` |
| Artifacts | `artifact_put`/`artifact_get`; handover memos SHA-256-verified; no artifact delete exists |
| Decision traces | `conversation_add_message` with plan+reasoning+metadata; replay via `/calls` + `conversation_get` + metrics |

Serialization detail: REST list responses carry memory text but not
full metadata, so each memory's text ends with a
`LabMemory-Record-JSON: {…}` line carrying the complete record; reads
parse it, guaranteeing field round-trip equality (asserted by tests).

## Guard calibration (measured)

Raw cosine (`raw_similarity_score`) is stable across datapacks; the
reranked `score` drifts with the candidate set (the same compliant
query scored DEAD-01 0.338 in one datapack and 0.469 in another), so
the guard decides on raw similarity.

| Case class | Raw similarity (top dead-end hit) | Verdict |
|---|---|---|
| True repeats (mean-fill paraphrases, one-shot merge, local-time parsing) | 0.454–0.653 | blocked (≥0.43 + ≥2 action-token overlap) |
| Weak overlaps (plot weekly totals, summarize missing counts, merge two small files) | 0.302–0.479 | warn |
| Compliant approach ("process in batches, mark gaps -999") | ≤0.338, 0 action overlap | clear |
| Unrelated (rename folder, README, calibrate 1.03) | no hits | clear |
| Zero-lexical-overlap paraphrase ("impute gaps with averages") | raw 0.381, rerank 0.571 | warn (high rerank, no action evidence) |

The action-overlap condition (proposed approach vs the dead end's
title/single-word tags) is load-bearing: semantic search matches a
dead end's *conclusion* text too, so score alone would warn on the
compliant approach. Calibration cases are locked in
`TestMekoIntegration.test_guard_calibration_on_meko_scores`.

## Test evidence

- In-memory suite: 35 tests run, 26 pass, 9 Meko-integration tests skip.
- Meko suite (`LABMEMORY_BACKEND=meko`): **35/35 pass**, including
  GreenLog 12-record field equality (incl. metadata), enumeration
  beyond 20, cross-agent update rejection + cross-agent supersede,
  guard calibration, knowledge upload/search, artifact round-trip,
  correction-learning promotion keeping the canonical searchable, and
  decision-trace + call-log checks.

## Known limits (stated, not worked around)

- No Postgres/SQL surface locally; structured retrieval = metadata
  filters + `context_search` buckets.
- Call contents off unless the owner enables Keep in Settings; trace
  replay shows call ids/memory ids/decision turns/metrics, not query
  text.
- No artifact delete; artifacts are versioned by content.
- Promoting a canonical record would remove it from memory search —
  prevented by keep-on-add; only summary copies are promoted.
- Team sharing beyond the machine requires Meko Cloud.
