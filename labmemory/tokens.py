"""Context-assembly comparison: full-history dump vs memory retrieval.

Two ways to brief an agent for a task:

1. **Full-history dump** — paste every record ever written (including
   superseded versions) into the prompt. Simple, but the prompt grows
   without bound and stale values sit next to current ones.
2. **Memory-retrieved context** — retrieve only what is relevant to the
   task: top-k search hits, the standing conventions, the current fact
   versions, and any dead-end guard warnings for the proposed approach.

Token counts use a documented heuristic estimator: ``ceil(chars / 4)``.
That is a rough English-text approximation, **not** a real tokenizer; all
numbers produced here are labelled estimates. The comparison is still
useful because both sides use the same estimator, so the *ratio* is
meaningful even when the absolute counts are approximate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .guard import check_approach
from .store import MemoryStore

ESTIMATOR_NOTE = "estimate via ceil(chars/4) heuristic — not a real tokenizer"


def estimate_tokens(text: str) -> int:
    """Estimate token count with the chars/4 heuristic (labelled estimate)."""
    if not text:
        return 0
    return math.ceil(len(text) / 4)


def _format_record(record, *, verbose: bool) -> str:
    if verbose:
        return (
            f"[{record.id}] kind={record.kind} v{record.version} "
            f"status={record.status} by={record.created_by or 'unknown'} "
            f"tags={','.join(record.tags) or '-'}\n"
            f"Title: {record.title}\n{record.body}"
        )
    return f"[{record.id}] {record.title} — {record.body}"


def assemble_full_history(store: MemoryStore, task: str) -> str:
    """Briefing style 1: every record, including superseded versions."""
    lines = [f"Task: {task}", "", "Full project history (all records):"]
    for record in store.list_all(include_superseded=True):
        lines.append(_format_record(record, verbose=True))
        lines.append("")
    return "\n".join(lines)


def assemble_memory_context(
    store: MemoryStore,
    task: str,
    *,
    proposed_approach: str | None = None,
    k: int = 4,
) -> str:
    """Briefing style 2: retrieved, current, task-relevant context only."""
    lines = [f"Task: {task}", "", "Retrieved memory context:"]

    # Standing conventions always apply.
    conventions = [
        r for r in store.list_all(include_superseded=False) if r.kind == "convention"
    ]
    if conventions:
        lines.append("Conventions:")
        for conv in conventions:
            lines.append(f"  {_format_record(conv, verbose=False)}")

    # Current fact versions (superseded values excluded by construction).
    facts = [r for r in store.list_all(include_superseded=False) if r.kind == "fact"]
    if facts:
        lines.append("Current facts:")
        for fact in facts:
            lines.append(f"  [{fact.id}] v{fact.version}: {fact.title}")

    # Top-k task-relevant records.
    hits = store.search(task, limit=k)
    seen = {r.id for r in conventions} | {r.id for r in facts}
    relevant = [h for h in hits if h.record.id not in seen]
    if relevant:
        lines.append("Most relevant records:")
        for hit in relevant:
            score_text = f"{hit.score:.3f}" if hit.score <= 1.0 else f"{hit.score:.0f}"
            lines.append(
                f"  {_format_record(hit.record, verbose=False)} "
                f"(relevance {score_text})"
            )

    # Dead-end guard warnings for the approach the agent intends to take.
    if proposed_approach:
        guard = check_approach(store, proposed_approach)
        lines.append(f"Dead-end guard for {proposed_approach!r}: {guard.verdict}")
        for match in guard.matches:
            lines.append(f"  WARNING [{match.record.id}] {match.reason}")

    return "\n".join(lines)


@dataclass
class TokenComparison:
    task: str
    full_history_tokens: int
    memory_tokens: int
    saving_pct: float
    full_history_text: str
    memory_text: str
    estimator_note: str = ESTIMATOR_NOTE

    def explain(self) -> str:
        return (
            f"Context comparison for task {self.task!r} ({self.estimator_note}):\n"
            f"  Full-history dump:   ~{self.full_history_tokens} tokens (estimate)\n"
            f"  Memory-retrieved:    ~{self.memory_tokens} tokens (estimate)\n"
            f"  Saving:              {self.saving_pct:.1f}% fewer tokens (estimate)"
        )


def compare_context_assembly(
    store: MemoryStore,
    task: str,
    *,
    proposed_approach: str | None = None,
    k: int = 4,
) -> TokenComparison:
    """Assemble context both ways and compare estimated token counts."""
    full_text = assemble_full_history(store, task)
    memory_text = assemble_memory_context(
        store, task, proposed_approach=proposed_approach, k=k
    )
    full_tokens = estimate_tokens(full_text)
    memory_tokens = estimate_tokens(memory_text)
    saving = (
        100.0 * (full_tokens - memory_tokens) / full_tokens if full_tokens else 0.0
    )
    return TokenComparison(
        task=task,
        full_history_tokens=full_tokens,
        memory_tokens=memory_tokens,
        saving_pct=saving,
        full_history_text=full_text,
        memory_text=memory_text,
    )
