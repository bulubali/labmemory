# LabMemory for Jira — Privacy & Support

## Privacy

LabMemory for Jira stores the records your team creates (facts,
decisions, dead ends, notes) in Atlassian Forge key-value storage
belonging to your own Atlassian site. The app:

- reads the summary of the Jira issue you are viewing, only to rank
  stored records by relevance (`read:jira-work` scope, read-only);
- stores records in Forge storage on your site (`storage:app` scope),
  including the Atlassian `accountId` of the user who created each
  record, so the panel can show who recorded it;
- makes **no external network calls** — no analytics, no third-party
  APIs, no LLM calls;
- never modifies Jira issues (no comments, field edits, or
  transitions);
- ships with synthetic demo records (a fictional "GreenLog" sensor
  scenario) that are seeded on first use so the demo flow is visible;
  they contain no real customer data.

Records can be removed by uninstalling the app, which removes its
Forge storage for that site. The app developer has no access to data
stored on your site.

## Support

- Issues and questions: https://github.com/bulubali/labmemory/issues
- The app is provided as-is for evaluation. It is a hackathon build:
  similarity checks are lexical (token overlap) and can miss
  paraphrases; treat warnings as guard rails, not verdicts.

## Testing instructions (for judges)

1. Install via the installation link (site admin required), choosing
   Jira.
2. Open any Jira issue — the **LabMemory** panel appears. Demo records
   seed automatically on first load: current fact `90s / 1.03`,
   superseded fact `60s / 0.98`, one dead end (daily-mean fill).
3. Generate the handover memo — current facts, the dead end, and the
   superseded-value warning in one copyable text.
4. In the panel's dead-end guard, enter "Fill missing sensor readings
   with the daily mean so charts have no gaps" — a warning fires with
   matched tokens shown.
5. Add a note that references the current fact (for example a Q4
   estimate note citing `90s / 1.03`), then supersede the current
   fact with a new value (for example `120s / 1.05`) — the
   propagation list names your new note and the issue as still
   referencing the old value.
6. MCP tools: the app exposes four tools through Atlassian's MCP
   server (Search team memory, Check proposal against dead ends,
   Get handover memo, Record team memory). On a site with Rovo,
   add them to a custom agent in Rovo Studio and ask "What is the
   current sensor poll interval?" or "Should we fill missing
   readings with the daily mean?" Third-party MCP clients can
   connect at `https://mcp.atlassian.com/forge/15496d7b-7978-4e64-89c7-af5380e09501` after a
   site admin enables the tools under Atlassian Administration →
   Apps → Connected apps.
