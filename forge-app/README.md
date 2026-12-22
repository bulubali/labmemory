# LabMemory for Jira

A minimal Atlassian Forge app that gives a dev team shared
project memory **inside Jira**: the facts the team agreed on, the dead
ends it already tried, and what breaks when a fact changes.

**Status: registered and deployed.** App ID
`15496d7b-7978-4e64-89c7-af5380e09501`; production version 2.0.0
deployed 2026-12-22 and verified live in issue LM-1 on the
developer's Jira site (panel shows the seeded records, current fact
`90s / 1.03` and the daily-mean dead end); a Sharing installation
link has been generated for evaluation. Local pre-deployment
verification is recorded in [VERIFY.md](VERIFY.md).

Note: `manifest.yml` in this repo intentionally has no `app.id` —
`forge register` writes it into the deployer's own copy. To run your
own instance, register the app under your Atlassian account first.

## What it does

Three features, all in a Jira issue panel (`jira:issuePanel`, UI Kit):

1. **Dead-end guard** — type a proposed approach; the app warns when it
   resembles a recorded dead end (or a superseded fact value). The check
   is plain token-overlap scoring in `src/logic.js` (overlap coefficient
   ≥ 0.3 with ≥ 2 matched tokens). **No LLM calls, no Forge LLM APIs,
   no external network calls — zero paid calls.** It can miss
   paraphrases and can false-alarm on shared vocabulary; warnings show
   the matched tokens and both scores so a human can judge.
2. **Correction propagation** — supersede a fact with a new value; the
   app marks the old fact superseded, stores the replacement, and lists
   every record that referenced the old fact or mentions the old value,
   plus the Jira issues those records touch. It only *lists* them; it
   never edits Jira issues.
3. **Handover memo** — generates a plain-text memo from stored records:
   current facts to quote, dead ends not to retry, decisions, notes, and
   superseded values that must no longer be quoted.

The panel also lists memories relevant to the current issue (ranked by
issue-key match + token overlap with the issue summary) and has a form
to add a memory (fact / dead-end / decision / note).

### Rovo MCP tools (`rovo:mcp` + `action` modules)

The same memory is exposed as four tools that Rovo agents and
MCP-compatible clients can invoke (Codegeist's "Best app with Atlassian
MCP" bonus requires tools exposed via the `rovo:mcp` module):

| Tool | Verb | What it does |
|---|---|---|
| `search-team-memory` | GET | Ranked search over stored records; superseded values flagged do-not-quote |
| `check-dead-end` | GET | Warns when a proposed approach resembles a recorded dead end or superseded value |
| `get-handover-memo` | GET | The handover memo (current facts, dead ends, decisions, superseded warnings) |
| `record-team-memory` | CREATE | Stores a confirmed fact/decision/dead end/note so the next agent inherits it |

Tool handlers are plain Forge functions in `src/index.js` reusing the
panel's storage and logic; responses are compact summaries (action
responses are capped at 1 MB). `SKILL.md` in this repo tells
third-party agents how to use the tools. Tools need Rovo activated on
the site to be invoked from Rovo Studio; external MCP clients connect
at `https://mcp.atlassian.com/forge/<appId>` after a site admin enables
exposure. The tools are deployed with the app; invoking them from
Rovo additionally needs Rovo activated on the installing site.

### Resolvers (`src/index.js`)

| Resolver | Input | Output |
|---|---|---|
| `getMemories` | `{ query? }` | Ranked records for the current issue |
| `addMemory` | `{ kind, title, body, value?, tags? }` | The stored record |
| `checkDeadEnd` | `{ proposal, threshold? }` | Warnings with overlap/jaccard/matched tokens |
| `supersedeFact` | `{ factId, newValue, newTitle?, reason? }` | Old + replacement fact, affected records/issues |
| `getHandover` | `{}` | Memo text + counts |

Pure logic (tokenizer, scoring, affected-record matching, memo builder)
lives in `src/logic.js` with no Forge imports, so it is unit-testable
with plain Node: `npm run test:logic`.

### Storage

Forge key-value storage via `@forge/kvs` (the current Forge storage
API; `@forge/api` 8.x no longer exports the legacy `storage` object —
verified against the installed 8.6.1 type definitions, see VERIFY.md).
All records live under one key (`labmemory-records-v1`) as a JSON
array. On first read the resolver lazy-seeds synthetic demo records
from `seed/demo-data.json` (GreenLog-style: current fact `90s / 1.03`,
superseded fact `60s / 0.98`, one dead end — daily-mean fill — plus a
note that used the old value, so correction propagation has something
to find).

Known storage limit: whole-array read-modify-write means two
simultaneous `addMemory` calls could race. A production version should
use per-record keys or KVS entities with indexes.

