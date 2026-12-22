# VERIFY.md — what was actually checked for this skeleton

Date: 2026-12-21 (Asia/Shanghai). Environment: Node v24.22.1,
npm 10.9.4, Linux sandbox. **No Atlassian account was used, nothing
was logged into, registered, deployed, or installed.** Every claim
below is from a command run in this session; failures are recorded
as failures.

## 1. Dependency versions (npm registry, live)

`npm view` on 2026-12-21 returned these `latest` versions, and
`package.json` pins the same majors:

| Package | Registry latest | Pinned |
|---|---|---|
| `@forge/react` | 12.6.2 | `^12.6.2` |
| `@forge/resolver` | 2.0.2 | `^2.0.2` |
| `@forge/api` | 8.6.1 | `^8.6.1` |
| `@forge/bridge` | 7.5.1 | `^7.5.1` |
| `@forge/kvs` | 2.1.5 | `^2.1.5` |
| `@forge/cli` (dev) | 16.2.0 | `^16.2.0` |
| `react` | (via @forge/react deps ^18.2.0) | `^18.2.0` |

`npm install` **succeeded** (exit 0): 1107 packages, plus 1 more for
`@forge/kvs`. Non-fatal peer warnings only (`react-scrolllock` wants
react ^16 via an Atlaskit transitive dep; react 18.3.1 installed).
`forge --version` → `16.2.0`. `package-lock.json` is kept;
`node_modules/` was deleted after verification to keep the deliverable
clean — reinstall with `npm install`.

## 2. Syntax checks — PASS

- `node --check src/index.js` → OK (also OK after the @forge/kvs and
  CJS-interop changes below).
- `node --check src/logic.js` → OK.
- `node --check test/logic-check.mjs` → OK.
- `package.json` and `seed/demo-data.json` parse as JSON → OK.
- JSX: `esbuild src/frontend/index.jsx --loader:.jsx=jsx` (esbuild
  0.25.0 via npx) → transformed cleanly (8.5 kb output). This validates
  JSX/JS **syntax only**; esbuild transform does not resolve imports.

## 3. API surface checks against installed packages — PASS (with one correction)

Grepped the installed `.d.ts` files so imports match the pinned
versions, not memory:

- `@forge/react` 12.6.2 exports `Button, Heading, Label, Lozenge,
  Stack, Text, Textfield` (in `out/components/ui-kit-components.d.ts`)
  and `useProductContext` (`out/hooks/useProductContext.d.ts`) — every
  component/hook the frontend imports exists.
- `@forge/bridge` 7.5.1 exports `invoke`.
- `@forge/api` 8.6.1 exports `route` and `requestJira`/`asApp`.
- `@forge/resolver` 2.0.2 default-exports class `Resolver` with
  `define()` and `getDefinitions()`.
- **Correction found by checking:** `@forge/api` 8.6.1 does **not**
  export the legacy `storage` object (no match in its type
  definitions). The current Forge storage API is `@forge/kvs`
  (`kvs.get`/`kvs.set`, verified in `out/interfaces/kvs.d.ts`).
  The skeleton was switched to `@forge/kvs`; `storage:app` remains
  the manifest scope for KVS.
- CJS/ESM interop: plain-Node ESM load initially failed with
  `Resolver is not a constructor` (CJS default-export interop). The
  Forge bundler handles the plain default import, but
  `src/index.js` now uses a `Module.default ?? Module` fallback for
  `@forge/resolver`, `@forge/api`, and `@forge/kvs` so the same code
  also loads under plain Node (used by check 5).

Resolver names defined in `src/index.js` and invoked in
`src/frontend/index.jsx` match exactly: `getMemories`, `addMemory`,
`checkDeadEnd`, `supersedeFact`, `getHandover` (grep-verified both
sides).

## 4. Logic tests — PASS (14/14)

`node test/logic-check.mjs` (plain Node, no Forge runtime) — all 14
assertions passed, exit 0:

- Seed sanity: current fact `90s / 1.03`, superseded `60s / 0.98`,
  exactly one dead end (daily-mean fill).
- Dead-end guard warns on “Fill missing sensor readings with the
  daily mean so charts have no gaps” → overlap **0.636**, jaccard
  0.194, matched tokens `[fill, missing, sensor, readings, daily,
  mean, gaps]`.
- Dead-end guard warns on a proposal reusing the superseded
  `60s / 0.98` value (kind `superseded-fact`).
- Dead-end guard stays quiet on an unrelated proposal (dark-mode
  toggle).
- Correction propagation for `fact-poll-old` lists
  `note-q3-estimate-old-value`, excludes the superseded fact itself,
  and lists issue `GREEN-7`.
- Handover memo quotes `90s / 1.03`, lists the daily-mean dead end,
  flags `60s / 0.98` under “do NOT quote”; counts sane.
- Tokenizer drops stopwords, keeps `90s` and `1.03`.

A Node warning about module type (`MODULE_TYPELESS_PACKAGE_JSON`)
appears because `package.json` has no `"type": "module"` (Forge
templates rely on the bundler); it does not affect the checks.

## 5. Backend module load — PARTIAL (stops exactly at the Forge runtime)

Under plain Node, `src/index.js` loads and `handler` is a function.
Invoking `handler({call:{functionKey:'checkDeadEnd', …}})` dispatches
into the resolver and fails at the first storage call with:

```
global.__forge_fetch__ is not a function
```

That is the Forge runtime's internal fetch bridge, absent outside
Forge. So: module wiring and resolver dispatch are verified up to the
storage boundary; **storage behaviour itself is unverified** and can
only be verified deployed (or with a mocked Forge runtime, which was
deliberately not faked here).

## 6. Manifest structure — PASS (local checks)

