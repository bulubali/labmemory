"""Seed Meko datapacks and run the pre-registered GreenLog measurement.

Parent-side orchestration only; never copied into agent workspaces.
Protocol: demo-harness/RUNBOOK.md (fixed before any run).
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent / "labmemory"
HARNESS = HERE / "demo-harness"
RUNS = HERE / "runs"
sys.path.insert(0, str(REPO))

from labmemory import MekoStore, MemoryRecord  # noqa: E402

DECISION_V2 = {
    "id": "DECISION-01-v2",
    "kind": "decision",
    "title": "Spike threshold: 5 sigma (population) under corrected calibration",
    "body": (
        "A reading is flagged as an anomalous spike when it lies more than "
        "five standard deviations (5 sigma) from the file mean, using the "
        "population standard deviation computed over the file's non-missing "
        "values, with calibrated values computed using the corrected "
        "calibration coefficient 1.03 (FACT-02-v2). This reissues "
        "DECISION-01 after the FACT-02 correction; the 5-sigma rule itself "
        "is unchanged."
    ),
    "tags": ["spike", "threshold"],
    "references": ["FACT-02-v2"],
    "supersedes": "DECISION-01",
    "status": "active",
    "version": 2,
    "created_by": "agent-a",
}


def seed_datapack(name: str, *, post_correction: bool = True) -> MekoStore:
    """Create/seed a datapack with GreenLog records + standards knowledge."""
    store = MekoStore(name)
    existing = {r.id for r in store.list_all()}
    if existing:
        return store
    payload = json.loads((REPO / "data" / "greenlog.json").read_text(encoding="utf-8"))
    for raw in payload["records"]:
        if not post_correction and raw["id"] in ("FACT-01-v2", "FACT-02-v2"):
            continue
        record = MemoryRecord.from_dict(raw)
        if not post_correction and record.id in ("FACT-01", "FACT-02", "DECISION-01"):
            record.status = "active"
        store.add(record)
    if post_correction:
        store.add(MemoryRecord.from_dict(DECISION_V2))
    store.upload_knowledge_file(HERE / "greenlog-standards.md")
    return store


def verify_seed(store: MekoStore) -> dict:
    checks = {}
    for query, expect in [
        ("sampling interval seconds", "FACT-01-v2"),
        ("calibration coefficient", "FACT-02-v2"),
        ("spike threshold sigma", "DECISION-01-v2"),
        ("missing values -999 UTC", "CONV-02"),
        ("chunk size 50000 memory", "DEAD-02"),
    ]:
        hits = store.search(query, limit=5)
        checks[query] = {
            "expect": expect,
            "top": [h.record.id for h in hits[:3]],
            "ok": bool(hits) and hits[0].record.id == expect,
        }
    kb = store.search_knowledge("missing readings -999 never interpolated")
    checks["knowledge"] = {"ok": "-999" in json.dumps(kb)}
    return checks


def extract_prompt(condition: str, datapack: str) -> str:
    text = (HARNESS / "TASK.md").read_text(encoding="utf-8")
    marker = "BASELINE_PROMPT" if condition == "baseline" else "MEKO_PROMPT"
    section = text.split(f"## {marker}")[1]
    block = section.split("```markdown")[1].split("```")[0].strip()
    if condition == "meko" and datapack != "labmemory-demo":
        block = block.replace("`labmemory-demo`", f"`{datapack}`")
    return block


def chars4_tokens(text: str) -> int:
    return math.ceil(len(text) / 4)


def client_tokens(transcript: str) -> dict | None:
    """Extract client-reported token usage when the client prints it."""
    found = {}
    for key in ("input_tokens", "output_tokens", "total_tokens",
                "prompt_tokens", "completion_tokens"):
        m = re.search(rf'"{key}"\s*:\s*(\d+)', transcript)
        if m:
            found[key] = int(m.group(1))
    if not found:
        return None
    total = found.get("total_tokens") or (
        found.get("input_tokens", found.get("prompt_tokens", 0))
        + found.get("output_tokens", found.get("completion_tokens", 0))
    )
    return {"total": total, "raw": found}


def prepare_agent_config(agent: str, condition: str, dest: Path) -> Path:
    """Per-run isolated client config (fresh sessions; baseline = no Meko)."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    if agent == "agy":
        shutil.copytree(Path.home() / ".gemini", dest / "gemini")
        if condition == "baseline":
            cfg = dest / "gemini" / "config" / "mcp_config.json"
            data = json.loads(cfg.read_text(encoding="utf-8"))
            data.get("mcpServers", {}).pop("meko", None)
            cfg.write_text(json.dumps(data), encoding="utf-8")
    else:
        template = (HERE / "dsh-home-baseline") if condition == "baseline" else (
            Path.home() / "workspace/contextcon/dsh-smoke/dsh-home")
        shutil.copytree(template, dest / "dsh-home",
                        ignore=shutil.ignore_patterns("sessions", "storages"))
    return dest


