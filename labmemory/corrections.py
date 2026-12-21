"""Correction propagation: when a fact is corrected, find what depends on it.

Facts get corrected (a sampling interval turns out to be 90s, not 60s).
Anything computed or decided using the old value is now suspect. This
module answers: "fact X was corrected — what must be re-checked?"

A record is impacted if it:
- lists the fact (any version of it) in its ``references``, or
- mentions the fact's id in its title or body.

Each impact shows the old -> new values so the re-check is concrete, not
just "something changed somewhere".
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import MemoryRecord
from .store import MemoryStore


@dataclass
class CorrectionImpact:
    record: MemoryRecord
    why: str  # why this record is impacted
    old_value: str  # value before the correction (superseded version)
    new_value: str  # value now in force (active version)
    action: str  # suggested re-check


@dataclass
class CorrectionReport:
    fact_id: str  # the id the caller asked about
    chain: list[MemoryRecord]  # all versions, oldest first
    impacts: list[CorrectionImpact]

    @property
    def current(self) -> MemoryRecord | None:
        return self.chain[-1] if self.chain else None

    def explain(self) -> str:
        if not self.chain:
            return f"No fact found for id {self.fact_id!r}."
        current = self.chain[-1]
        lines = [
            f"Correction report for {self.fact_id}: "
            f"{len(self.chain)} version(s), current is {current.id} "
            f"(v{current.version}): {current.title}"
        ]
        for older, newer in zip(self.chain, self.chain[1:]):
            lines.append(
                f"  v{older.version} -> v{newer.version}: "
                f"{older.title!r} superseded by {newer.title!r}"
            )
        if not self.impacts:
            lines.append("  No dependent records found; nothing to re-check.")
        else:
            lines.append(f"  {len(self.impacts)} record(s) must be re-checked:")
            for impact in self.impacts:
                lines.append(
                    f"  - [{impact.record.id}] {impact.record.title}\n"
                    f"    Why: {impact.why}\n"
                    f"    Value: {impact.old_value!r} -> {impact.new_value!r}\n"
                    f"    Action: {impact.action}"
                )
        return "\n".join(lines)


def propagate_correction(
    store: MemoryStore, corrected_fact_id: str
) -> CorrectionReport:
    """Find every record impacted by the correction of a fact.

    ``corrected_fact_id`` may be any id in the fact's version chain (the
    original v1 id or a later version's id); the full chain is resolved.
    """
    chain = store.version_chain(corrected_fact_id)
    if not chain:
        return CorrectionReport(fact_id=corrected_fact_id, chain=[], impacts=[])

    chain_ids = {r.id for r in chain}
    current = chain[-1]
    previous = chain[-2] if len(chain) > 1 else chain[0]
    old_value = previous.title
    new_value = current.title

    impacts: list[CorrectionImpact] = []
    for record in store.list_all(include_superseded=True):
        if record.id in chain_ids:
            continue  # the fact's own versions are not "dependents"
        reasons: list[str] = []
        referenced = chain_ids & set(record.references)
        if referenced:
            reasons.append(
                f"references {', '.join(sorted(referenced))} "
                f"(current version: {current.id} v{current.version})"
            )
        text = f"{record.title}\n{record.body}"
        mentioned = {cid for cid in chain_ids if cid in text}
        # Also catch mentions of the base id inside versioned ids' text,
        # e.g. body text "FACT-02" when the chain holds FACT-02-v2.
        if corrected_fact_id in text and corrected_fact_id not in mentioned:
            mentioned.add(corrected_fact_id)
        if mentioned and not referenced:
            reasons.append(f"mentions {', '.join(sorted(mentioned))} in its text")
        if reasons:
            impacts.append(
                CorrectionImpact(
                    record=record,
                    why="; ".join(reasons),
                    old_value=old_value,
                    new_value=new_value,
                    action=(
                        f"Re-check [{record.id}] against {current.id} "
                        f"v{current.version}; update or re-derive anything "
                        f"that used the superseded value."
                    ),
                )
            )
    impacts.sort(key=lambda i: i.record.id)
    return CorrectionReport(fact_id=corrected_fact_id, chain=chain, impacts=impacts)
