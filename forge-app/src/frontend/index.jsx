// LabMemory for Jira — issue panel UI (UI Kit, @forge/react).
//
// Feasibility skeleton: not deployed, not tested against a live Jira site.
// The panel shows memories relevant to the current issue and offers four
// actions, each backed by a resolver in src/index.js:
//   1. Dead-end check  -> checkDeadEnd (token overlap, no LLM)
//   2. Add a memory    -> addMemory
//   3. Supersede a fact-> supersedeFact (lists affected records/issues)
//   4. Handover memo   -> getHandover

import React, { useEffect, useState } from 'react';
import ForgeReconciler, {
  Button,
  Heading,
  Label,
  Lozenge,
  Stack,
  Text,
  Textfield,
  useProductContext,
} from '@forge/react';
import { invoke } from '@forge/bridge';

function fieldValue(eventOrValue) {
  // UI Kit Textfield onChange passes a change event; accept a raw string
  // too so this stays robust across @forge/react minor versions.
  if (eventOrValue && eventOrValue.target) return eventOrValue.target.value;
  return eventOrValue == null ? '' : String(eventOrValue);
}

function statusAppearance(record) {
  if (record.kind === 'dead-end') return 'removed';
  if (record.status === 'superseded') return 'moved';
  if (record.status === 'current') return 'success';
  return 'default';
}

