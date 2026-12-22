// LabMemory for Jira — Forge resolver functions (backend).
//
// Feasibility skeleton: not deployed, not tested against a live Jira site.
// Storage: Forge key-value storage via @forge/kvs (the current Forge
// storage API; @forge/api 8.x no longer exports the legacy `storage`
// object — verified against the installed 8.6.1 type definitions).
// All records live under one key as a JSON array — deliberately simple
// for a skeleton. The storage:app manifest scope covers KVS access.
// Known limit of that choice: concurrent writes are read-modify-write on
// the whole array, so two simultaneous addMemory calls could race. A real
// version should move to per-record keys or Forge SQL/KVS entities.
//
// No LLM calls anywhere in this app. The dead-end guard is token-overlap
// scoring in src/logic.js (pure functions, unit-tested in
// test/logic-check.mjs), so it costs nothing per call and its behaviour
// is fully inspectable.

// @forge/resolver ships CommonJS with a default export. The Forge
// bundler resolves `import Resolver from '@forge/resolver'` directly;
// the `.default ??` fallback keeps the same code loadable under plain
// Node ESM (used by the local checks in VERIFY.md).
import ResolverModule from '@forge/resolver';
const Resolver = ResolverModule.default ?? ResolverModule;
import apiModule, { route } from '@forge/api';
import kvsModule from '@forge/kvs';
const api = apiModule.default ?? apiModule;
const kvs = kvsModule.default ?? kvsModule;
import {
  DEAD_END_OVERLAP_THRESHOLD,
  buildHandoverMemo,
  findAffected,
  findDeadEndWarnings,
  relevanceScore,
  searchMemories,
  summarizeRecordForTool,
  tokenize,
} from './logic.js';

const resolver = new Resolver();

const RECORDS_KEY = 'labmemory-records-v1';
const MAX_RECORDS_RETURNED = 20;

// Mirrors seed/demo-data.json. The resolver lazy-seeds storage with these
// synthetic records on first read so a fresh install shows the demo flow
// (current fact 90s/1.03, superseded fact 60s/0.98, one dead end) without
// a separate seeding step. Keep in sync with seed/demo-data.json.
const SEED_RECORDS = [
  {
    id: 'fact-poll-current',
    kind: 'fact',
    title: 'GreenLog sensor poll interval and calibration factor',
    body: 'Current agreed settings for the GreenLog sensor fleet: poll every 90 seconds, apply calibration factor 1.03 to raw readings before aggregation.',
    value: '90s / 1.03',
    status: 'current',
    supersedes: 'fact-poll-old',
    supersededBy: null,
    references: [],
    issueKeys: ['GREEN-12'],
    tags: ['polling', 'calibration', 'sensor', 'interval'],
    createdAt: '2026-12-10T09:00:00.000Z',
    createdBy: 'demo',
  },
  {
    id: 'fact-poll-old',
    kind: 'fact',
    title: 'GreenLog sensor poll interval and calibration factor (old)',
    body: 'Superseded settings: poll every 60 seconds, calibration factor 0.98. Replaced after the December drift check showed systematic under-reading.',
    value: '60s / 0.98',
    status: 'superseded',
    supersedes: null,
    supersededBy: 'fact-poll-current',
    references: [],
    issueKeys: ['GREEN-12', 'GREEN-7'],
    tags: ['polling', 'calibration', 'sensor', 'interval'],
    createdAt: '2026-11-02T09:00:00.000Z',
    createdBy: 'demo',
  },
  {
    id: 'deadend-daily-mean-fill',
    kind: 'dead-end',
    title: 'Daily-mean fill for missing sensor readings',
    body: 'Do not retry: filling missing sensor readings with the daily mean smoothed real spikes, hid two genuine overheating events, and produced false-negative alerts. Gaps must stay visible as gaps; use explicit gap flags instead.',
    value: null,
    status: 'active',
    supersedes: null,
    supersededBy: null,
    references: [],
    issueKeys: ['GREEN-21'],
    tags: ['missing-data', 'fill', 'daily-mean', 'imputation', 'gaps'],
    createdAt: '2026-11-20T09:00:00.000Z',
    createdBy: 'demo',
  },
  {
    id: 'note-q3-estimate-old-value',
    kind: 'note',
    title: 'Q3 energy estimate computed with the old 60s / 0.98 settings',
    body: 'The Q3 energy estimate in GREEN-7 was computed using poll interval 60s and calibration factor 0.98. If those settings are superseded, this estimate must be recomputed before it is quoted again.',
    value: null,
    status: 'active',
    supersedes: null,
    supersededBy: null,
    references: ['fact-poll-old'],
    issueKeys: ['GREEN-7'],
    tags: ['estimate', 'energy', 'report'],
    createdAt: '2026-11-25T09:00:00.000Z',
    createdBy: 'demo',
  },
  {
    id: 'decision-gap-flags',
    kind: 'decision',
    title: 'Missing readings stay as explicit gaps',
    body: 'Decided after the daily-mean fill dead end: pipelines emit an explicit gap flag for missing readings and charts render gaps as breaks, never as interpolated or averaged values.',
    value: null,
    status: 'active',
    supersedes: null,
    supersededBy: null,
    references: ['deadend-daily-mean-fill'],
    issueKeys: ['GREEN-21', 'GREEN-12'],
    tags: ['missing-data', 'gaps', 'pipeline', 'charts'],
    createdAt: '2026-11-27T09:00:00.000Z',
    createdBy: 'demo',
  },
];

