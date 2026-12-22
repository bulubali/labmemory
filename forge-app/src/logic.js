// LabMemory pure logic — no Forge imports, so this file can be unit
// tested with plain Node (see test/logic-check.mjs). src/index.js wires
// these functions to Forge storage and the Jira REST API.
//
// The dead-end guard is token-overlap scoring only: no LLM, no network,
// no per-call cost. It can miss paraphrases and can false-alarm on
// shared vocabulary; it is a guard rail, not a verdict.

export const DEAD_END_OVERLAP_THRESHOLD = 0.3;
export const DEAD_END_MIN_MATCHED_TOKENS = 2;

export const STOPWORDS = new Set([
  'the', 'a', 'an', 'and', 'or', 'of', 'to', 'in', 'on', 'for', 'with',
  'we', 'our', 'this', 'that', 'it', 'is', 'are', 'be', 'use', 'using',
  'used', 'should', 'will', 'can', 'into', 'from', 'by', 'as', 'at',
]);

export function tokenize(text) {
  if (!text) return new Set();
  const tokens = String(text)
    .toLowerCase()
    .split(/[^a-z0-9.]+/)
    .map((t) => t.replace(/^\.+|\.+$/g, ''))
    .filter((t) => t.length >= 2 && !STOPWORDS.has(t));
  return new Set(tokens);
}

// Overlap coefficient |A∩B| / min(|A|,|B|): sensitive enough for a
// warning guard when a short proposal matches part of a longer record.
// Jaccard is reported alongside so callers can show both numbers.
export function overlapScore(aTokens, bTokens) {
  if (aTokens.size === 0 || bTokens.size === 0) {
    return { overlap: 0, jaccard: 0, matchedTokens: [] };
  }
  const matchedTokens = [...aTokens].filter((t) => bTokens.has(t));
  const overlap = matchedTokens.length / Math.min(aTokens.size, bTokens.size);
  const union = new Set([...aTokens, ...bTokens]).size;
  const jaccard = matchedTokens.length / union;
  return { overlap, jaccard, matchedTokens };
}

export function recordText(record) {
  return [
    record.title,
    record.body,
    record.value || '',
    ...(record.tags || []),
  ].join(' ');
}

// Warnings for a proposed approach: one entry per active dead end or
// superseded fact whose token overlap with the proposal clears the
// threshold with at least DEAD_END_MIN_MATCHED_TOKENS matched tokens.
export function findDeadEndWarnings(records, proposal, threshold = DEAD_END_OVERLAP_THRESHOLD) {
  const proposalTokens = tokenize(proposal);
  const warnings = [];
  for (const record of records) {
    const isDeadEnd = record.kind === 'dead-end' && record.status === 'active';
    const isSupersededFact = record.kind === 'fact' && record.status === 'superseded';
    if (!isDeadEnd && !isSupersededFact) continue;

    const { overlap, jaccard, matchedTokens } = overlapScore(
      proposalTokens,
      tokenize(recordText(record)),
    );
    if (overlap >= threshold && matchedTokens.length >= DEAD_END_MIN_MATCHED_TOKENS) {
      warnings.push({
        recordId: record.id,
        kind: isDeadEnd ? 'dead-end' : 'superseded-fact',
        title: record.title,
        value: record.value,
        overlap: Number(overlap.toFixed(3)),
        jaccard: Number(jaccard.toFixed(3)),
        matchedTokens,
        message: isDeadEnd
          ? `This proposal resembles a recorded dead end: "${record.title}". ${record.body}`
          : `This proposal resembles a superseded fact (${record.value}): "${record.title}". Check the current value before proceeding.`,
      });
    }
  }
  warnings.sort((a, b) => b.overlap - a.overlap);
  return warnings;
}

// Correction propagation: records (other than the old fact and its
// replacement) that referenced the old fact or mention its old value,
// plus every Jira issue those records and the old fact touch.
export function findAffected(records, oldFact, replacementId) {
  const oldValueTokens = tokenize(oldFact.value || '');
  const affectedRecords = records.filter((r) => {
    if (r.id === oldFact.id || r.id === replacementId) return false;
    if ((r.references || []).includes(oldFact.id)) return true;
    if (oldFact.value && recordText(r).includes(oldFact.value)) return true;
    if (oldValueTokens.size > 0) {
      const { matchedTokens } = overlapScore(oldValueTokens, tokenize(recordText(r)));
      if (matchedTokens.length >= Math.min(2, oldValueTokens.size)) return true;
    }
    return false;
  });
  const affectedIssues = [
    ...new Set([
      ...(oldFact.issueKeys || []),
      ...affectedRecords.flatMap((r) => r.issueKeys || []),
    ]),
  ];
  return { affectedRecords, affectedIssues };
}

