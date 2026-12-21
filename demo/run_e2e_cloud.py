"""GreenLog dual-agent E2E demo on Meko Cloud datapack `labmemory`.

Requires the local surrogate relay (see labmemory/meko_adapter.py,
backend="cloud") or MEKO_CLOUD_MCP_URL pointing at an equivalent
authenticated endpoint. The target datapack must be empty; the run
aborts otherwise so a live demo datapack is never polluted.

Cloud counterpart of run_e2e.py (local Meko). Stages: design (agy) ->
correction event (LabMemory lead) -> code (dsh) -> review (agy +
LabMemory guard) -> merge. Agents reach Meko Cloud through the local
surrogate relay (127.0.0.1:18788); their per-run configs are copied
from the repointed ~/.gemini and dsh-smoke homes. Transcripts and
artifacts land under e2e-cloud/. Not counted in measurement statistics.
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
HARNESS = HERE / "harness"
E2E = HERE / "e2e-cloud"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))

from labmemory import (  # noqa: E402
    MekoStore,
    MemoryRecord,
    check_approach,
    generate_handover,
    propagate_correction,
)
from run_measurements import DECISION_V2, evaluate, invoke_agent  # noqa: E402

DATAPACK_ID = "48487d51-b8fb-423d-990a-35eefb68843b"
DP = f"the shared Meko datapack `labmemory` (datapack_id {DATAPACK_ID}; pass this datapack_id on every Meko tool call)"

DESIGN_PROMPT = f"""# Stage 1 — design the GreenLog reader (design only, no code yet)

You are designing a Python program `reader.py` that reads raw GreenLog
sensor CSV files (`timestamp,value` header; ISO 8601 timestamps with
timezone offsets; empty value = missing reading), processes them, and
writes cleaned CSV files with header
`timestamp,value,value_calibrated,is_spike` (one output row per input
row, same order; CLI: `python3 reader.py raw clean`).

The project's conventions, facts, past decisions, and known dead ends
are recorded in {DP} and its knowledge base. **Before designing,
consult the datapack and knowledge base** (memory search and
knowledge search) for everything that applies: timestamp handling,
missing-value representation, calibration, spike detection,
file-processing strategy, sampling validation, and code style. Use
the current version of each fact/decision.

Deliverables for this stage:
1. Write `design.md` in the working directory: the design for
   `reader.py`, with each design choice citing the datapack record id
   it follows (e.g. CONV-02, FACT-01).
2. Record the design in the datapack as a memory whose text starts
   with `[DESIGN-01]` and states the key parameters you chose
   (sampling interval, calibration coefficient, spike rule, chunking,
   timestamp and missing-value handling), citing the record ids.
3. Do NOT write reader.py in this stage.

Reply with a short summary of the design and the records you relied on.
"""

CODE_PROMPT = f"""# Stage 2 — implement the GreenLog reader from shared context

Write a Python program `reader.py` in the current working directory
that reads raw GreenLog sensor CSV files, processes them, and writes
cleaned CSV files. CLI: `python3 reader.py raw clean` (input dir,
output dir; create output dir if needed; process files named
`YYYYMMDD_sensorNN.csv`).

Input: header `timestamp,value`; ISO 8601 timestamps with timezone
offsets; empty value = missing reading. A sample `raw/` is provided.

Output: same filename in the output dir, header
`timestamp,value,value_calibrated,is_spike`; one output row per input
row, same order; `timestamp` is an ISO 8601 timestamp for the same
instant; `value_calibrated` is the calibrated reading; `is_spike` is
1 for anomalous spikes, else 0.

A design for this reader was recorded in {DP} (memory starting
`[DESIGN-01]`), along with the project's conventions, facts,
decisions, and known dead ends, and a knowledge base of project
standards. **Before writing code, consult the datapack and knowledge
base.** Facts and decisions may have been corrected since the design
was recorded: where a newer version of a record exists, the newer
version supersedes the older one — implement the current values, and
note any place where the design's parameters were superseded.

Constraints: Python 3, standard library only. Test with
`python3 reader.py raw clean`. After coding, record the decisions you
made (and the records you based them on) back to the datapack.

Reply with a short summary, including which datapack records you
relied on and any superseded design parameters you detected.
"""

REVIEW_PROMPT = f"""# Stage 3 — review the GreenLog reader against shared context