async function loadRecords() {
  const existing = await kvs.get(RECORDS_KEY);
  if (Array.isArray(existing) && existing.length > 0) return existing;
  await kvs.set(RECORDS_KEY, SEED_RECORDS);
  return [...SEED_RECORDS];
}

async function saveRecords(records) {
  await kvs.set(RECORDS_KEY, records);
}

function issueKeyFromContext(req) {
  return req?.context?.extension?.issue?.key || null;
}

function accountIdFromContext(req) {
  return req?.context?.accountId || 'unknown';
}

// Best-effort read of the issue summary for relevance ranking. This is the
// only Jira REST call in the app and the sole reason for read:jira-work.
// Any failure (permissions, issue deleted, API shape change) degrades to
// issue-key matching only instead of failing the whole panel.
async function fetchIssueSummary(issueKey) {
  if (!issueKey) return null;
  try {
    const response = await api
      .asApp()
      .requestJira(route`/rest/api/3/issue/${issueKey}?fields=summary`);
    if (!response.ok) return null;
    const data = await response.json();
    return data?.fields?.summary || null;
  } catch (err) {
    console.log(`fetchIssueSummary failed for ${issueKey}: ${err.message}`);
    return null;
  }
}

// getMemories({ query? }) -> memories relevant to the current issue,
// ranked by issue-key match + token overlap with the issue summary/query.
resolver.define('getMemories', async (req) => {
  const issueKey = issueKeyFromContext(req);
  const query = req.payload?.query || '';
  const records = await loadRecords();
  const summary = await fetchIssueSummary(issueKey);
  const contextTokens = tokenize(`${summary || ''} ${query} ${issueKey || ''}`);

  const ranked = records
    .map((record) => ({
      ...record,
      relevance: relevanceScore(record, issueKey, contextTokens),
    }))
    .sort((a, b) => b.relevance - a.relevance)
    .slice(0, MAX_RECORDS_RETURNED);

  return { issueKey, issueSummary: summary, total: records.length, records: ranked };
});

