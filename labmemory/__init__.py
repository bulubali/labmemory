"""LabMemory — a cross-agent research memory layer.

Three mechanisms, each demoed end-to-end in demo.py:

1. Dead-end guard (guard.py): block approaches that already failed.
2. Correction propagation (corrections.py): find what a corrected fact
   invalidates.
3. Handover memos (handover.py): generate a cold-start briefing from
   current memory state.

Plus a context-assembly token comparison (tokens.py). Storage is behind
the MemoryStore protocol (store.py): InMemoryStore works today; MekoStore
(meko_adapter.py) is a stub pending the Meko smoke test.
"""

from .corrections import CorrectionImpact, CorrectionReport, propagate_correction
from .guard import GuardMatch, GuardResult, check_approach
from .handover import generate_handover
from .meko_adapter import MekoStore
from .models import MemoryRecord
from .store import InMemoryStore, MemoryStore, SearchResult
from .tokens import TokenComparison, compare_context_assembly, estimate_tokens

__all__ = [
    "CorrectionImpact",
    "CorrectionReport",
    "GuardMatch",
    "GuardResult",
    "InMemoryStore",
    "MekoStore",
    "MemoryRecord",
    "MemoryStore",
    "SearchResult",
    "TokenComparison",
    "check_approach",
    "compare_context_assembly",
    "estimate_tokens",
    "generate_handover",
    "propagate_correction",
]