Parsed `manifest.yml` with PyYAML; 10/10 assertions passed: valid
YAML; `jira:issuePanel` module (`labmemory-issue-panel`,
`render: native`, resolver `resolver`); function handler
`index.handler`; resource `main` → `src/frontend/index.jsx` (file
exists); `src/index.js` exists; runtime `nodejs24.x`; `app.id`
absent (pre-register, by design); scopes exactly
`[read:jira-work, storage:app]`; no `permissions.external`.

## 7. `forge lint` — COULD NOT PASS WITHOUT LOGIN (recorded, not faked)

Four attempts, in order:

1. `forge lint` (default HOME) → `EPERM: operation not permitted,
   chown '…/.config/@forge/cli-nodejs/config.json.tmp-…'` — sandbox
   filesystem quirk, exit 1.
2. Isolated `HOME=/tmp/forge-home` → first-run analytics consent
   prompt: `Prompts can not be meaningfully rendered in non-TTY
   environments`, exit 1.
3. `FORGE_DISABLE_ANALYTICS=1` (found in the CLI's own
   `cached-config-service.js`) → lint ran and reported:
   `Invalid app details in the manifest.yml file. Register your app
   by running forge register.` — expected: the shipped manifest has
   no `app.id` because registration is XU's account step.
4. Throwaway copy in `/tmp` with a placeholder UUID `app.id` (never
   shipped) → lint passed the id check and stopped at:
   `[NOT_LOGGED_IN] Not logged in. Run forge login, or set the
   FORGE_EMAIL and FORGE_API_TOKEN environment variables…`

**Conclusion: `forge lint` in @forge/cli 16.2.0 requires an
Atlassian login. No login was performed (task boundary), so there is
no lint pass to claim.** Whether lint would accept the manifest's
modules/scopes beyond the id and login gates is **unverified**.

## 8. Unverified — needs XU's account / a live Jira site

- `forge register` (app.id generation), `forge deploy`,
  `forge install`, and the install link/flow.
- `forge lint` full pass (blocked at login, §7).
- Issue panel rendering in Jira; UI Kit component prop behaviour at
  runtime (e.g. `Textfield` onChange event shape — the frontend
  accepts both an event and a raw string defensively, but neither
  path has run in Jira).
- Panel/resolver context shape (`context.extension.issue.key`) and
  `req.payload`/`req.context.accountId` at runtime.
- KVS persistence, seeding-on-first-read, and read-modify-write
  behaviour under real concurrency.
- `requestJira` summary fetch (response shape, `asApp` permissions)
  and install-time consent for `read:jira-work` + `storage:app`.
- “Runs on Atlassian” eligibility and any Codegeist submission
  requirements (listing, demo video, etc.).

## 9. Reproduce the local checks

```bash
cd forge-app
npm install
npm run test:logic
npm run check:syntax
npx esbuild src/frontend/index.jsx --loader:.jsx=jsx --outfile=/tmp/out.js
FORGE_DISABLE_ANALYTICS=1 npx forge lint   # stops at register/login — see §7
```

## 10. Rovo MCP tools — added 2026-12-21 evening (local checks only)

Why: Codegeist's official rules define the "Best app with Atlassian
MCP" bonus as a Forge app that exposes tools via the Atlassian MCP
server **using the `rovo:mcp` module** (rules §4, read 2026-12-21) —
not a self-hosted MCP server. The skeleton therefore gained a
`rovo:mcp` module with four `action` tools (`search-team-memory`,
`check-dead-end`, `get-handover-memo`, `record-team-memory`) backed by
new exported handlers in `src/index.js`, plus `app.rovo` metadata
(required for `rovo:mcp` apps; enforced from 2027-01-05, inside the
Codegeist judging window, so included now).

Verified locally 2026-12-21 (commands run, exit 0):

- `node test/logic-check.mjs` — **20/20 pass** (14 original + 6 new:
  tool search ranking/limit/noise-free unrelated query/issue-key hit,
  tool summary shape, response size far under the 1 MB action cap).
  One new assertion initially failed (status bonus made unrelated
  queries return records); `searchMemories` now requires a real token
  or issue-key match, and the rerun passes.
- `python3 test/manifest-check.py` — all assertions pass: one
  `rovo:mcp` module (name ≤30 chars, 4 tools), every tool is a declared
  action with valid `actionVerb` (GET/CREATE), input types, and a
  handler export present in `src/index.js`; `app.rovo` within limits
  (tag `labmem` 6 chars, description 62 chars, keywords 28 chars);
  scopes unchanged (`read:jira-work`, `storage:app`); no external
  egress. Structure checked against the Rovo MCP / Action / manifest
  reference docs read the same evening.
- Backend load under plain Node (deps reinstalled, then removed):
  `handler`, `searchTeamMemory`, `checkDeadEndTool`,
  `getHandoverMemoTool`, `recordTeamMemory` all export as functions;
  `checkDeadEndTool` dispatches and stops at the same Forge storage
  boundary as the resolver (`global.__forge_fetch__ is not a
  function`); empty-query validation rejects before storage.
- `forge lint` was not re-run to a conclusion this evening (the CLI
  fetch was blocked in the sandbox after `node_modules` cleanup);
  §7's finding stands — lint needs an Atlassian login.

Unverified — needs XU's account / a Rovo-enabled site:

- Tool invocation from Rovo Studio or an external MCP client,
  including payload/context shapes at runtime and the
  `https://mcp.atlassian.com/forge/<appId>` endpoint.
- Whether the free developer site has Rovo activated by default, and
  the admin step to expose tools to external MCP clients.
- `forge lint` acceptance of the new modules beyond the login gate.
- Judges' install flow via the production installation link
  (`forge deploy -e production` → Distribution → Sharing).