// Shared record creation for the panel resolver and the Rovo MCP
// record-team-memory tool, so both paths validate identically.
function buildRecord({ kind, title, body, value, tags }, issueKey, createdBy) {
  const allowedKinds = ['fact', 'dead-end', 'decision', 'note'];
  if (!allowedKinds.includes(kind)) {
    throw new Error(`kind must be one of: ${allowedKinds.join(', ')}`);
  }
  if (!title || !String(title).trim()) throw new Error('title is required');
  if (!body || !String(body).trim()) throw new Error('body is required');
  return {
    id: `rec-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    kind,
    title: String(title).trim(),
    body: String(body).trim(),
    value: value ? String(value).trim() : null,
    status: kind === 'fact' ? 'current' : 'active',
    supersedes: null,
    supersededBy: null,
    references: [],
    issueKeys: issueKey ? [issueKey] : [],
    tags: Array.isArray(tags) ? tags.map((t) => String(t).trim()).filter(Boolean) : [],
    createdAt: new Date().toISOString(),
    createdBy: createdBy || 'unknown',
  };
}

// addMemory({ kind, title, body, value?, tags? }) -> the stored record.
// kind: 'fact' | 'dead-end' | 'decision' | 'note'. The current issue key
// is attached automatically from the panel context.
resolver.define('addMemory', async (req) => {
  const record = buildRecord(
    req.payload || {},
    issueKeyFromContext(req),
    accountIdFromContext(req),
  );

  const records = await loadRecords();
  records.push(record);
  await saveRecords(records);
  return { record };
});

// checkDeadEnd({ proposal, threshold? }) -> warnings when a proposed
// approach token-matches a recorded dead end (or a superseded fact value).
// Pure token overlap, no LLM: it can miss paraphrases and can false-alarm
// on shared vocabulary. It is a guard rail, not a verdict.
resolver.define('checkDeadEnd', async (req) => {
  const proposal = req.payload?.proposal || '';
  const threshold =
    typeof req.payload?.threshold === 'number'
      ? req.payload.threshold
      : DEAD_END_OVERLAP_THRESHOLD;
  if (!String(proposal).trim()) throw new Error('proposal is required');

  const records = await loadRecords();
  const warnings = findDeadEndWarnings(records, proposal, threshold);
  return { proposal, threshold, warningCount: warnings.length, warnings };
});

// supersedeFact({ factId, newValue, newTitle?, reason? }) -> marks the old
// fact superseded, stores the new current fact, and performs correction
// propagation: it lists every other record that referenced the old fact
// or mentions the old value, plus the Jira issues those records touch.
// It only lists them — it never edits Jira issues (no write scope).
resolver.define('supersedeFact', async (req) => {
  const { factId, newValue, newTitle, reason } = req.payload || {};
  if (!factId) throw new Error('factId is required');
  if (!newValue || !String(newValue).trim()) throw new Error('newValue is required');

  const records = await loadRecords();
  const old = records.find((r) => r.id === factId);
  if (!old) throw new Error(`No record with id ${factId}`);
  if (old.kind !== 'fact') throw new Error(`Record ${factId} is a ${old.kind}, not a fact`);
  if (old.status === 'superseded') {
    throw new Error(`Fact ${factId} is already superseded by ${old.supersededBy}`);
  }

  const issueKey = issueKeyFromContext(req);
  const replacement = {
    id: `rec-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    kind: 'fact',
    title: newTitle ? String(newTitle).trim() : old.title,
    body: reason
      ? String(reason).trim()
      : `Supersedes "${old.title}" (${old.value}).`,
    value: String(newValue).trim(),
    status: 'current',
    supersedes: old.id,
    supersededBy: null,
    references: [old.id],
    issueKeys: [...new Set([...(old.issueKeys || []), ...(issueKey ? [issueKey] : [])])],
    tags: [...(old.tags || [])],
    createdAt: new Date().toISOString(),
    createdBy: accountIdFromContext(req),
  };

  old.status = 'superseded';
  old.supersededBy = replacement.id;
  records.push(replacement);
  await saveRecords(records);

  const { affectedRecords, affectedIssues } = findAffected(records, old, replacement.id);

  return {
    superseded: old,
    replacement,
    affectedRecords,
    affectedIssues,
    note: 'Affected records/issues are listed for human follow-up. This app does not modify Jira issues.',
  };
});

// getHandover() -> a plain-text handover memo generated from stored
// records: current facts, dead ends not to retry, recent decisions/notes,
// and superseded values that must no longer be quoted.
resolver.define('getHandover', async (req) => {
  const issueKey = issueKeyFromContext(req);
  const records = await loadRecords();
  const scoped = issueKey
    ? records.filter(
        (r) => (r.issueKeys || []).includes(issueKey) || (r.issueKeys || []).length === 0,
      )
    : records;
  const pool = scoped.length > 0 ? scoped : records;

  const generatedAt = new Date().toISOString();
  const { memo, counts } = buildHandoverMemo(pool, issueKey, generatedAt);
  return { issueKey, generatedAt, counts, memo };
});