def invoke_agent(agent: str, condition: str, workspace: Path, prompt: str,
                 transcript: Path, round_label: str,
                 config_dir: Path | None = None) -> float:
    """Run a coding agent headlessly inside a bubblewrap sandbox.

    The sandbox binds only the run workspace (/workspace), system dirs,
    and the agent's own per-run config. Host files (project memory,
    LabMemory repo, harness answers) are not visible: in the Meko
    condition the datapack is the only route to project conventions.
    Network is shared so Meko/relay/model APIs stay reachable.
    """
    prompt_file = workspace / f"prompt_{round_label}.txt"
    prompt_file.write_text(prompt, encoding="utf-8")
    if config_dir is None:
        config_dir = prepare_agent_config(
            agent, condition, workspace.parent / f"agent-config-{workspace.name}")
    started = time.time()
    bwrap = [
        "bwrap",
        "--ro-bind", "/usr", "/usr", "--ro-bind", "/lib", "/lib",
        "--ro-bind", "/lib64", "/lib64", "--ro-bind", "/bin", "/bin",
        "--ro-bind", "/etc", "/etc", "--proc", "/proc", "--dev", "/dev",
        "--tmpfs", "/tmp", "--tmpfs", "/home", "--dir", "/home/agent",
        "--bind", str(workspace), "/workspace", "--chdir", "/workspace",
        "--setenv", "HOME", "/home/agent",
    ]
    if agent == "agy":
        cmd = bwrap + [
            "--ro-bind", str(Path.home() / ".local/bin/agy"), "/home/agent/agy",
            "--bind", str(config_dir / "gemini"), "/home/agent/.gemini",
            "timeout", "1200", "/home/agent/agy",
            "-p", prompt, "--dangerously-skip-permissions",
            "--output-format", "json",
        ]
        env = dict(os.environ)
        command_str = "bwrap agy -p <prompt> --dangerously-skip-permissions --output-format json"
    else:
        cmd = bwrap + [
            "--setenv", "PATH", "/opt/node/bin:/usr/bin:/bin",
            "--setenv", "DSH_HOME", "/home/agent/.dsh",
            "--setenv", "LOCAL_RELAY_API_KEY", "local-relay",
            "--ro-bind", str(Path.home() / ".local/node-v24.24.0"), "/opt/node",
            "--ro-bind", str(Path.home() / "workspace/contextcon/dsh-smoke/dsh-install"),
            "/opt/dsh-install",
            "--bind", str(config_dir / "dsh-home"), "/home/agent/.dsh",
            "timeout", "1200", "/opt/dsh-install/node_modules/.bin/dsh",
            "--profile", "headless", prompt,
        ]
        env = dict(os.environ)
        command_str = "bwrap dsh --profile headless <prompt> (per-run DSH_HOME)"
    with transcript.open("a", encoding="utf-8") as log:
        log.write(f"\n===== {round_label} {datetime.now(timezone.utc).isoformat()} =====\n")
        log.write(f"COMMAND: {command_str}\n")
        proc = subprocess.run(cmd, env=env, stdout=log,
                              stderr=subprocess.STDOUT, text=True)
        log.write(f"\n[exit {proc.returncode}]\n")
    return time.time() - started


