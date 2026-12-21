"""Memory storage: a small protocol plus an in-memory implementation.

The protocol is the seam where a real backend plugs in. ``InMemoryStore``
is the reference implementation used by the demo and tests; ``MekoStore``
(see meko_adapter.py) will implement the same surface on top of Meko once
the local smoke test has verified the actual Meko interfaces.

Search returns relevance-scored results. Scoring here is a transparent
keyword-overlap heuristic (title hits weigh more than body hits, tag hits
weigh most) — deliberately simple and inspectable. A production backend
(Meko Traces) provides its own relevance scoring; the protocol only
requires that results come back scored and sorted, best first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from .models import MemoryRecord

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an the and or of to in for on with is are was were be by at from as it this that".split()
)


def tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokens, stopwords removed."""
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS]


@dataclass
class SearchResult:
    record: MemoryRecord
    score: float
    raw_score: float | None = None


class MemoryStore(Protocol):
    """The storage surface every LabMemory backend must provide."""

    def add(self, record: MemoryRecord) -> MemoryRecord:
        """Store a new record. Raises ValueError on a duplicate id."""
        ...

    def get(self, record_id: str) -> MemoryRecord | None:
        """Return the record with this id, or None."""
        ...

    def search(
        self,
        query: str,
        *,
        tags: list[str] | None = None,
        kind: str | None = None,
        limit: int = 10,
        include_superseded: bool = False,
    ) -> list[SearchResult]:
        """Keyword/tag search returning relevance-scored results, best first."""
        ...

    def supersede(self, old_id: str, new_record: MemoryRecord) -> MemoryRecord:
        """Replace old_id with new_record, keeping the old record as superseded."""
        ...

    def list_all(self, *, include_superseded: bool = True) -> list[MemoryRecord]:
        """All records, in insertion order."""
        ...

    def current_version(self, record_id: str) -> MemoryRecord | None:
        """The active record at the head of record_id's version chain."""
        ...

    def version_chain(self, record_id: str) -> list[MemoryRecord]:
        """All versions of a record, oldest first."""
        ...


class InMemoryStore:
    """Dict-backed MemoryStore. No persistence; for demo and tests."""

    guard_block_threshold = 5.0
    guard_warn_threshold = 2.0

    def __init__(self) -> None:
        self._records: dict[str, MemoryRecord] = {}

    # -- basic operations -------------------------------------------------

    def add(self, record: MemoryRecord) -> MemoryRecord:
        if record.id in self._records:
            raise ValueError(f"duplicate record id: {record.id}")
        self._records[record.id] = record
        return record

    def get(self, record_id: str) -> MemoryRecord | None:
        return self._records.get(record_id)

    def list_all(self, *, include_superseded: bool = True) -> list[MemoryRecord]:
        records = list(self._records.values())
        if not include_superseded:
            records = [r for r in records if r.is_active]
        return records

    def __len__(self) -> int:
        return len(self._records)

    # -- versioning --------------------------------------------------------

    def supersede(self, old_id: str, new_record: MemoryRecord) -> MemoryRecord:
        old = self._records.get(old_id)
        if old is None:
            raise KeyError(f"cannot supersede unknown record: {old_id}")
        if not old.is_active:
            raise ValueError(f"record {old_id} is already superseded")
        if new_record.id in self._records:
            raise ValueError(f"duplicate record id: {new_record.id}")
        old.status = "superseded"
        new_record.supersedes = old_id
        new_record.version = old.version + 1
        new_record.status = "active"
        self._records[new_record.id] = new_record
        return new_record

    def current_version(self, record_id: str) -> MemoryRecord | None:
        """Follow the supersedes chain forward to the active version.

        Accepts any id in the chain (old or new) and returns the record
        that is currently in force, or None if the id is unknown.
        """
        record = self._records.get(record_id)
        if record is None:
            return None
        # Walk forward: find a record that supersedes the current one.
        while True:
            successor = next(
                (r for r in self._records.values() if r.supersedes == record.id),
                None,
            )
            if successor is None:
                return record
            record = successor

    def version_chain(self, record_id: str) -> list[MemoryRecord]:
        """All versions of a fact, oldest first, starting from any chain id."""
        current = self.current_version(record_id)
        if current is None:
            return []
        chain = [current]
        cursor = current
        while cursor.supersedes is not None:
            previous = self._records.get(cursor.supersedes)
            if previous is None:
                break
            chain.append(previous)
            cursor = previous
        chain.reverse()
        return chain

    # -- search --------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        tags: list[str] | None = None,
        kind: str | None = None,
        limit: int = 10,
        include_superseded: bool = False,
    ) -> list[SearchResult]:
        query_tokens = set(tokenize(query))
        wanted_tags = {t.lower() for t in (tags or [])}
        results: list[SearchResult] = []
        for record in self._records.values():
            if kind is not None and record.kind != kind:
                continue
            if not include_superseded and not record.is_active:
                continue
            score = self._score(record, query_tokens, wanted_tags)
            if score > 0:
                results.append(SearchResult(record=record, score=score))
        results.sort(key=lambda r: (-r.score, r.record.id))
        return results[:limit]

    @staticmethod
    def _score(
        record: MemoryRecord, query_tokens: set[str], wanted_tags: set[str]
    ) -> float:
        if not query_tokens and not wanted_tags:
            return 0.0
        title_tokens = set(tokenize(record.title))
        body_tokens = set(tokenize(record.body))
        record_tags = {t.lower() for t in record.tags}
        tag_tokens = set()
        for tag in record_tags:
            tag_tokens.update(tokenize(tag))
        score = 0.0
        score += 3.0 * len(query_tokens & title_tokens)
        score += 1.0 * len(query_tokens & body_tokens)
        score += 2.0 * len(query_tokens & tag_tokens)
        score += 4.0 * len(wanted_tags & record_tags)
        return score
