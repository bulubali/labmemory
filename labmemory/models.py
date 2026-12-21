"""Core data model for LabMemory.

A MemoryRecord is one durable unit of cross-agent research memory:
a convention, a recorded dead end, a fact, a handover note, or a decision.
Records are versioned; a correction creates a new version that supersedes
the old one instead of overwriting it, so the change trail stays auditable.
"""

from __future__ import annotations

from dataclasses import dataclass, field

VALID_KINDS = ("convention", "dead_end", "fact", "handover", "decision")
VALID_STATUSES = ("active", "superseded")


@dataclass
class MemoryRecord:
    """One versioned memory record.

    Attributes:
        id: Stable identifier, e.g. "DEAD-01" or "FACT-02-v2".
        kind: One of VALID_KINDS.
        title: Short human-readable summary.
        body: Full text of the record (the value, the reason, the evidence).
        version: Version number within its correction chain (starts at 1).
        supersedes: Id of the record this one replaces, or None.
        status: "active" (current) or "superseded" (replaced, kept for audit).
        tags: Free-form tags used for retrieval, e.g. ["missing-data"].
        created_by: Which agent/person wrote the record, e.g. "agent-a".
        references: Ids of other records this record depends on. Used by
            correction propagation to find what must be re-checked when a
            referenced fact is corrected.
    """

    id: str
    kind: str
    title: str
    body: str
    version: int = 1
    supersedes: str | None = None
    status: str = "active"
    tags: list[str] = field(default_factory=list)
    created_by: str = ""
    references: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.kind not in VALID_KINDS:
            raise ValueError(f"invalid kind {self.kind!r}; expected one of {VALID_KINDS}")
        if self.status not in VALID_STATUSES:
            raise ValueError(
                f"invalid status {self.status!r}; expected one of {VALID_STATUSES}"
            )
        if self.version < 1:
            raise ValueError("version must be >= 1")

    @property
    def is_active(self) -> bool:
        return self.status == "active"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "body": self.body,
            "version": self.version,
            "supersedes": self.supersedes,
            "status": self.status,
            "tags": list(self.tags),
            "created_by": self.created_by,
            "references": list(self.references),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "MemoryRecord":
        return cls(
            id=data["id"],
            kind=data["kind"],
            title=data["title"],
            body=data["body"],
            version=int(data.get("version", 1)),
            supersedes=data.get("supersedes"),
            status=data.get("status", "active"),
            tags=list(data.get("tags", [])),
            created_by=data.get("created_by", ""),
            references=list(data.get("references", [])),
        )
