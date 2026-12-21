"""Unit tests for LabMemory, run against the synthetic GreenLog dataset.

Run from the repo root:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from labmemory import (
    InMemoryStore,
    MekoStore,
    MemoryRecord,
    check_approach,
    compare_context_assembly,
    estimate_tokens,
    generate_handover,
    propagate_correction,
)

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "greenlog.json"

_MEKO_BACKEND = os.environ.get("LABMEMORY_BACKEND") in ("meko", "meko-cloud")
_CLOUD_BACKEND = os.environ.get("LABMEMORY_BACKEND") == "meko-cloud"
_meko_stores: list[MekoStore] = []
_meko_counter = 0


def _wipe_cloud_datapack(store: MekoStore) -> None:
    """Delete every memory in a reusable cloud test datapack.

    Meko Cloud's free tier caps concurrent datapacks and deletion is
    queued, so cloud tests reuse two fixed datapacks and wipe them
    (memory_delete_all is scoped per agent_id) instead of churning
    create/delete. Knowledge documents are left in place: uploads
    dedupe by content hash and test assertions use unique markers.
    """
    agent_ids = set()
    page = 1
    while True:
        data = store._tool(
            "memory_get_all",
            {
                "conversation_id": store.conversation_id,
                "datapack_id": store.datapack_id,
                "agent_id": store.agent_id,
                "page": page,
                "page_size": 100,
            },
        )
        memories = data.get("memories", []) if isinstance(data, dict) else []
        for memory in memories:
            if memory.get("agent_id"):
                agent_ids.add(memory["agent_id"])
        total_pages = data.get("total_pages", 1) if isinstance(data, dict) else 1
        if page >= total_pages:
            break
        page += 1
    agent_ids.add(store.agent_id)
    for agent_id in sorted(agent_ids):
        store._tool(
            "memory_delete_all",
            {
                "conversation_id": store.conversation_id,
                "datapack_id": store.datapack_id,
                "agent_id": agent_id,
            },
        )
    store._uuid_by_record_id.clear()


_CLOUD_TEST_DATAPACK = "labmemory-test-cloud"
_cloud_store_count = 0


def _restore_class_seed() -> None:
    """Wipe the shared cloud test datapack and reseed the class state.

    Used as addCleanup by tests that wipe the datapack for their own
    isolation, so later class-store tests see the seeded records.
    """
    store = MekoStore(_CLOUD_TEST_DATAPACK, backend="cloud")
    _wipe_cloud_datapack(store)
    payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    for raw in payload["records"]:
        store.add(MemoryRecord.from_dict(raw))


def _new_meko_store() -> MekoStore:
    global _meko_counter, _cloud_store_count
    _meko_counter += 1
    if _CLOUD_BACKEND:
        # One reusable datapack (free-tier create quota): every store
        # wipes it first; rotating tests restore the class seed via
        # addCleanup(_restore_class_seed).
        _cloud_store_count += 1
        store = MekoStore(_CLOUD_TEST_DATAPACK, backend="cloud")
        _wipe_cloud_datapack(store)
        _meko_stores.append(store)
        return store
    name = f"labmemory-test-{os.getpid()}-{int(time.time())}-{_meko_counter}"
    store = MekoStore(name[:60], backend="local")
    _meko_stores.append(store)
    return store


def tearDownModule() -> None:
    if _CLOUD_BACKEND:
        # Reusable datapacks are wiped, not deleted (free-tier quota;
        # deletion is queued). Final cleanup is a manual step.
        seen = set()
        for store in _meko_stores:
            if store.datapack_id in seen:
                continue
            seen.add(store.datapack_id)
            try:
                _wipe_cloud_datapack(store)
            except Exception:
                pass
        return
    for store in _meko_stores:
        try:
            store.delete_datapack()
        except Exception:
            pass


def load_greenlog():
    payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    store = _new_meko_store() if _MEKO_BACKEND else InMemoryStore()
    for raw in payload["records"]:
        store.add(MemoryRecord.from_dict(raw))
    return store


class TestDataset(unittest.TestCase):
    def test_dataset_loads_with_expected_records(self) -> None:
        store = load_greenlog()
        # 10 logical entries; FACT-01/FACT-02 each keep a superseded v1.
        self.assertEqual(len(store), 12)
        for record_id in (
            "CONV-01", "CONV-02", "CONV-03",
            "DEAD-01", "DEAD-02", "DEAD-03",
            "FACT-01", "FACT-01-v2", "FACT-02", "FACT-02-v2",
            "HANDOVER-01", "DECISION-01",
        ):
            self.assertIsNotNone(store.get(record_id), record_id)


class TestStore(unittest.TestCase):
    def setUp(self) -> None:
        self.store = load_greenlog()

    def test_add_and_get(self) -> None:
        record = MemoryRecord(
            id="FACT-99", kind="fact", title="Test fact", body="Body.",
            created_by="test",
        )
        self.store.add(record)
        fetched = self.store.get("FACT-99")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.to_dict(), record.to_dict())
        self.assertIsNone(self.store.get("NOPE-00"))

    def test_add_rejects_duplicate_id(self) -> None:
        with self.assertRaises(ValueError):
            self.store.add(MemoryRecord(
                id="CONV-01", kind="convention", title="dup", body="dup",
            ))

    def test_invalid_kind_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MemoryRecord(id="X-1", kind="bogus", title="t", body="b")

    def test_search_returns_scored_sorted_results(self) -> None:
        hits = self.store.search("missing values mean fill")
        self.assertTrue(hits)
        scores = [h.score for h in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(all(s > 0 for s in scores))

    def test_search_by_tag(self) -> None:
        hits = self.store.search("", tags=["calibration"])
        ids = {h.record.id for h in hits}
        self.assertIn("FACT-02-v2", ids)

    def test_search_excludes_superseded_by_default(self) -> None:
        hits = self.store.search("sampling interval seconds", kind="fact")
        ids = {h.record.id for h in hits}
        self.assertIn("FACT-01-v2", ids)
        self.assertNotIn("FACT-01", ids)

    def test_search_can_include_superseded(self) -> None:
        hits = self.store.search(
            "sampling interval seconds", kind="fact", include_superseded=True
        )
        ids = {h.record.id for h in hits}
        self.assertIn("FACT-01", ids)
        self.assertIn("FACT-01-v2", ids)

    def test_supersede_keeps_old_record_marked_superseded(self) -> None:
        new = self.store.supersede("CONV-03", MemoryRecord(
            id="CONV-03-v2", kind="convention",
            title="Type annotations required; random seed fixed at 7",
            body="Seed changed to 7 for the February rerun.",
        ))
        old = self.store.get("CONV-03")
        self.assertIsNotNone(old)
        self.assertEqual(old.status, "superseded")
        self.assertEqual(new.status, "active")
        self.assertEqual(new.supersedes, "CONV-03")
        self.assertEqual(new.version, old.version + 1)

    def test_supersede_unknown_id_raises(self) -> None:
        with self.assertRaises(KeyError):
            self.store.supersede("NOPE-00", MemoryRecord(
                id="X-1", kind="fact", title="t", body="b",
            ))

    def test_current_version_resolves_chain(self) -> None:
        current = self.store.current_version("FACT-02")
        self.assertIsNotNone(current)
        self.assertEqual(current.id, "FACT-02-v2")
        self.assertEqual(current.version, 2)
        chain = self.store.version_chain("FACT-02-v2")
        self.assertEqual([r.id for r in chain], ["FACT-02", "FACT-02-v2"])


class TestGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.store = load_greenlog()

    def test_mean_fill_is_blocked(self) -> None:
        result = check_approach(
            self.store, "fill missing light values with the daily mean"
        )
        self.assertEqual(result.verdict, "blocked")
        self.assertTrue(result.is_blocked)
        matched_ids = {m.record.id for m in result.matches}
        self.assertIn("DEAD-01", matched_ids)
        # The verdict must carry the recorded reason.
        self.assertIn("night", result.explain().lower())

    def test_one_shot_merge_is_blocked(self) -> None:
        result = check_approach(
            self.store, "merge all logs with one pandas merge"
        )
        self.assertEqual(result.verdict, "blocked")
        self.assertIn("DEAD-02", {m.record.id for m in result.matches})

    def test_unrelated_approach_is_clear(self) -> None:
        result = check_approach(
            self.store, "rename the output folder for the March report"
        )
        self.assertEqual(result.verdict, "clear")
        self.assertEqual(result.matches, [])

    def test_weak_overlap_warns_without_blocking(self) -> None:
        # Shares only the generic word "light" with DEAD-01: related
        # enough to warn, not the failed approach itself.
        result = check_approach(
            self.store, "plot weekly light totals as a bar chart"
        )
        self.assertEqual(result.verdict, "warn")
        self.assertFalse(result.is_blocked)


class TestCorrections(unittest.TestCase):
    def setUp(self) -> None:
        self.store = load_greenlog()

    def test_propagation_finds_decision_referencing_fact02(self) -> None:
        report = propagate_correction(self.store, "FACT-02")
        impacted = {i.record.id for i in report.impacts}
        self.assertIn("DECISION-01", impacted)

    def test_propagation_shows_old_to_new_values(self) -> None:
        report = propagate_correction(self.store, "FACT-02")
        self.assertEqual([r.id for r in report.chain], ["FACT-02", "FACT-02-v2"])
        impact = next(i for i in report.impacts if i.record.id == "DECISION-01")
        self.assertIn("0.98", impact.old_value)
        self.assertIn("1.03", impact.new_value)
        self.assertIn("re-check", impact.action.lower())

    def test_propagation_accepts_new_version_id(self) -> None:
        report = propagate_correction(self.store, "FACT-02-v2")
        self.assertIn("DECISION-01", {i.record.id for i in report.impacts})

    def test_propagation_unknown_fact_is_empty(self) -> None:
        report = propagate_correction(self.store, "FACT-404")
        self.assertEqual(report.chain, [])
        self.assertEqual(report.impacts, [])


class TestHandover(unittest.TestCase):
    def setUp(self) -> None:
        self.store = load_greenlog()
        self.memo = generate_handover(self.store)

    def test_memo_contains_open_sensor3_item(self) -> None:
        self.assertIn("sensor 3 drift", self.memo.lower())

    def test_memo_has_required_sections(self) -> None:
        for heading in (
            "## Goal", "## Done", "## Open questions", "## Risks",
            "## Key facts (current versions)", "## Conventions to follow",
            "## Dead ends — do not retry", "## Decisions",
        ):
            self.assertIn(heading, self.memo)

    def test_memo_shows_current_fact_versions(self) -> None:
        self.assertIn("90 seconds", self.memo)
        self.assertIn("1.03", self.memo)
        self.assertIn("superseded", self.memo.lower())


class TestTokens(unittest.TestCase):
    def setUp(self) -> None:
        self.store = load_greenlog()

    def test_estimator_is_chars_over_four(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("abcd"), 1)
        self.assertEqual(estimate_tokens("abcde"), 2)

    def test_memory_context_cheaper_than_full_history(self) -> None:
        comparison = compare_context_assembly(
            self.store,
            "clean February logs",
            proposed_approach="fill missing light values with the daily mean",
        )
        self.assertLess(
            comparison.memory_tokens, comparison.full_history_tokens
        )
        self.assertGreater(comparison.saving_pct, 0)
        self.assertIn("estimate", comparison.explain().lower())

    def test_memory_context_excludes_superseded_values(self) -> None:
        comparison = compare_context_assembly(self.store, "clean February logs")
        self.assertIn("90 seconds", comparison.memory_text)
        self.assertNotIn("Sampling interval is 60 seconds", comparison.memory_text)
        # The full-history dump, by contrast, still carries the stale value.
        self.assertIn("Sampling interval is 60 seconds", comparison.full_history_text)

    def test_memory_context_carries_guard_warning(self) -> None:
        comparison = compare_context_assembly(
            self.store,
            "clean February logs",
            proposed_approach="fill missing light values with the daily mean",
        )
        self.assertIn("blocked", comparison.memory_text.lower())
        self.assertIn("DEAD-01", comparison.memory_text)


@unittest.skipUnless(
    _MEKO_BACKEND or os.environ.get("LABMEMORY_MEKO_TESTS") == "1",
    "Meko integration tests need a local Meko (set LABMEMORY_BACKEND=meko)",
)
class TestMekoIntegration(unittest.TestCase):
    """MekoStore against a live local Meko: round-trip, enumeration,
    cross-agent correction semantics, guard calibration, context parts."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.store = load_greenlog()
        cls.payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))

    def test_greenlog_roundtrip_field_equality(self) -> None:
        store = load_greenlog()
        if _CLOUD_BACKEND:
            self.addCleanup(_restore_class_seed)
        expected = {
            raw["id"]: MemoryRecord.from_dict(raw).to_dict()
            for raw in self.payload["records"]
        }
        actual = {r.id: r.to_dict() for r in store.list_all()}
        self.assertEqual(actual, expected)
        if _CLOUD_BACKEND:
            # Cloud has no keep-as-memory: canonical records must stay
            # in memory search (never promoted away by add()).
            hits = store.search("sampling interval seconds", kind="fact")
            self.assertIn("FACT-01-v2", {h.record.id for h in hits})
        else:
            # Canonical records are kept on add: none may sit in learnings.
            learning_text = json.dumps(store.learnings())
            for record_id in expected:
                self.assertNotIn(f"[LabMemory {record_id}]", learning_text)

    def test_metadata_roundtrip(self) -> None:
        meta = self.store.metadata_for("DEAD-01")
        self.assertIsNotNone(meta)
        self.assertEqual(meta["labmemory_id"], "DEAD-01")
        self.assertEqual(meta["labmemory_kind"], "dead_end")
        self.assertEqual(meta["labmemory_tags"], ["missing-data", "mean-fill", "imputation"])
        self.assertEqual(meta["labmemory_references"], ["CONV-02"])
        self.assertEqual(meta["labmemory_version"], 1)
        meta_v2 = self.store.metadata_for("FACT-02-v2")
        self.assertEqual(meta_v2["labmemory_supersedes"], "FACT-02")
        self.assertEqual(meta_v2["labmemory_version"], 2)

    def test_enumeration_beyond_twenty(self) -> None:
        store = _new_meko_store()
        if _CLOUD_BACKEND:
            self.addCleanup(_restore_class_seed)
        for index in range(25):
            store.add(MemoryRecord(
                id=f"ENUM-{index:02d}", kind="fact",
                title=f"Enumeration probe {index}",
                body=f"Synthetic enumeration record {index}.",
                created_by="test",
            ))
        records = store.list_all()
        self.assertEqual(len(records), 25)
        self.assertEqual(
            [r.id for r in records], [f"ENUM-{i:02d}" for i in range(25)]
        )

    def test_cross_agent_update_semantics_and_supersede(self) -> None:
        from labmemory.meko_adapter import MekoError

        other = MekoStore(
            self.store.datapack_id,
            agent_id="labmemory:test-other-agent",
            backend="cloud" if _CLOUD_BACKEND else "local",
        )
        _meko_stores.append(other)
        memory_uuid = self.store.uuid_for("FACT-01-v2")
        self.assertIsNotNone(memory_uuid)
        if _CLOUD_BACKEND:
            # Measured cloud difference (2026-12-21): memory_update is
            # not writer-isolated; a second agent_id under the same
            # account can replace text and the change persists.
            # LabMemory still never edits in place. Capture the record
            # first: the foreign edit strips the text marker.
            from labmemory.meko_adapter import _record_text

            original = self.store.get("FACT-01-v2")
            self.assertIsNotNone(original)
            other._tool(
                "memory_update",
                {
                    "memory_id": memory_uuid,
                    "text": "cross-agent edit attempt",
                    "conversation_id": other.conversation_id,
                    "datapack_id": other.datapack_id,
                    "agent_id": other.agent_id,
                },
            )
            raw = self.store._tool(
                "memory_get_by_id",
                {
                    "memory_id": memory_uuid,
                    "conversation_id": self.store.conversation_id,
                    "datapack_id": self.store.datapack_id,
                    "agent_id": self.store.agent_id,
                },
            )
            self.assertIn("cross-agent edit attempt", raw.get("memory", ""))
            # The record is hidden from enumeration (marker stripped)
            # but get() recovers it via the known UUID + metadata.
            recovered = self.store.get("FACT-01-v2")
            self.assertIsNotNone(recovered)
            self.assertEqual(recovered.id, "FACT-01-v2")
            # Restore canonical text so later tests see the record.
            self.store._tool(
                "memory_update",
                {
                    "memory_id": memory_uuid,
                    "text": _record_text(original),
                    "conversation_id": self.store.conversation_id,
                    "datapack_id": self.store.datapack_id,
                    "agent_id": self.store.agent_id,
                },
            )
        else:
            with self.assertRaises(MekoError) as ctx:
                other._tool(
                    "memory_update",
                    {
                        "memory_id": memory_uuid,
                        "text": "cross-agent edit attempt",
                        "conversation_id": other.conversation_id,
                        "datapack_id": other.datapack_id,
                        "agent_id": other.agent_id,
                    },
                )
            self.assertEqual(ctx.exception.code, "not_found")
        corrected = other.supersede("FACT-01-v2", MemoryRecord(
            id="FACT-01-v3", kind="fact",
            title="Sampling interval is 90 seconds (confirmed)",
            body="Cross-agent correction written by a second agent identity.",
            created_by="agent-b",
        ))
        self.assertEqual(corrected.version, 3)
        self.assertEqual(self.store.current_version("FACT-01").id, "FACT-01-v3")
        self.assertEqual(self.store.get("FACT-01-v2").status, "superseded")

    def test_guard_calibration_on_meko_scores(self) -> None:
        cases = [
            ("blocked", "fill missing light values with the daily mean"),
            ("blocked", "replace gaps in light readings using average values for each day"),
            ("blocked", "merge all logs with one pandas merge"),
            ("blocked", "parse timestamps in local timezone"),
            ("warn", "plot weekly light totals as a bar chart"),
            ("warn", "summarize missing data counts by sensor"),
            ("clear", "process February files in batches and mark gaps with -999"),
            ("clear", "rename the output folder for the March report"),
        ]
        for expected, approach in cases:
            with self.subTest(approach=approach):
                self.assertEqual(check_approach(self.store, approach).verdict, expected)

    def test_artifact_roundtrip(self) -> None:
        payload = b"# Handover\n\nSynthetic artifact body.\n"
        put = self.store.put_artifact("handover-test.md", payload)
        content_hash = put.get("content_hash") or put.get("artifact", {}).get("content_hash")
        self.assertTrue(content_hash, put)
        self.assertEqual(self.store.get_artifact(content_hash), payload)

    def test_decision_trace_and_metrics(self) -> None:
        self.store.log_decision_trace(
            task="calibration test",
            decision="keep 5-sigma threshold",
            plan=["search memory", "check guard", "record decision"],
            reasoning="FACT-02-v2 confirms coefficient 1.03.",
            seed=f"test-trace-{os.getpid()}",
        )
        # Cloud conversation messages ingest asynchronously (~seconds).
        deadline = time.time() + 30
        conversation = {}
        while time.time() < deadline:
            conversation = self.store.conversation(include_messages=True)
            if "keep 5-sigma" in json.dumps(conversation):
                break
            time.sleep(2)
        self.assertIn("keep 5-sigma", json.dumps(conversation))
        metrics = self.store.metrics()
        self.assertIn("searches", json.dumps(metrics).lower())
        if _CLOUD_BACKEND:
            # Cloud trace evidence: context_search populates the
            # self-learning query log; token usage records cleanly.
            self.store.context_search("calibration coefficient spike threshold")
            deadline = time.time() + 30
            calls = {}
            while time.time() < deadline:
                calls = self.store.calls()
                if isinstance(calls, dict) and calls.get("total", 0) >= 1:
                    break
                time.sleep(2)
            self.assertGreaterEqual(calls.get("total", 0), 1)
            usage = self.store.track_token_usage(
                name="test-trace", input_tokens=10, output_tokens=5,
                model="test",
            )
            self.assertTrue(usage.get("recorded"))
        else:
            calls = self.store.calls(agent=self.store.agent_id)
            self.assertIn("memory_search", json.dumps(calls))

    def test_knowledge_upload_and_search(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "greenlog-standards-test.md"
            doc.write_text(
                "# GreenLog standards\n\n## Gap encoding\n\n"
                "Convention TESTQUARTZ-991: missing sensor values MUST be "
                "encoded as -999 and never interpolated.\n",
                encoding="utf-8",
            )
            info = self.store.upload_knowledge_file(doc)
        self.assertEqual(info.get("status", {}).get("state"), "completed")
        hits = self.store.search_knowledge("TESTQUARTZ-991 gap encoding -999")
        self.assertIn("TESTQUARTZ-991", json.dumps(hits))

    def test_correction_learning_promotion_keeps_canonical(self) -> None:
        store = load_greenlog()
        if _CLOUD_BACKEND:
            self.addCleanup(_restore_class_seed)
        report = propagate_correction(store, "FACT-02")
        result = store.promote_correction_summary(report)
        self.assertTrue(result["memory_uuid"])
        # Canonical fact remains in private memory search after promotion.
        hits = store.search("calibration coefficient 1.03", kind="fact")
        self.assertIn("FACT-02-v2", {h.record.id for h in hits})
        # The promoted lesson is retrievable as shared knowledge.
        kb_hits = store.search_knowledge("calibration coefficient corrected 0.98 1.03")
        self.assertIn("FACT-02", json.dumps(kb_hits))


if __name__ == "__main__":
    unittest.main()
