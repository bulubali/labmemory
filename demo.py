#!/usr/bin/env python3
"""LabMemory end-to-end demo on the synthetic GreenLog dataset.

Three agents, one shared memory, no shared chat history:

- Agent A works a first round: records conventions, tries a mean-fill
  approach, watches it fail, records the dead end, corrects two facts,
  and writes a handover.
- Agent B cold-starts on "clean February logs" with only the memory
  store: the dead-end guard blocks the mean-fill idea, current fact
  versions (v2) are retrieved, and the token cost of memory-retrieved
  context is compared against a full-history dump.
- Agent C reads the generated handover memo and picks up the open
  "sensor 3 drift" item.

All data is synthetic (see data/greenlog.json, which carries the same
GreenLog records as a loadable snapshot). Run: python3 demo.py
"""

from __future__ import annotations

import sys

from labmemory import (
    InMemoryStore,
    MemoryRecord,
    check_approach,
    compare_context_assembly,
    generate_handover,
    propagate_correction,
)


def banner(title: str) -> None:
    print()
    print("=" * 72)
    print(title)
    print("=" * 72)


def agent_a(store: InMemoryStore) -> None:
    banner("AGENT A — first working round (January logs)")

    print("A records the project conventions:")
    store.add(MemoryRecord(
        id="CONV-01", kind="convention",
        title="Raw logs are read-only; results go to clean/",
        body="Raw log files are named raw/YYYYMMDD_sensorNN.csv and are "
             "read-only. Cleaning output is written to clean/. Never "
             "overwrite anything under raw/.",
        tags=["file-layout", "raw-data"], created_by="agent-a",
    ))
    store.add(MemoryRecord(
        id="CONV-02", kind="convention",
        title="Timestamps in UTC; missing values marked -999, never interpolated",
        body="All timestamps are stored and parsed in UTC. Missing values "
             "are marked -999. Interpolation or filling of missing values "
             "is not allowed.",
        tags=["timestamps", "utc", "missing-data"], created_by="agent-a",
    ))
    store.add(MemoryRecord(
        id="CONV-03", kind="convention",
        title="Type annotations required; random seed fixed at 42",
        body="All code carries type annotations. Every random process uses "
             "the fixed seed 42 so runs are reproducible.",
        tags=["code-style", "reproducibility"], created_by="agent-a",
    ))
    print("  CONV-01, CONV-02, CONV-03 stored.")

    print("\nA checks a first idea for handling missing light values:")
    idea = "fill missing light values with the daily mean"
    result = check_approach(store, idea)
    print(f"  Guard verdict before any dead end exists: {result.verdict}")
    print("  A tries it. Synthetic outcome: night readings (true value 0) "
          "are systematically inflated by the daily mean. The approach fails.")

    print("\nA records the failure as a dead end, plus two more from the round:")
    store.add(MemoryRecord(
        id="DEAD-01", kind="dead_end",
        title="Daily-mean fill for missing light values — abandoned",
        body="Filling missing light values with the daily mean systematically "
             "inflated night-time readings (true night values are 0). "
             "Conclusion: mean fill is abandoned; missing values stay "
             "marked -999 per CONV-02.",
        tags=["missing-data", "mean-fill", "imputation"],
        created_by="agent-a", references=["CONV-02"],
    ))
    store.add(MemoryRecord(
        id="DEAD-02", kind="dead_end",
        title="One-shot pandas merge of all logs — out of memory",
        body="Merging the full log set in a single pandas merge exceeded the "
             "8 GB memory limit. Conclusion: read in chunks with "
             "chunksize=50000 instead.",
        tags=["pandas", "merge", "memory", "chunked-read"], created_by="agent-a",
    ))
    store.add(MemoryRecord(
        id="DEAD-03", kind="dead_end",
        title="Local-timezone timestamp parsing — 1h shift on DST days",
        body="Parsing timestamps in local time shifted readings by 1 hour on "
             "daylight-saving switch days. Conclusion: parse everything as "
             "UTC (see CONV-02).",
        tags=["timestamps", "timezone", "dst", "utc"],
        created_by="agent-a", references=["CONV-02"],
    ))

    print("\nThe same idea is now guarded:")
    result = check_approach(store, idea)
    print("  " + result.explain().replace("\n", "\n  "))
    assert result.is_blocked, "guard should block the recorded dead end"

    print("\nA records the working facts and a decision that uses them:")
    store.add(MemoryRecord(
        id="FACT-01", kind="fact",
        title="Sampling interval is 60 seconds",
        body="Sensor sampling interval assumed to be 60 seconds, based on "
             "the initial project brief.",
        tags=["sampling", "sensor-config"], created_by="agent-a",
    ))
    store.add(MemoryRecord(
        id="FACT-02", kind="fact",
        title="Calibration coefficient is 0.98",
        body="Light-sensor calibration coefficient 0.98, from the first "
             "calibration run.",
        tags=["calibration", "sensor-config"], created_by="agent-a",
    ))
    store.add(MemoryRecord(
        id="DECISION-01", kind="decision",
        title="Anomaly spike threshold provisionally set to 5 sigma",
        body="Anomaly spikes are flagged above 5 sigma, pending review. "
             "Rationale: DEAD-01 showed naive filling corrupts night data, "
             "so spikes must be flagged rather than smoothed; the 5-sigma "
             "level was computed with the calibration coefficient from "
             "FACT-02 (0.98). If FACT-02 changes, this threshold must be "
             "recomputed.",
        tags=["anomaly", "threshold"], created_by="agent-a",
        references=["DEAD-01", "FACT-02"],
    ))

    print("\nA then corrects both facts (old versions kept, marked superseded):")
    store.supersede("FACT-01", MemoryRecord(
        id="FACT-01-v2", kind="fact",
        title="Sampling interval is 90 seconds",
        body="Corrected: the actual sampling interval is 90 seconds, per "
             "the (fictional) device manual, page 4. Supersedes FACT-01 "
             "(60 seconds), which was wrong.",
        tags=["sampling", "sensor-config"], created_by="agent-a",
    ))
    store.supersede("FACT-02", MemoryRecord(
        id="FACT-02-v2", kind="fact",
        title="Calibration coefficient is 1.03",
        body="Corrected: re-measurement showed the old coefficient 0.98 was "
             "derived from a faulty reference source. The calibration "
             "coefficient is 1.03. Supersedes FACT-02.",
        tags=["calibration", "sensor-config"], created_by="agent-a",
    ))
    print("  FACT-01: 60s -> 90s (FACT-01-v2). FACT-02: 0.98 -> 1.03 (FACT-02-v2).")

    print("\nCorrection propagation — what did the FACT-02 correction invalidate?")
    report = propagate_correction(store, "FACT-02")
    print("  " + report.explain().replace("\n", "\n  "))
    assert any(i.record.id == "DECISION-01" for i in report.impacts), \
        "DECISION-01 must be flagged for re-check"

    print("\nA re-checks DECISION-01 under coefficient 1.03: the 5-sigma "
          "threshold still stands (synthetic re-derivation), and the "
          "decision is re-issued against the current fact version:")
    store.supersede("DECISION-01", MemoryRecord(
        id="DECISION-01-v2", kind="decision",
        title="Anomaly spike threshold set to 5 sigma (re-checked under FACT-02-v2)",
        body="Anomaly spikes are flagged above 5 sigma. Re-derived after "
             "the FACT-02 correction: computed with calibration coefficient "
             "1.03 (FACT-02-v2). Rationale unchanged from DECISION-01: "
             "DEAD-01 showed naive filling corrupts night data, so spikes "
             "are flagged, not smoothed.",
        tags=["anomaly", "threshold"], created_by="agent-a",
        references=["DEAD-01", "FACT-02-v2"],
    ))
    print("  DECISION-01-v2 stored; DECISION-01 kept as superseded audit trail.")

    print("\nA closes the round with a handover record:")
    store.add(MemoryRecord(
        id="HANDOVER-01", kind="handover",
        title="Handover after January cleaning round",
        body="Goal: clean the January sensor logs\n"
             "Done: chunked reading (chunksize=50000); UTC timestamp "
             "parsing; January logs cleaned to clean/\n"
             "Open questions: anomaly spike threshold not yet finalised; "
             "sensor 3 drift suspected but not yet investigated\n"
             "Risks: sensor 3 may be drifting, which would bias its "
             "February readings if uncorrected",
        tags=["handover", "january"], created_by="agent-a",
        references=["FACT-01-v2", "FACT-02-v2", "DECISION-01-v2"],
    ))
    print(f"  Store now holds {len(store)} records "
          f"({len(store.list_all(include_superseded=False))} active).")