const App = () => {
  const context = useProductContext();
  const issueKey = context?.extension?.issue?.key || null;

  const [records, setRecords] = useState([]);
  const [status, setStatus] = useState('Loading memories…');
  const [error, setError] = useState(null);

  const [proposal, setProposal] = useState('');
  const [warnings, setWarnings] = useState(null);

  const [newKind, setNewKind] = useState('fact');
  const [newTitle, setNewTitle] = useState('');
  const [newBody, setNewBody] = useState('');
  const [newValue, setNewValue] = useState('');

  const [supersedeId, setSupersedeId] = useState('');
  const [supersedeValue, setSupersedeValue] = useState('');
  const [supersedeResult, setSupersedeResult] = useState(null);

  const [memo, setMemo] = useState(null);

  const loadMemories = async () => {
    try {
      const data = await invoke('getMemories', {});
      setRecords(data.records || []);
      setStatus(
        `${data.total} stored record(s)` +
          (data.issueSummary ? ` — issue: ${data.issueSummary}` : ''),
      );
      setError(null);
    } catch (err) {
      setError(`Could not load memories: ${err.message}`);
    }
  };

  useEffect(() => {
    loadMemories();
  }, []);

  const runDeadEndCheck = async () => {
    try {
      const data = await invoke('checkDeadEnd', { proposal });
      setWarnings(data.warnings || []);
      setError(null);
    } catch (err) {
      setError(`Dead-end check failed: ${err.message}`);
    }
  };

  const submitMemory = async () => {
    try {
      await invoke('addMemory', {
        kind: newKind.trim(),
        title: newTitle,
        body: newBody,
        value: newValue || null,
        tags: [],
      });
      setNewTitle('');
      setNewBody('');
      setNewValue('');
      await loadMemories();
    } catch (err) {
      setError(`Could not add memory: ${err.message}`);
    }
  };

  const submitSupersede = async () => {
    try {
      const data = await invoke('supersedeFact', {
        factId: supersedeId.trim(),
        newValue: supersedeValue,
      });
      setSupersedeResult(data);
      await loadMemories();
    } catch (err) {
      setError(`Could not supersede fact: ${err.message}`);
    }
  };

  const loadHandover = async () => {
    try {
      const data = await invoke('getHandover', {});
      setMemo(data.memo);
      setError(null);
    } catch (err) {
      setError(`Could not generate handover memo: ${err.message}`);
    }
  };

  return (
    <Stack space="space.200">
      <Heading as="h2">LabMemory</Heading>
      <Text>
        Shared project memory for {issueKey || 'this issue'}. Current facts,
        dead ends to avoid, and corrections that propagate to records that
        used the old value.
      </Text>
      <Text>{status}</Text>
      {error ? <Text>⚠️ {error}</Text> : null}

      <Heading as="h3">Relevant memories</Heading>
      {records.length === 0 ? (
        <Text>No memories yet. Add the first one below.</Text>
      ) : (
        records.map((record) => (
          <Stack key={record.id} space="space.050">
            <Text>
              <Lozenge appearance={statusAppearance(record)}>
                {record.kind} · {record.status}
              </Lozenge>{' '}
              {record.title}
              {record.value ? ` — ${record.value}` : ''}
            </Text>
            <Text>{record.body}</Text>
            <Text>
              id: {record.id}
              {record.issueKeys?.length
                ? ` · issues: ${record.issueKeys.join(', ')}`
                : ''}
            </Text>
          </Stack>
        ))
      )}

      <Heading as="h3">Dead-end guard</Heading>
      <Text>
        Describe a proposed approach. LabMemory warns if it resembles a
        recorded dead end or a superseded value (token-overlap check, no AI
        call — treat warnings as a prompt to re-read the record, not a
        verdict).
      </Text>
      <Label labelFor="proposal">Proposed approach</Label>
      <Textfield
        id="proposal"
        value={proposal}
        placeholder="e.g. Fill missing readings with the daily mean"
        onChange={(e) => setProposal(fieldValue(e))}
      />
      <Button appearance="primary" onClick={runDeadEndCheck}>
        Check against dead ends
      </Button>
      {warnings !== null ? (
        warnings.length === 0 ? (
          <Text>✅ No recorded dead end resembles this proposal.</Text>
        ) : (
          warnings.map((w) => (
            <Text key={w.recordId}>
              ⚠️ {w.message} (overlap {w.overlap}, matched:{' '}
              {w.matchedTokens.join(', ')})
            </Text>
          ))
        )
      ) : null}

      <Heading as="h3">Add a memory</Heading>
      <Label labelFor="kind">Kind (fact, dead-end, decision, or note)</Label>
      <Textfield
        id="kind"
        value={newKind}
        onChange={(e) => setNewKind(fieldValue(e))}
      />
      <Label labelFor="title">Title</Label>
      <Textfield
        id="title"
        value={newTitle}
        onChange={(e) => setNewTitle(fieldValue(e))}
      />
      <Label labelFor="body">Details</Label>
      <Textfield
        id="body"
        value={newBody}
        onChange={(e) => setNewBody(fieldValue(e))}
      />
      <Label labelFor="value">Value (facts only, optional)</Label>
      <Textfield
        id="value"
        value={newValue}
        placeholder="e.g. 90s / 1.03"
        onChange={(e) => setNewValue(fieldValue(e))}
      />
      <Button appearance="primary" onClick={submitMemory}>
        Save memory
      </Button>

      <Heading as="h3">Supersede a fact</Heading>
      <Text>
        Replaces a fact's value and lists every record and issue that used
        the old value, so nothing keeps quoting it silently.
      </Text>
      <Label labelFor="factId">Fact id (shown under each memory above)</Label>
      <Textfield
        id="factId"
        value={supersedeId}
        placeholder="e.g. fact-poll-current"
        onChange={(e) => setSupersedeId(fieldValue(e))}
      />
      <Label labelFor="newValue">New value</Label>
      <Textfield
        id="newValue"
        value={supersedeValue}
        onChange={(e) => setSupersedeValue(fieldValue(e))}
      />
      <Button appearance="primary" onClick={submitSupersede}>
        Supersede and list affected records
      </Button>
      {supersedeResult ? (
        <Stack space="space.050">
          <Text>
            Superseded {supersedeResult.superseded.id} (
            {supersedeResult.superseded.value}) →{' '}
            {supersedeResult.replacement.value}.
          </Text>
          <Text>
            Affected issues:{' '}
            {supersedeResult.affectedIssues.length
              ? supersedeResult.affectedIssues.join(', ')
              : '(none)'}
          </Text>
          {supersedeResult.affectedRecords.map((r) => (
            <Text key={r.id}>
              • {r.title} ({r.id})
            </Text>
          ))}
        </Stack>
      ) : null}

      <Heading as="h3">Handover memo</Heading>
      <Button onClick={loadHandover}>Generate handover memo</Button>
      {memo
        ? memo
            .split('\n')
            .map((line, i) => <Text key={i}>{line || ' '}</Text>)
        : null}
    </Stack>
  );
};

ForgeReconciler.render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
