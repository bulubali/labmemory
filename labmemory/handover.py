"""Handover memos: let a fresh agent continue without re-reading everything.

A handover memo is generated from the store's current contents — not
hand-written prose that drifts out of date. It assembles:

- the goal and status from the latest handover record,
- what is done, open questions, and risks (parsed from that record),
- the conventions a newcomer must follow,
- key facts at their *current* versions (with superseded values noted),
- dead ends to avoid, and decisions with their rationale.

Because it is generated from the store, correcting a fact automatically
updates the next memo's "key facts" section.
"""

from __future__ import annotations

from .models import MemoryRecord
from .store import MemoryStore

_SECTION_KEYS = {
    "goal": "Goal",
    "done": "Done",
    "open": "Open questions",
    "open questions": "Open questions",
    "risks": "Risks",
    "risk": "Risks",
}


def _parse_handover_body(body: str) -> dict[str, list[str]]:
    """Parse 'Key: item; item' lines from a handover record body."""
    sections: dict[str, list[str]] = {}
    for line in body.splitlines():
        if ":" not in line:
            continue
        key, _, rest = line.partition(":")
        label = _SECTION_KEYS.get(key.strip().lower())
        if label is None:
            continue
        items = [item.strip() for item in rest.split(";") if item.strip()]
        sections.setdefault(label, []).extend(items)
    return sections


def _latest_handover(store: MemoryStore) -> MemoryRecord | None:
    handovers = [
        r for r in store.list_all(include_superseded=False) if r.kind == "handover"
    ]
    return handovers[-1] if handovers else None


def generate_handover(store: MemoryStore, project: str = "GreenLog") -> str:
    """Build a handover memo (Markdown) from the store's current state."""
    active = store.list_all(include_superseded=False)
    conventions = [r for r in active if r.kind == "convention"]
    facts = [r for r in active if r.kind == "fact"]
    dead_ends = [r for r in active if r.kind == "dead_end"]
    decisions = [r for r in active if r.kind == "decision"]
    handover = _latest_handover(store)
    sections = _parse_handover_body(handover.body) if handover else {}

    lines: list[str] = [f"# Handover memo — {project}", ""]

    if handover is not None:
        lines.append(f"Based on [{handover.id}] {handover.title} "
                     f"(written by {handover.created_by or 'unknown'}).")
        lines.append("")

    lines.append("## Goal")
    for item in sections.get("Goal", ["(no goal recorded)"]):
        lines.append(f"- {item}")
    lines.append("")

    lines.append("## Done")
    for item in sections.get("Done", ["(nothing recorded)"]):
        lines.append(f"- {item}")
    lines.append("")

    lines.append("## Open questions")
    for item in sections.get("Open questions", ["(none recorded)"]):
        lines.append(f"- {item}")
    lines.append("")

    lines.append("## Risks")
    for item in sections.get("Risks", ["(none recorded)"]):
        lines.append(f"- {item}")
    lines.append("")

    lines.append("## Key facts (current versions)")
    if facts:
        for fact in facts:
            chain = store.version_chain(fact.id)
            note = ""
            if len(chain) > 1:
                older = ", ".join(
                    f"v{r.version} {r.title!r} (superseded)" for r in chain[:-1]
                )
                note = f" — replaces {older}"
            lines.append(f"- [{fact.id}] v{fact.version}: {fact.title}{note}")
            lines.append(f"  {fact.body}")
    else:
        lines.append("- (no facts recorded)")
    lines.append("")

    lines.append("## Conventions to follow")
    if conventions:
        for conv in conventions:
            lines.append(f"- [{conv.id}] {conv.title}: {conv.body}")
    else:
        lines.append("- (no conventions recorded)")
    lines.append("")

    lines.append("## Dead ends — do not retry")
    if dead_ends:
        for dead in dead_ends:
            lines.append(f"- [{dead.id}] {dead.title}: {dead.body}")
    else:
        lines.append("- (none recorded)")
    lines.append("")

    lines.append("## Decisions")
    if decisions:
        for decision in decisions:
            refs = (
                f" (references: {', '.join(decision.references)})"
                if decision.references
                else ""
            )
            lines.append(f"- [{decision.id}] {decision.title}{refs}")
            lines.append(f"  {decision.body}")
    else:
        lines.append("- (no decisions recorded)")
    lines.append("")

    return "\n".join(lines)