def agent_b(store: InMemoryStore) -> None:
    banner("AGENT B — cold start on 'clean February logs' (memory only)")

    print("B has no chat history. It first proposes the obvious approach:")
    idea = "fill missing light values with the daily mean"
    result = check_approach(store, idea)
    print("  " + result.explain().replace("\n", "\n  "))
    assert result.is_blocked, "guard must block mean-fill for Agent B"
    print("  -> B abandons mean-fill without re-running the failed experiment.")

    print("\nB proposes a compliant approach instead:")
    good = "process February files in batches and mark gaps with -999"
    result = check_approach(store, good)
    print(f"  Guard verdict: {result.verdict}")
    assert result.verdict == "clear", "compliant approach should clear the guard"

    print("\nB retrieves the facts it needs (superseded versions excluded):")
    for query in ("sampling interval", "calibration coefficient"):
        hits = store.search(query, kind="fact", limit=3)
        for hit in hits:
            print(f"  [{hit.record.id}] v{hit.record.version}: "
                  f"{hit.record.title} (relevance {hit.score:.0f})")
    current = store.current_version("FACT-01")
    assert current is not None and current.id == "FACT-01-v2"
    print("  -> B computes with 90s sampling and coefficient 1.03 (v2 values),")
    print("     never seeing the stale 60s / 0.98 as current.")

    print("\nB retrieves standing conventions for the February run:")
    for hit in store.search("UTC missing values raw clean", kind="convention", limit=3):
        print(f"  [{hit.record.id}] {hit.record.title} (relevance {hit.score:.0f})")

    print("\nContext cost: full-history dump vs memory-retrieved briefing:")
    comparison = compare_context_assembly(
        store, "clean February logs", proposed_approach=idea
    )
    print("  " + comparison.explain().replace("\n", "\n  "))
    assert comparison.memory_tokens < comparison.full_history_tokens
    print("\n  Memory-retrieved briefing B actually receives:")
    for line in comparison.memory_text.splitlines():
        print(f"    {line}")