export function relevanceScore(record, issueKey, contextTokens) {
  let score = 0;
  if (issueKey && (record.issueKeys || []).includes(issueKey)) score += 3;
  const { matchedTokens } = overlapScore(contextTokens, tokenize(recordText(record)));
  score += matchedTokens.length;
  if (record.status === 'current') score += 1;
  if (record.kind === 'dead-end' && record.status === 'active') score += 1;
  return score;
}

// Ranked memory search shared by the issue panel and the Rovo MCP tools.
// Returns at most `limit` records, best first. A record must actually
// match (query token overlap or the given issue key) to be returned —
// the current/dead-end status bonus in relevanceScore only orders
// matches, it never creates one, so unrelated queries return nothing.
export function searchMemories(records, query, issueKey, limit = 5) {
  const contextTokens = tokenize(`${query || ''} ${issueKey || ''}`);
  return records
    .map((record) => {
      const { matchedTokens } = overlapScore(contextTokens, tokenize(recordText(record)));
      const issueMatch = Boolean(issueKey && (record.issueKeys || []).includes(issueKey));
      return {
        record,
        matched: matchedTokens.length > 0 || issueMatch,
        relevance: relevanceScore(record, issueKey || null, contextTokens),
      };
    })
    .filter((entry) => entry.matched)
    .sort((a, b) => b.relevance - a.relevance)
    .slice(0, limit)
    .map((entry) => ({ ...entry.record, relevance: entry.relevance }));
}

// Compact record shape returned to Rovo agents / MCP clients. Keeps tool
// responses small (action responses are capped at 1 MB) and drops storage
// bookkeeping an agent does not need.
export function summarizeRecordForTool(record) {
  return {
    id: record.id,
    kind: record.kind,
    title: record.title,
    body: record.body,
    value: record.value || null,
    status: record.status,
    issueKeys: record.issueKeys || [],
    tags: record.tags || [],
    relevance: record.relevance ?? null,
  };
}

// Plain-text handover memo from a pool of records.
export function buildHandoverMemo(pool, issueKey, generatedAtIso) {
  const currentFacts = pool.filter((r) => r.kind === 'fact' && r.status === 'current');
  const supersededFacts = pool.filter((r) => r.kind === 'fact' && r.status === 'superseded');
  const deadEnds = pool.filter((r) => r.kind === 'dead-end' && r.status === 'active');
  const decisions = pool.filter((r) => r.kind === 'decision');
  const notes = pool.filter((r) => r.kind === 'note');

  const lines = [];
  lines.push(`LabMemory handover memo${issueKey ? ` — ${issueKey}` : ''}`);
  lines.push(`Generated ${generatedAtIso} from ${pool.length} stored record(s).`);
  lines.push('');
  lines.push('Current facts (quote these):');
  if (currentFacts.length === 0) lines.push('- (none recorded)');
  for (const f of currentFacts) {
    lines.push(`- ${f.title}: ${f.value || '(no value)'} — ${f.body}`);
  }
  lines.push('');
  lines.push('Dead ends (do not retry):');
  if (deadEnds.length === 0) lines.push('- (none recorded)');
  for (const d of deadEnds) lines.push(`- ${d.title} — ${d.body}`);
  lines.push('');
  lines.push('Decisions:');
  if (decisions.length === 0) lines.push('- (none recorded)');
  for (const d of decisions) lines.push(`- ${d.title} — ${d.body}`);
  lines.push('');
  lines.push('Notes:');
  if (notes.length === 0) lines.push('- (none recorded)');
  for (const n of notes) lines.push(`- ${n.title} — ${n.body}`);
  lines.push('');
  lines.push('Superseded values (do NOT quote; recompute anything derived from them):');
  if (supersededFacts.length === 0) lines.push('- (none)');
  for (const f of supersededFacts) {
    lines.push(`- ${f.title}: ${f.value} (superseded by ${f.supersededBy})`);
  }

  return {
    memo: lines.join('\n'),
    counts: {
      currentFacts: currentFacts.length,
      deadEnds: deadEnds.length,
      decisions: decisions.length,
      notes: notes.length,
      supersededFacts: supersededFacts.length,
    },
  };
}