## Permissions — every scope justified

`manifest.yml` requests exactly two scopes:

| Scope | Why |
|---|---|
| `read:jira-work` | One read-only Jira REST call (`GET /rest/api/3/issue/{key}?fields=summary`) so `getMemories` can rank memories against the issue being viewed. Failure degrades to issue-key matching only. |
| `storage:app` | Required for Forge KVS access; without it every storage call fails authorization. |

Deliberately **not** requested:

- `write:jira-work` — the app never writes to Jira (no comments, field
  edits, or transitions). Correction propagation lists affected issues
  for a human to act on. Add this scope only if a future feature (e.g.
  posting the handover memo as a comment) is explicitly approved.
- Any `permissions.external` fetch — the app makes zero external
  network calls (no LLM, no analytics, no webhooks), which also keeps
  it eligible in principle for Atlassian's "Runs on Atlassian" criteria.
  Eligibility itself has not been assessed by Atlassian.

## How to deploy your own instance

Everything below needs your own Atlassian developer account and a Jira
Cloud site.

Prerequisites: Node ≥ 18, an Atlassian account, a Jira Cloud developer
site (Atlassian offers free dev sites for Forge development).

```bash
cd forge-app
npm install                 # installs deps incl. @forge/cli (devDependency)
npx forge login             # your account: email + API token
npx forge register          # creates the app, fills app.id in manifest.yml
npx forge lint              # now able to run (requires login — see VERIFY.md)
npx forge deploy            # deploys to the development environment
npx forge install           # interactive: pick the Jira site + product
```

For local development against the installed app: `npx forge tunnel`,
then open any Jira issue — the **LabMemory** panel appears on the issue
view. The first panel load seeds the demo records automatically.

Exact CLI flags/prompts may differ by CLI version (the production
deployment used Forge CLI 16.2.0 in non-interactive mode); follow the
official Forge docs if a step disagrees with this sketch.

### Two-minute demo script (after install)

1. Open an issue (any key) → LabMemory panel lists the seeded records,
   current fact `90s / 1.03` first.
2. Dead-end guard: enter “Fill missing sensor readings with the daily
   mean” → warning fires, matched tokens shown.
3. Add a note referencing the current fact (e.g. a Q4 estimate note
   citing `90s / 1.03`), then supersede fact `fact-poll-current`
   with a new value (e.g. `120s / 1.05`) → the propagation list
   names your note and the issue as still referencing the old value.
4. Generate handover memo → current facts, dead end, and the
   superseded-value warning in one copyable text.

## Honest limits

- **Live verification is narrow.** The panel was verified rendering
  seeded records in one issue on the developer's site; the full
  guard/propagation/memo flow, Rovo tool invocation (the dev site
  has no Ask Rovo entry), and multi-user behavior have not been
  exercised end-to-end on a live site.
- **Similarity is lexical, not semantic.** Token overlap catches
  “daily mean fill” vs “filling with the daily mean”; it will miss
  “impute gaps with averages” and may flag unrelated text sharing
  words like “sensor”. Thresholds are constants in `src/logic.js`.
- **No authorization model beyond Jira's.** Anyone who can open the
  panel can add/supersede memories. A real version needs a permission
  check (e.g. project role) before writes.
- **Relevance ranking is simple** (issue-key match + token counts). No
  embeddings, by design (zero paid calls).
- **Single-key storage** (race noted above); no pagination beyond
  returning the top 20 ranked records.
- Seed data is synthetic and lazy-seeded on first read; a production
  version should seed only in a demo mode and start empty.

## Local checks (no account needed)

```bash
npm install
npm run test:logic     # 20 assertions over src/logic.js + seed data
npm run check:syntax   # node --check on backend JS
python3 test/manifest-check.py  # rovo:mcp/action/app.rovo structure vs docs
```

`npm run lint:forge` exists but requires `forge login` first — see
VERIFY.md for exactly how that was established.

## Project layout

```
manifest.yml            Forge manifest (issuePanel + rovo:mcp actions + scopes)
package.json            @forge/* deps pinned to current majors (see VERIFY.md)
src/index.js            Resolvers + MCP tool handlers (storage + Jira REST wiring)
src/logic.js            Pure logic (token overlap, propagation, memo, tool search)
src/frontend/index.jsx  Issue panel UI (UI Kit, @forge/react)
seed/demo-data.json     Synthetic GreenLog-style demo records
test/logic-check.mjs    Plain-Node logic assertions (20)
test/manifest-check.py  Manifest/rovo:mcp structure assertions vs Forge docs
SKILL.md                Usage rules for third-party agents calling the tools
PRIVACY-SUPPORT.md      Privacy/support/testing text for sharing + submission
VERIFY.md               What was verified, what failed, what is unverified
```