def agent_c(store: InMemoryStore) -> None:
    banner("AGENT C — continues from the handover memo")

    memo = generate_handover(store, project="GreenLog")
    print("C reads the generated handover memo (built from current store state):")
    print()
    for line in memo.splitlines():
        print(f"  {line}")

    assert "sensor 3 drift" in memo.lower(), "memo must carry the open drift item"
    print("\nC picks up the open item 'sensor 3 drift suspected but not yet "
          "investigated' and plans the check using current facts:")
    sampling = store.current_version("FACT-01")
    calibration = store.current_version("FACT-02")
    assert sampling is not None and calibration is not None
    print(f"  1. Pull sensor 3 raw files for January (read-only, per CONV-01).")
    print(f"  2. Recompute expected sample counts with the current sampling "
          f"interval: [{sampling.id}] {sampling.title}.")
    print(f"  3. Apply calibration [{calibration.id}] {calibration.title} and "
          f"compare sensor 3 against its neighbours.")
    print(f"  4. Flag anomalies with the current decision "
          f"[DECISION-01-v2] 5-sigma threshold; record findings as a new "
          f"fact or dead end.")
    print("\nNo context was lost between agents: C started from the memo, "
          "not from A's chat transcript.")


def main() -> int:
    print("LabMemory demo — synthetic GreenLog dataset, three agents, one memory.")
    store = InMemoryStore()
    agent_a(store)
    agent_b(store)
    agent_c(store)
    banner("DEMO COMPLETE")
    print("Dead-end guard blocked a repeated failure, correction propagation")
    print("flagged the dependent decision, and the handover carried the open")
    print("sensor-3 item to a cold-started agent. Token figures above are")
    print("estimates (chars/4 heuristic), not tokenizer counts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
