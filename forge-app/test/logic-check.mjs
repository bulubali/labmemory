// Local logic check for LabMemory's pure functions (src/logic.js).
// Runs with plain Node — no Forge runtime, no Jira site, no network.
// Usage: node test/logic-check.mjs   (exit 0 = all assertions passed)
//
// This verifies the token-overlap dead-end guard, correction-propagation
// matching, and handover memo generation against the synthetic seed data.
// It does NOT verify Forge storage, the Jira REST call, or UI rendering;
// those need a deployed app on a real Jira site (see VERIFY.md).

import { readFileSync } from 'node:fs';
import {
  buildHandoverMemo,
  findAffected,
  findDeadEndWarnings,
  searchMemories,
  summarizeRecordForTool,
  tokenize,
} from '../src/logic.js';

const seed = JSON.parse(
  readFileSync(new URL('../seed/demo-data.json', import.meta.url), 'utf8'),
);
const records = seed.records;

let failures = 0;
function check(name, condition, detail = '') {
  if (condition) {
    console.log(`PASS  ${name}`);
  } else {
    failures += 1;
    console.log(`FAIL  ${name}${detail ? ` — ${detail}` : ''}`);
  }
}

// 1. Seed sanity: current fact 90s/1.03, superseded 60s/0.98, one dead end.
const current = records.find((r) => r.id === 'fact-poll-current');
const old = records.find((r) => r.id === 'fact-poll-old');
check('seed has current fact 90s / 1.03', current?.value === '90s / 1.03' && current?.status === 'current');
check('seed has superseded fact 60s / 0.98', old?.value === '60s / 0.98' && old?.status === 'superseded');
check(
  'seed has exactly one dead end (daily-mean fill)',
  records.filter((r) => r.kind === 'dead-end').length === 1 &&
    records.some((r) => r.id === 'deadend-daily-mean-fill'),
);

// 2. Dead-end guard fires on a daily-mean-fill proposal.
const deadEndWarnings = findDeadEndWarnings(
  records,
  'Fill missing sensor readings with the daily mean so charts have no gaps',
);
check(
  'dead-end guard warns on daily-mean fill proposal',
  deadEndWarnings.some((w) => w.recordId === 'deadend-daily-mean-fill'),
  `warnings=${JSON.stringify(deadEndWarnings.map((w) => w.recordId))}`,
);
const deadEndWarning = deadEndWarnings.find((w) => w.recordId === 'deadend-daily-mean-fill');
console.log(
  `      daily-mean warning: overlap=${deadEndWarning?.overlap} jaccard=${deadEndWarning?.jaccard} matched=[${deadEndWarning?.matchedTokens.join(', ')}]`,
);

// 3. Dead-end guard fires on a proposal reusing the superseded value.
const supersededWarnings = findDeadEndWarnings(
  records,
  'Go back to polling every 60 seconds with calibration factor 0.98',
);
check(
  'dead-end guard warns on superseded 60s/0.98 proposal',
  supersededWarnings.some((w) => w.recordId === 'fact-poll-old' && w.kind === 'superseded-fact'),
  `warnings=${JSON.stringify(supersededWarnings.map((w) => w.recordId))}`,
);

// 4. Dead-end guard stays quiet on an unrelated proposal.
const unrelatedWarnings = findDeadEndWarnings(
  records,
  'Add a dark-mode toggle to the settings page and rename the export button',
);
check(
  'dead-end guard quiet on unrelated proposal',
  unrelatedWarnings.length === 0,
  `warnings=${JSON.stringify(unrelatedWarnings.map((w) => w.recordId))}`,
);

// 5. Correction propagation: superseding fact-poll-old must surface the
//    Q3 estimate note (it references the old fact and mentions 60s/0.98)
//    and issue GREEN-7, and must not list the old fact or replacement.
const { affectedRecords, affectedIssues } = findAffected(records, old, 'replacement-test-id');
check(
  'correction propagation lists the Q3 estimate note',
  affectedRecords.some((r) => r.id === 'note-q3-estimate-old-value'),
  `affected=${JSON.stringify(affectedRecords.map((r) => r.id))}`,
);
check(
  'correction propagation excludes the superseded fact itself',
  !affectedRecords.some((r) => r.id === 'fact-poll-old'),
);
check(
  'correction propagation lists GREEN-7',
  affectedIssues.includes('GREEN-7'),
  `issues=${JSON.stringify(affectedIssues)}`,
);

// 6. Handover memo carries current value, dead end, and superseded warning.
const { memo, counts } = buildHandoverMemo(records, 'GREEN-12', '2026-12-21T00:00:00.000Z');
check('handover memo quotes current value 90s / 1.03', memo.includes('90s / 1.03'));
check('handover memo lists the daily-mean dead end', memo.includes('Daily-mean fill'));
check('handover memo flags superseded 60s / 0.98', memo.includes('60s / 0.98') && memo.includes('do NOT quote'));
check(
  'handover counts are sane',
  counts.currentFacts === 1 && counts.deadEnds === 1 && counts.supersededFacts === 1,
  `counts=${JSON.stringify(counts)}`,
);

// 7. Tokenizer drops stopwords and keeps values.
const tokens = tokenize('Use the 90s poll with factor 1.03');
check(
  'tokenize drops stopwords, keeps 90s and 1.03',
  !tokens.has('the') && !tokens.has('with') && tokens.has('90s') && tokens.has('1.03'),
  `tokens=[${[...tokens].join(', ')}]`,
);

// 8. MCP tool search: ranked, capped, and noise-free. The current fact
//    must outrank the superseded one for a polling query, and an
//    unrelated query must return nothing rather than filler.
const searchHits = searchMemories(records, 'sensor poll interval calibration factor', null, 5);
check(
  'tool search ranks current fact first for polling query',
  searchHits[0]?.id === 'fact-poll-current',
  `hits=${JSON.stringify(searchHits.map((r) => r.id))}`,
);
check(
  'tool search respects the limit',
  searchMemories(records, 'sensor', null, 2).length <= 2,
);
check(
  'tool search returns nothing for an unrelated query',
  searchMemories(records, 'quarterly marketing budget webinar', null, 5).length === 0,
);
const issueHits = searchMemories(records, 'estimate', 'GREEN-7', 5);
check(
  'tool search with issue key surfaces the GREEN-7 note',
  issueHits.some((r) => r.id === 'note-q3-estimate-old-value'),
  `hits=${JSON.stringify(issueHits.map((r) => r.id))}`,
);

// 9. Tool summaries stay compact and keep the fields an agent needs.
const summary = summarizeRecordForTool({ ...current, relevance: 7 });
check(
  'tool summary keeps id/kind/value/status and drops bookkeeping',
  summary.id === 'fact-poll-current' &&
    summary.value === '90s / 1.03' &&
    summary.status === 'current' &&
    summary.relevance === 7 &&
    !('createdBy' in summary) &&
    !('supersededBy' in summary),
);
check(
  'tool summary of top-5 search results is far under the 1 MB action cap',
  JSON.stringify(searchHits.map(summarizeRecordForTool)).length < 10000,
);

console.log(failures === 0 ? '\nAll logic checks passed.' : `\n${failures} logic check(s) FAILED.`);
process.exit(failures === 0 ? 0 : 1);