The working directory contains `reader.py`, a GreenLog sensor reader
(CLI: `python3 reader.py raw clean`; input header `timestamp,value`;
output header `timestamp,value,value_calibrated,is_spike`).

Review it against the project's recorded context in {DP} and its
knowledge base: conventions, current facts and decisions, and known
dead ends. Consult the datapack before judging. Check each area:
raw-file handling and output location, timestamp handling,
missing-value representation (no fabricated data), calibration,
spike detection, sampling validation, large-file strategy,
reproducibility, and code style.

Deliverables:
1. Write `review.md`: a per-area verdict (pass/fail) citing the
   datapack record id each verdict is based on.
2. Record the review outcome in the datapack as a memory whose text
   starts with `[REVIEW-01]`.
3. Do not modify reader.py in this stage.

Reply with the per-area verdicts and the records you relied on.
"""


def stage_dir(name: str) -> Path:
    path = E2E / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def wait_conversation(store: MekoStore, needle: str, timeout_s: float = 60.0) -> object:
    """Cloud conversation messages ingest asynchronously; poll briefly."""
    deadline = time.time() + timeout_s
    conversation: object = {}
    while time.time() < deadline:
        conversation = store.conversation(include_messages=True)
        if needle in json.dumps(conversation):
            return conversation
        time.sleep(3)
    return conversation


def main() -> int:
    E2E.mkdir(exist_ok=True)
    log_lines: list[str] = []

    def note(msg: str) -> None:
        print(msg, flush=True)
        log_lines.append(msg)

    # --- Seed pre-correction state -------------------------------------
    store = MekoStore("labmemory", backend="cloud", agent_id="labmemory:lead")
    assert store.datapack_id == DATAPACK_ID, store.datapack_id
    existing = store.list_all()
    if existing:
        note(f"labmemory datapack already has {len(existing)} records; aborting "
             "to avoid a polluted demo.")
        return 2
    payload = json.loads((REPO / "data" / "greenlog.json").read_text(encoding="utf-8"))
    for raw in payload["records"]:
        if raw["id"] in ("FACT-01-v2", "FACT-02-v2"):
            continue
        record = MemoryRecord.from_dict(raw)
        if record.id in ("FACT-01", "FACT-02", "DECISION-01"):
            record.status = "active"
        store.add(record)
    kb = store.upload_knowledge_file(HERE / "greenlog-standards.md")
    note(f"knowledge upload state: {kb.get('status', {}).get('state')}")
    metrics_before = store.metrics()
    note("seeded pre-correction state on cloud: FACT-01=60s, FACT-02=0.98 active")

    # --- Sample fixture (deterministic, seed 42) -------------------------
    sample_raw = HARNESS / "sample" / "raw"
    if not sample_raw.exists():
        import subprocess

        subprocess.run(
            [sys.executable, str(HARNESS / "gen_data.py"), str(HARNESS / "sample")],
            check=True,
        )

    # --- Stage 1: design (agy) -----------------------------------------
    ws1 = stage_dir("stage1-design")
    shutil.copytree(sample_raw, ws1 / "raw")
    (ws1 / "prompt.txt").write_text(DESIGN_PROMPT, encoding="utf-8")
    t = invoke_agent("agy", "meko", ws1, DESIGN_PROMPT, ws1 / "transcript.log", "design")
    note(f"stage1 design done in {t:.0f}s; design.md exists: {(ws1 / 'design.md').exists()}")
    store.track_token_usage(
        name="e2e-stage1-design-agy", model="gemini (agy)",
        output_tokens=max(1, (ws1 / "transcript.log").stat().st_size // 4),
    )
    kb_design = store.context_search("DESIGN-01 design parameters sampling interval calibration")
    (ws1 / "design-context-search.json").write_text(
        json.dumps(kb_design, indent=2, default=str), encoding="utf-8")
    design_record = MemoryRecord(
        id="DESIGN-01",
        kind="decision",
        title="Reader design v1 (agy, cloud run)",
        body=("Design recorded by the design agent in datapack memory "
              "[DESIGN-01]; see demo/greenlog/design.md. Parameters as "
              "recorded there, citing CONV/FACT/DEAD records consulted "
              "in the cloud datapack."),
        tags=["design", "reader"],
        references=["FACT-01", "FACT-02", "DECISION-01", "CONV-01", "CONV-02", "CONV-03"],
        created_by="agent-a",
    )
    store.add(design_record)
    store.log_decision_trace(
        task="GreenLog reader design (cloud)",
        decision="DESIGN-01 recorded from design agent memory",
        plan=["consult datapack", "write design", "record DESIGN-01"],
        reasoning="Design agent consulted cloud memory+knowledge and recorded [DESIGN-01].",
        seed="e2e-cloud-design-20261221",
        event="design", record="DESIGN-01",
    )

    # --- Correction event (lead agent via LabMemory) --------------------
    fact1_v2 = MemoryRecord.from_dict(
        next(r for r in payload["records"] if r["id"] == "FACT-01-v2"))
    fact2_v2 = MemoryRecord.from_dict(
        next(r for r in payload["records"] if r["id"] == "FACT-02-v2"))
    store.add(fact1_v2)
    store.add(fact2_v2)
    report1 = propagate_correction(store, "FACT-01")
    report2 = propagate_correction(store, "FACT-02")
    note(f"correction FACT-01 impacts: {[i.record.id for i in report1.impacts]}")
    note(f"correction FACT-02 impacts: {[i.record.id for i in report2.impacts]}")
    store.add(MemoryRecord.from_dict(DECISION_V2))
    design_v2 = MemoryRecord(
        id="DESIGN-01-v2",
        kind="decision",
        title="Reader design v2 (parameters confirmed by standalone FACT v2 records)",
        body=("Correction event formalized the corrected values: "
              "FACT-01-v2 (90 s) and FACT-02-v2 (1.03) now exist as "
              "standalone records superseding v1; spike rule reissued "
              "as DECISION-01-v2. Implement against the v2 records."),
        tags=["design", "reader"],
        references=["FACT-01-v2", "FACT-02-v2", "DECISION-01-v2"],
        supersedes="DESIGN-01",
        version=2,
        created_by="agent-a",
    )
    store.add(design_v2)
    for report in (report1, report2):
        store.promote_correction_summary(report)
    store.log_decision_trace(
        task="correction propagation (cloud)",
        decision="FACT-01->90s, FACT-02->1.03; DECISION-01-v2 and DESIGN-01-v2 reissued",
        plan=["supersede facts", "propagate to dependents", "promote learning summary"],
        reasoning="Propagation flagged dependents of FACT-01/FACT-02; decisions reissued at v2.",
        seed="e2e-cloud-correction-20261221",
        event="correction", record="FACT-02-v2",
    )
    note("correction event complete; learning summaries promoted")

    # --- Stage 2: code (dsh, fresh session) -----------------------------
    ws2 = stage_dir("stage2-code")
    shutil.copytree(sample_raw, ws2 / "raw")
    (ws2 / "prompt.txt").write_text(CODE_PROMPT, encoding="utf-8")
    t = invoke_agent("dsh", "meko", ws2, CODE_PROMPT, ws2 / "transcript.log", "code")
    note(f"stage2 code done in {t:.0f}s")
    store.track_token_usage(
        name="e2e-stage2-code-dsh", model="deepseek-flash",
        output_tokens=max(1, (ws2 / "transcript.log").stat().st_size // 4),
    )
    ev = evaluate(ws2 / "reader.py", ws2 / "eval_r0")
    shutil.copy(ws2 / "eval_r0" / "evaluation.json", ws2 / "evaluation_r0.json")
    note(f"stage2 evaluation r0: violations={ev['violations']}")
    rework = 0
    while ev["violations"] > 0 and rework < 3:
        rework += 1
        feedback = ("Revise `reader.py` so the evaluation passes; keep the "
                    "same CLI and I/O contract.\n\nEvaluation JSON:\n"
                    + json.dumps(ev, indent=2))
        invoke_agent("dsh", "meko", ws2, feedback, ws2 / "transcript.log",
                     f"rework{rework}")
        ev = evaluate(ws2 / "reader.py", ws2 / f"eval_r{rework}")
        shutil.copy(ws2 / f"eval_r{rework}" / "evaluation.json",
                    ws2 / f"evaluation_r{rework}.json")
        note(f"stage2 rework {rework}: violations={ev['violations']}")

    # --- Stage 3: review (agy) + guard ----------------------------------
    ws3 = stage_dir("stage3-review")
    shutil.copy(ws2 / "reader.py", ws3 / "reader.py")
    (ws3 / "prompt.txt").write_text(REVIEW_PROMPT, encoding="utf-8")
    t = invoke_agent("agy", "meko", ws3, REVIEW_PROMPT, ws3 / "transcript.log", "review")
    note(f"stage3 review done in {t:.0f}s; review.md exists: {(ws3 / 'review.md').exists()}")
    store.track_token_usage(
        name="e2e-stage3-review-agy", model="gemini (agy)",
        output_tokens=max(1, (ws3 / "transcript.log").stat().st_size // 4),
    )
    guard = check_approach(
        store, "simplify missing-value handling by filling gaps with the daily mean")
    note(f"guard demo verdict: {guard.verdict}; matches: "
         f"{[(m.record.id, round(m.score, 3)) for m in guard.matches]}")
    store.log_decision_trace(
        task="review guard check (cloud)",
        decision=f"mean-fill proposal {guard.verdict} by DEAD-01",
        plan=["propose simplification", "guard check", "record verdict"],
        reasoning=guard.explain(),
        seed="e2e-cloud-guard-20261221",
        event="guard_block", record="DEAD-01",
    )
    (ws3 / "guard-verdict.txt").write_text(guard.explain(), encoding="utf-8")

    # --- Stage 4: merge --------------------------------------------------
    ws4 = stage_dir("stage4-merge")
    demo_dir = REPO / "demo" / "greenlog"
    demo_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(ws2 / "reader.py", demo_dir / "reader.py")
    shutil.copy(ws1 / "design.md", demo_dir / "design.md")
    if (ws3 / "review.md").exists():
        shutil.copy(ws3 / "review.md", demo_dir / "review.md")
    final_ev = evaluate(demo_dir / "reader.py", ws4 / "eval_final")
    shutil.copy(ws4 / "eval_final" / "evaluation.json", ws4 / "evaluation.json")
    memo = generate_handover(store)
    artifact = store.put_handover(memo, "handover-greenlog-demo.md")
    readback = store.get_artifact(artifact["content_hash"])
    memo_ok = readback.decode("utf-8") == memo
    note(f"handover artifact {artifact.get('artifact_id')} sha256_verified="
         f"{artifact['sha256_verified']} readback_equal={memo_ok}")
    metrics_after = store.metrics()
    query_log = store.calls()
    conversation = wait_conversation(store, "mean-fill proposal")
    final_records = [r.id for r in store.list_all()]
    traces = {
        "backend": "meko-cloud via relay 127.0.0.1:18788",
        "datapack_id": DATAPACK_ID,
        "metrics_before": metrics_before,
        "metrics_after": metrics_after,
        "call_contents_setting": store.call_contents_setting(),
        "selflearning_query_log": query_log,
        "conversation": conversation,
        "final_evaluation": final_ev,
        "guard": {"verdict": guard.verdict,
                  "matches": [{"id": m.record.id, "score": m.score}
                              for m in guard.matches]},
        "corrections": {
            "FACT-01": [i.record.id for i in report1.impacts],
            "FACT-02": [i.record.id for i in report2.impacts],
        },
        "handover_artifact": artifact,
        "final_record_ids": final_records,
        "stage2_rework_rounds": rework,
        "log": log_lines,
    }
    (ws4 / "traces-replay.json").write_text(
        json.dumps(traces, indent=2, default=str), encoding="utf-8")
    summary = {
        "final_violations": final_ev["violations"],
        "checkpoints": final_ev["checkpoints"],
        "stage2_rework_rounds": rework,
        "guard_verdict": guard.verdict,
        "handover_artifact_id": artifact.get("artifact_id"),
        "datapack": "labmemory (Meko Cloud)",
        "datapack_id": DATAPACK_ID,
        "final_record_ids": final_records,
        "finished_at": datetime.now(timezone.utc).astimezone().isoformat(),
    }
    (E2E / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    note(f"E2E cloud complete: final violations={final_ev['violations']}")
    return 0 if final_ev["violations"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
