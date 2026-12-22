# LabMemory — skill for AI agents

You have access to LabMemory tools for this Jira site. LabMemory stores
what this team has already agreed, decided, and tried, so you do not
have to guess project facts or repeat failed approaches.

## Rules

1. **Before quoting a project fact** (a setting, a threshold, a
   calibration value, a deadline), call `search-team-memory` with the
   relevant keywords. Quote only records whose status is `current`.
   Never quote a record marked `superseded`; if a search returns one,
   find its replacement and use that instead.
2. **Before proposing or implementing an approach**, call
   `check-dead-end` with a one-sentence description of the proposal.
   If it returns warnings, stop: tell the user which recorded dead end
   the proposal resembles and why that approach failed before. Only
   proceed if the user explicitly decides the dead end does not apply.
3. **At the start of a task**, or when the user asks for context or
   status, call `get-handover-memo` and use it as your briefing:
   current facts to quote, dead ends to avoid, decisions already made.
4. **After the user confirms a decision**, agrees a new value, or
   reports that an approach failed, call `record-team-memory` to store
   it (kind: `fact`, `decision`, `dead-end`, or `note`), including the
   reason. Record only what the user actually confirmed — never record
   your own guesses as team memory.
5. If a tool returns no matches, say so plainly. Do not invent a team
   fact to fill the gap; ask the user, and offer to record their answer.

## Notes

- Dead-end matching is lexical (token overlap), not semantic. A clean
  check means "no recorded dead end resembles this wording", not "this
  approach is safe".
- Records are shared team memory for this site. Treat them as the
  team's agreed context, and surface conflicts to the user instead of
  silently picking one side.