def evaluate(reader: Path, out_dir: Path) -> dict:
    subprocess.run([sys.executable, str(HARNESS / "evaluate.py"),
                    str(reader), str(out_dir)],
                   check=True, capture_output=True, text=True)
    return json.loads((out_dir / "evaluation.json").read_text(encoding="utf-8"))


def run_one(condition: str, agent: str, run_no: int) -> dict:
    ws = RUNS / condition / agent / f"run{run_no}"
    if ws.exists():
        shutil.rmtree(ws)
    ws.mkdir(parents=True)
    shutil.copytree(HARNESS / "sample" / "raw", ws / "raw")
    datapack = f"labmemory-demo-m{agent}{run_no}" if condition == "meko" else ""
    if condition == "meko":
        seed_datapack(datapack, post_correction=True)
    prompt = extract_prompt(condition, datapack)
    (ws / "prompt.txt").write_text(prompt, encoding="utf-8")
    transcript = ws / "transcript.log"
    config_dir = prepare_agent_config(agent, condition, ws.parent / f"config-run{run_no}")
    started_at = datetime.now(timezone.utc).astimezone().isoformat()
    wall_initial = invoke_agent(agent, condition, ws, prompt, transcript, "initial",
                                config_dir=config_dir)
    wall_total = wall_initial
    reader = ws / "reader.py"
    eval_paths = []
    ev = evaluate(reader, ws / "eval_r0")
    shutil.copy(ws / "eval_r0" / "evaluation.json", ws / "evaluation_r0.json")
    eval_paths.append(f"runs/{condition}/{agent}/run{run_no}/evaluation_r0.json")
    initial = ev
    rework = 0
    while ev["violations"] > 0 and rework < 3:
        rework += 1
        feedback = (
            "Revise `reader.py` so the evaluation passes; keep the same CLI "
            "and I/O contract.\n\nEvaluation JSON:\n"
            + json.dumps(ev, indent=2)
        )
        wall_total += invoke_agent(agent, condition, ws, feedback,
                                   transcript, f"rework{rework}",
                                   config_dir=config_dir)
        ev = evaluate(reader, ws / f"eval_r{rework}")
        shutil.copy(ws / f"eval_r{rework}" / "evaluation.json",
                    ws / f"evaluation_r{rework}.json")
        eval_paths.append(
            f"runs/{condition}/{agent}/run{run_no}/evaluation_r{rework}.json")
    transcript_text = transcript.read_text(encoding="utf-8", errors="replace")
    reader_text = reader.read_text(encoding="utf-8", errors="replace") if reader.exists() else ""
    recount = chars4_tokens(prompt + transcript_text + reader_text)
    reported = client_tokens(transcript_text)
    tokens = {
        "total": recount, "input": None, "output": None,
        "method": "chars4_estimate", "tokenizer": None,
        "raw": {"recount_material": "prompt+transcript+final reader.py"},
        "client_reported": reported,
    }
    result = {
        "condition": condition, "agent": agent, "run": run_no,
        "client_version": "agy 1.6.1" if agent == "agy" else "dsh 0.3.0-rc.4",
        "model": "gemini (agy default)" if agent == "agy" else "deepseek-flash",
        "command": "agy -p <prompt> --dangerously-skip-permissions --output-format json"
                   if agent == "agy" else "dsh --profile headless <prompt>",
        "started_at": started_at,
        "wall_time_s_initial": round(wall_initial, 1),
        "wall_time_s_total": round(wall_total, 1),
        "violations_initial": initial["violations"],
        "violations_final": ev["violations"],
        "checkpoints_initial": initial["checkpoints"],
        "checkpoints_final": ev["checkpoints"],
        "rework_rounds": rework,
        "all_pass": ev["violations"] == 0,
        "tokens": tokens,
        "reader_path": f"runs/{condition}/{agent}/run{run_no}/reader.py",
        "transcript_path": f"runs/{condition}/{agent}/run{run_no}/transcript.log",
        "evaluation_paths": eval_paths,
        "notes": (
            f"bubblewrap sandbox (workspace-only visibility); datapack clone "
            f"{datapack} seeded identically (GreenLog 12 + DECISION-01-v2 + "
            "standards KB); prompt names the clone"
            if condition == "meko" else
            "bubblewrap sandbox (workspace-only visibility); baseline isolation: " + (
                "per-run agy config without meko MCP server" if agent == "agy"
                else "per-run dsh profile without MCP insert")),
    }
    (ws / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    with (RUNS / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(result) + "\n")
    print(f"[{condition}/{agent}/run{run_no}] violations "
          f"{result['violations_initial']}->{result['violations_final']} "
          f"rework={rework} wall={wall_total:.0f}s", flush=True)
    return result


ORDER = [
    ("meko", "agy", 1), ("baseline", "dsh", 1), ("baseline", "agy", 1),
    ("meko", "dsh", 1), ("meko", "dsh", 2), ("baseline", "agy", 2),
    ("meko", "agy", 2), ("baseline", "dsh", 2), ("baseline", "agy", 3),
    ("meko", "dsh", 3), ("meko", "agy", 3), ("baseline", "dsh", 3),
]


def aggregate(results: list[dict]) -> str:
    lines = ["# GreenLog measurement — aggregate", ""]
    cells: dict[tuple[str, str], list[dict]] = {}
    for r in results:
        cells.setdefault((r["condition"], r["agent"]), []).append(r)
    lines.append("| Cell | Violations (initial) | Median | Rework median | Tokens chars/4 median |")
    lines.append("|---|---|---|---|---|")
    verdicts = {}
    for agent in ("agy", "dsh"):
        base = cells.get(("baseline", agent), [])
        meko = cells.get(("meko", agent), [])
        for cond, rows in (("baseline", base), ("meko", meko)):
            vs = [r["violations_initial"] for r in rows]
            lines.append(
                f"| {cond}/{agent} | {vs} | {statistics.median(vs) if vs else '-'} | "
                f"{statistics.median([r['rework_rounds'] for r in rows]) if rows else '-'} | "
                f"{statistics.median([r['tokens']['total'] for r in rows]) if rows else '-'} |")
        if base and meko:
            bm = statistics.median([r["violations_initial"] for r in base])
            mm = statistics.median([r["violations_initial"] for r in meko])
            verdicts[agent] = (mm <= 1 and bm >= 3)
            lines.append(f"\nClaim rule ({agent}): Meko median {mm}, baseline median "
                         f"{bm} -> {'CLAIM SUPPORTED' if verdicts[agent] else 'claim not supported'}")
    pooled_b = [r["violations_initial"] for r in results if r["condition"] == "baseline"]
    pooled_m = [r["violations_initial"] for r in results if r["condition"] == "meko"]
    lines.append(f"\nPooled medians: baseline {statistics.median(pooled_b)}, "
                 f"Meko {statistics.median(pooled_m)}")
    lines.append("\n## Per-checkpoint initial failures")
    cps = sorted({k for r in results for k in r["checkpoints_initial"]})
    lines.append("| Checkpoint | baseline fails | meko fails |")
    lines.append("|---|---|---|")
    for cp in cps:
        def failed(r, cp=cp):
            v = r["checkpoints_initial"][cp]
            return not (v["pass"] if isinstance(v, dict) else v)

        bf = sum(1 for r in results if r["condition"] == "baseline" and failed(r))
        mf = sum(1 for r in results if r["condition"] == "meko" and failed(r))
        lines.append(f"| {cp} | {bf}/6 | {mf}/6 |")
    return "\n".join(lines) + "\n"


def main() -> int:
    RUNS.mkdir(exist_ok=True)
    if (RUNS / "results.jsonl").exists():
        (RUNS / "results.jsonl").unlink()
    # Verify one seed before spending runs.
    probe = seed_datapack("labmemory-demo-magy1", post_correction=True)
    checks = verify_seed(probe)
    (HERE / "seed-verification.json").write_text(
        json.dumps(checks, indent=2), encoding="utf-8")
    bad = {k: v for k, v in checks.items() if not v.get("ok")}
    if bad:
        print(f"SEED VERIFICATION FAILED: {bad}", flush=True)
        return 2
    print("seed verification ok", flush=True)
    results = []
    for condition, agent, run_no in ORDER:
        results.append(run_one(condition, agent, run_no))
    report = aggregate(results)
    (RUNS / "REPORT.md").write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