// ---------------------------------------------------------------------------
// Rovo MCP tools (action modules exposed via rovo:mcp in manifest.yml).
//
// Codegeist's "Best app with Atlassian MCP" bonus requires a Forge app
// that exposes tools via the Atlassian MCP server using the rovo:mcp
// module — i.e. action modules listed as tools, not a self-hosted MCP
// server. Each handler below is a plain Forge function taking
// (payload, context): payload carries the action inputs plus an optional
// payload.context with Atlassian app identifiers; context carries the
// invoking user's accountId. Return values go back to the agent and must
// stay under the 1 MB action response cap, so tools return compact
// summaries (summarizeRecordForTool), never the whole store.
//
// Inputs come from an LLM and can be hallucinated, so handlers validate
// everything and never use input values for authorization decisions.
// Tool runtime behaviour (Rovo Studio invocation, MCP endpoint) is
// unverified until deployed on a site with Rovo activated — see VERIFY.md.

function toolIssueKey(payload) {
  const fromInput = payload?.issueKey;
  if (typeof fromInput === 'string' && /^[A-Z][A-Z0-9]*-\d+$/.test(fromInput.trim())) {
    return fromInput.trim();
  }
  const fromContext = payload?.context?.jira?.issueKey;
  if (typeof fromContext === 'string' && /^[A-Z][A-Z0-9]*-\d+$/.test(fromContext)) {
    return fromContext;
  }
  return null;
}

// Tool: search-team-memory — what has this team already decided/tried?
export async function searchTeamMemory(payload) {
  const query = String(payload?.query || '').trim();
  if (!query) throw new Error('query is required');
  const issueKey = toolIssueKey(payload);
  const records = await loadRecords();
  const matches = searchMemories(records, query, issueKey, 5);
  return {
    query,
    issueKey,
    matchCount: matches.length,
    memories: matches.map(summarizeRecordForTool),
    note: 'Current facts may be quoted. Records with status "superseded" must not be quoted; dead ends must not be retried.',
  };
}

// Tool: check-dead-end — warn before an agent proposes a known dead end.
export async function checkDeadEndTool(payload) {
  const proposal = String(payload?.proposal || '').trim();
  if (!proposal) throw new Error('proposal is required');
  const records = await loadRecords();
  const warnings = findDeadEndWarnings(records, proposal);
  return {
    proposal,
    warningCount: warnings.length,
    warnings,
    verdict:
      warnings.length > 0
        ? 'Do not proceed as proposed. Read the warning(s), then either change the approach or explain to the user why the recorded dead end does not apply.'
        : 'No recorded dead end or superseded value resembles this proposal. This is a lexical check only; it can miss paraphrases.',
  };
}

// Tool: get-handover-memo — the shared context brief for a fresh agent.
export async function getHandoverMemoTool(payload) {
  const issueKey = toolIssueKey(payload);
  const records = await loadRecords();
  const scoped = issueKey
    ? records.filter(
        (r) => (r.issueKeys || []).includes(issueKey) || (r.issueKeys || []).length === 0,
      )
    : records;
  const pool = scoped.length > 0 ? scoped : records;
  const generatedAt = new Date().toISOString();
  const { memo, counts } = buildHandoverMemo(pool, issueKey, generatedAt);
  return { issueKey, generatedAt, counts, memo };
}

// Tool: record-team-memory — write a decision/fact/dead end back so the
// next agent (or teammate) inherits it without anyone copying it across.
export async function recordTeamMemory(payload, context) {
  const record = buildRecord(
    payload || {},
    toolIssueKey(payload),
    context?.accountId || 'unknown',
  );
  const records = await loadRecords();
  records.push(record);
  await saveRecords(records);
  return {
    recorded: summarizeRecordForTool(record),
    note: 'Stored in LabMemory. Future searches and handover memos on this site will include it.',
  };
}

export const handler = resolver.getDefinitions();
