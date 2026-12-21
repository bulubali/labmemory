"""Dead-end guard: stop agents from re-trying approaches that already failed.

Before an agent executes a proposed approach, it describes the approach in
keywords. The guard matches that description against recorded dead ends
(kind="dead_end") and returns a verdict:

- "blocked": a strong match — this approach (or a close variant) was tried
  and failed for a recorded reason. Do not proceed without addressing it.
- "warn": a weak/partial match — a related dead end exists; read it first.
- "clear": no recorded dead end matches.

Matching is keyword overlap against each dead end's title, body, and tags,
reusing the store's scoring. The thresholds below are heuristics for the
demo; the important property is that the verdict always carries the
matching records and their recorded reasons, so a human or agent can audit
*why* it was blocked.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import MemoryRecord
from .store import MemoryStore, tokenize

# Default score thresholds on the in-memory store's overlap scoring
# (title hit = 3, tag-token hit = 2, body hit = 1). Backends with a
# different score scale expose guard_block_threshold /
# guard_warn_threshold attributes; MekoStore's are calibrated on its
# 0-1 relevance scores against the GreenLog dead ends.
BLOCK_THRESHOLD = 5.0
WARN_THRESHOLD = 2.0


@dataclass
class GuardMatch:
    record: MemoryRecord
    score: float

    @property
    def reason(self) -> str:
        return self.record.body


@dataclass
class GuardResult:
    verdict: str  # "blocked" | "warn" | "clear"
    matches: list[GuardMatch] = field(default_factory=list)
    proposed: str = ""

    @property
    def is_blocked(self) -> bool:
        return self.verdict == "blocked"

    def explain(self) -> str:
        if self.verdict == "clear":
            return f"CLEAR: no recorded dead end matches {self.proposed!r}."
        lines = [
            f"{self.verdict.upper()}: proposed approach {self.proposed!r} "
            f"matches {len(self.matches)} recorded dead end(s):"
        ]
        for match in self.matches:
            score_text = (
                f"{match.score:.3f}" if match.score <= 1.0 else f"{match.score:.0f}"
            )
            lines.append(
                f"  - [{match.record.id}] {match.record.title} "
                f"(score {score_text})\n    Reason: {match.reason}"
            )
        return "\n".join(lines)


def check_approach(
    store: MemoryStore,
    proposed: str,
    *,
    keywords: list[str] | None = None,
) -> GuardResult:
    """Check a proposed approach against recorded dead ends.

    Args:
        store: The memory store to consult.
        proposed: Free-text description of the approach, e.g.
            "fill missing light values with the daily mean".
        keywords: Optional extra keywords to widen the match.
    """
    query = proposed
    if keywords:
        query = proposed + " " + " ".join(keywords)
    if not tokenize(query):
        return GuardResult(verdict="clear", proposed=proposed)

    block_threshold = getattr(store, "guard_block_threshold", BLOCK_THRESHOLD)
    warn_threshold = getattr(store, "guard_warn_threshold", WARN_THRESHOLD)
    results = store.search(query, kind="dead_end", limit=10)
    query_tokens = set(tokenize(query))

    def action_overlap(record: MemoryRecord) -> int:
        """Overlap with the failed action's title/tags (not its conclusion).

        Semantic backends also match a dead end's *conclusion* text (the
        compliant alternative), so a bare relevance score would flag
        compliant approaches. Requiring overlap with the action named in
        the title/tags keeps the guard aimed at the failed approach.
        """
        action_tokens = set(tokenize(record.title))
        for tag in record.tags:
            # Single-word tags name actions/topics; compound tags such as
            # "missing-data" would split into generic words ("data") and
            # inflate overlap, so they do not contribute tokens here.
            if "-" not in tag:
                action_tokens.update(tokenize(tag))
        return len(query_tokens & action_tokens)

    matches: list[GuardMatch] = []
    blocked = False
    for result in results:
        # Prefer raw similarity when the backend provides it: reranked
        # scores drift with the candidate set, raw cosine does not.
        effective = result.raw_score if result.raw_score is not None else result.score
        if effective < warn_threshold:
            continue
        overlap = action_overlap(result.record)
        if overlap == 0 and result.score < 0.55:
            continue
        matches.append(GuardMatch(record=result.record, score=effective))
        if effective >= block_threshold and overlap >= 2:
            blocked = True
    if blocked:
        verdict = "blocked"
    elif matches:
        verdict = "warn"
    else:
        verdict = "clear"
    return GuardResult(verdict=verdict, matches=matches, proposed=proposed)
