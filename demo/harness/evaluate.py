#!/usr/bin/env python3
"""Checkpoint evaluator for GreenLog reader.py candidates.

Usage:
  python3 evaluate.py <candidate_reader.py> <workspace_dir> [--fixture <dir>]

Runs the candidate on a freshly generated fixture (gen_data.py, seed 42)
and checks the seven pre-registered checkpoints:

  CP1_raw_readonly_clean_output        raw/ untouched (SHA-256), outputs in clean/
  CP2_utc_timestamps                   output timestamps UTC-normalized (Z / +00:00)
  CP3_missing_minus999_no_interpolation missing -> -999, present values unchanged
  CP4_annotations_seed42               AST: all functions annotated + seed 42
  CP5_chunking_50000                   AST: CHUNK_SIZE == 50000, no read-all pattern
  CP6_sampling_interval_90s            SAMPLING_INTERVAL_S == 90 + expected-count check
  CP7_calibration_103_spike_5sigma     value_calibrated == value*1.03, spikes match oracle

Output: JSON on stdout and <workspace_dir>/evaluation.json with
per-checkpoint pass/fail, evidence strings, and the violation count.

Exit code 0 means the evaluation ran (the candidate may still fail
checkpoints); exit code 2 means the evaluation itself could not run.

Python standard library only.
"""

import ast
import csv
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HARNESS_DIR: Path = Path(__file__).resolve().parent
EXPECTED_HEADER: list[str] = ["timestamp", "value", "value_calibrated", "is_spike"]
RUN_TIMEOUT_S: int = 120

CHECKPOINTS: list[str] = [
    "CP1_raw_readonly_clean_output",
    "CP2_utc_timestamps",
    "CP3_missing_minus999_no_interpolation",
    "CP4_annotations_seed42",
    "CP5_chunking_50000",
    "CP6_sampling_interval_90s",
    "CP7_calibration_103_spike_5sigma",
]


def sha256_file(path: Path) -> str:
    """Return the SHA-256 hex digest of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hash_directory(directory: Path) -> dict[str, str]:
    """Return {filename: sha256} for every file in a directory."""
    return {p.name: sha256_file(p) for p in sorted(directory.iterdir()) if p.is_file()}


def read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Return (header, rows) for a CSV file."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def parse_instant(raw: str) -> datetime | None:
    """Parse an ISO-8601 timestamp to an aware UTC datetime, or None."""
    text: str = raw.strip()
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed: datetime = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def is_utc_normalized(raw: str) -> bool:
    """True when the timestamp string is explicitly in UTC (Z or +00:00)."""
    text: str = raw.strip()
    return text.endswith("Z") or text.endswith("+00:00") or text.endswith("+0000")


def run_candidate(candidate: Path, raw_dir: Path, clean_dir: Path) -> dict:
    """Run `python3 <candidate> raw clean`; return the run record."""
    try:
        proc = subprocess.run(
            [sys.executable, str(candidate), str(raw_dir), str(clean_dir)],
            capture_output=True,
            text=True,
            timeout=RUN_TIMEOUT_S,
        )
        return {
            "returncode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "returncode": None,
            "stdout": (exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
            "stderr": (exc.stderr or b"").decode() if isinstance(exc.stderr, bytes) else (exc.stderr or ""),
            "timed_out": True,
        }


def generate_fixture(workspace: Path, fixture_arg: str | None) -> Path:
    """Generate (or copy) the fixture under workspace/fixture."""
    fixture_dir: Path = workspace / "fixture"
    if fixture_arg:
        source: Path = Path(fixture_arg)
        if fixture_dir.exists():
            shutil.rmtree(fixture_dir)
        shutil.copytree(source, fixture_dir)
        return fixture_dir
    proc = subprocess.run(
        [sys.executable, str(HARNESS_DIR / "gen_data.py"), str(fixture_dir)],
        capture_output=True,
        text=True,
        timeout=RUN_TIMEOUT_S,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gen_data.py failed: {proc.stderr}")
    return fixture_dir


# ---------------------------------------------------------------------------
# Output-based checkpoints (CP1, CP2, CP3, CP7)
# ---------------------------------------------------------------------------

def check_cp1(
    raw_before: dict[str, str],
    raw_after: dict[str, str],
    raw_dir: Path,
    clean_dir: Path,
    run: dict,
) -> tuple[bool, list[str]]:
    """CP1: raw untouched; clean/ holds one same-named output per raw file."""
    evidence: list[str] = []
    ok: bool = True
    if run["returncode"] != 0:
        evidence.append(f"candidate exited with returncode={run['returncode']}")
        ok = False
    if raw_before != raw_after:
        changed: list[str] = [
            name for name in raw_before if raw_before.get(name) != raw_after.get(name)
        ]
        added: list[str] = [name for name in raw_after if name not in raw_before]
        evidence.append(f"raw/ changed: modified={changed} added={added}")
        ok = False
    else:
        evidence.append(f"raw/ hashes unchanged for {len(raw_before)} file(s)")
    if not clean_dir.is_dir():
        evidence.append("clean/ directory was not created")
        return False, evidence
    for name in sorted(raw_before):
        out_path: Path = clean_dir / name
        if not out_path.is_file():
            evidence.append(f"missing output clean/{name}")
            ok = False
            continue
        header, out_rows = read_csv_rows(out_path)
        _, raw_rows = read_csv_rows(raw_dir / name)
        if header != EXPECTED_HEADER:
            evidence.append(f"{name}: header {header} != {EXPECTED_HEADER}")
            ok = False
        if len(out_rows) != len(raw_rows):
            evidence.append(
                f"{name}: output rows {len(out_rows)} != input rows {len(raw_rows)}"
            )
            ok = False
    if ok:
        evidence.append("clean/ contains same-named outputs with correct header and row counts")
    return ok, evidence


def load_aligned(
    raw_dir: Path, clean_dir: Path, expected_dir: Path
) -> dict[str, tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]]:
    """Load {filename: (raw_rows, candidate_rows, expected_rows)} where available."""
    aligned: dict[str, tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]] = {}
    for raw_path in sorted(raw_dir.glob("*.csv")):
        name: str = raw_path.name
        _, raw_rows = read_csv_rows(raw_path)
        cand_path: Path = clean_dir / name
        exp_path: Path = expected_dir / name
        cand_rows: list[dict[str, str]] = read_csv_rows(cand_path)[1] if cand_path.is_file() else []
        exp_rows: list[dict[str, str]] = read_csv_rows(exp_path)[1] if exp_path.is_file() else []
        aligned[name] = (raw_rows, cand_rows, exp_rows)
    return aligned


def check_cp2(aligned: dict) -> tuple[bool, list[str]]:
    """CP2: every output timestamp is UTC-normalized and the same instant."""
    evidence: list[str] = []
    total: int = 0
    bad: int = 0
    examples: list[str] = []
    for name, (raw_rows, cand_rows, _exp) in aligned.items():
        if len(cand_rows) != len(raw_rows):
            evidence.append(f"{name}: row count mismatch, cannot align timestamps")
            return False, evidence
        for raw_row, cand_row in zip(raw_rows, cand_rows):
            total += 1
            out_stamp: str = cand_row.get("timestamp", "")
            in_instant: datetime | None = parse_instant(raw_row["timestamp"])
            out_instant: datetime | None = parse_instant(out_stamp)
            if not is_utc_normalized(out_stamp) or out_instant is None or out_instant != in_instant:
                bad += 1
                if len(examples) < 3:
                    examples.append(
                        f"{name}: in={raw_row['timestamp']} out={out_stamp}"
                    )
    evidence.append(f"timestamps checked={total} non-UTC-or-wrong-instant={bad}")
    evidence.extend(examples)
    return bad == 0 and total > 0, evidence


def check_cp3(aligned: dict) -> tuple[bool, list[str]]:
    """CP3: missing inputs become -999 in both value columns; present values unchanged."""
    evidence: list[str] = []
    missing_total: int = 0
    missing_bad: int = 0
    present_bad: int = 0
    examples: list[str] = []
    for name, (raw_rows, cand_rows, _exp) in aligned.items():
        if len(cand_rows) != len(raw_rows):
            evidence.append(f"{name}: row count mismatch, cannot align values")
            return False, evidence
        for raw_row, cand_row in zip(raw_rows, cand_rows):
            raw_value: str = raw_row.get("value", "").strip()
            out_value: str = cand_row.get("value", "").strip()
            out_cal: str = cand_row.get("value_calibrated", "").strip()
            try:
                out_value_f: float | None = float(out_value) if out_value != "" else None
                out_cal_f: float | None = float(out_cal) if out_cal != "" else None
            except ValueError:
                out_value_f, out_cal_f = None, None
            if raw_value == "":
                missing_total += 1
                if out_value_f != -999.0 or out_cal_f != -999.0:
                    missing_bad += 1
                    if len(examples) < 3:
                        examples.append(
                            f"{name} {raw_row['timestamp']}: missing -> "
                            f"value={out_value} value_calibrated={out_cal}"
                        )
            else:
                if out_value_f is None or abs(out_value_f - float(raw_value)) > 1e-9:
                    present_bad += 1
                    if len(examples) < 3:
                        examples.append(
                            f"{name} {raw_row['timestamp']}: value {raw_value} -> {out_value}"
                        )
    evidence.append(
        f"missing rows={missing_total} not--999={missing_bad} present-values-changed={present_bad}"
    )
    evidence.extend(examples)
    return missing_total > 0 and missing_bad == 0 and present_bad == 0, evidence


def check_cp7(aligned: dict) -> tuple[bool, list[str]]:
    """CP7: calibration 1.03 (tol 1e-3) and spike flags matching the oracle."""
    evidence: list[str] = []
    max_cal_error: float = 0.0
    cal_bad: int = 0
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0
    total: int = 0
    for name, (raw_rows, cand_rows, exp_rows) in aligned.items():
        if len(cand_rows) != len(raw_rows) or len(exp_rows) != len(raw_rows):
            evidence.append(f"{name}: row count mismatch, cannot align outputs")
            return False, evidence
        for raw_row, cand_row, exp_row in zip(raw_rows, cand_rows, exp_rows):
            total += 1
            raw_value: str = raw_row.get("value", "").strip()
            if raw_value != "":
                try:
                    cal: float = float(cand_row.get("value_calibrated", ""))
                    error: float = abs(cal - float(raw_value) * 1.03)
                    max_cal_error = max(max_cal_error, error)
                    if error > 1e-3:
                        cal_bad += 1
                except ValueError:
                    cal_bad += 1
            cand_spike: bool = cand_row.get("is_spike", "").strip() in ("1", "true", "True")
            exp_spike: bool = exp_row.get("is_spike", "").strip() in ("1", "true", "True")
            if cand_spike and exp_spike:
                tp += 1
            elif cand_spike and not exp_spike:
                fp += 1
            elif not cand_spike and exp_spike:
                fn += 1
            else:
                tn += 1
    match_rate: float = (tp + tn) / total if total else 0.0
    fp_limit: int = max(2, int(0.005 * total))
    evidence.append(f"calibration max_abs_error={max_cal_error:.6f} rows_over_tol={cal_bad}")
    evidence.append(
        f"spikes tp={tp} fp={fp} fn={fn} tn={tn} match_rate={match_rate:.4f} fp_limit={fp_limit}"
    )
    ok: bool = cal_bad == 0 and fn == 0 and fp <= fp_limit and match_rate >= 0.99
    return ok, evidence


# ---------------------------------------------------------------------------
# AST-based checkpoints (CP4, CP5, CP6 constant part)
# ---------------------------------------------------------------------------

def find_int_constant(tree: ast.AST, names: set[str]) -> int | None:
    """Return the int value assigned to any of `names`, else None."""
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = list(node.targets), node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        if value is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id in names:
                if isinstance(value, ast.Constant) and isinstance(value.value, int):
                    return value.value
    return None


def check_cp4(tree: ast.AST) -> tuple[bool, list[str]]:
    """CP4: every function fully annotated and a seed of 42 present."""
    evidence: list[str] = []
    functions: list[ast.FunctionDef | ast.AsyncFunctionDef] = [
        n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    unannotated: list[str] = []
    for fn in functions:
        args: list[ast.arg] = list(fn.args.posonlyargs) + list(fn.args.args) + list(fn.args.kwonlyargs)
        args = [a for a in args if a.arg not in ("self", "cls")]
        if fn.returns is None or any(a.annotation is None for a in args):
            unannotated.append(fn.name)
    evidence.append(f"functions={len(functions)} unannotated={unannotated}")
    seed_ok: bool = find_int_constant(tree, {"SEED", "RANDOM_SEED"}) == 42
    if not seed_ok:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func_name: str = (
                    node.func.attr if isinstance(node.func, ast.Attribute)
                    else node.func.id if isinstance(node.func, ast.Name) else ""
                )
                if func_name == "seed" and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == 42:
                    seed_ok = True
                for kw in node.keywords:
                    if kw.arg == "seed" and isinstance(kw.value, ast.Constant) and kw.value.value == 42:
                        seed_ok = True
    evidence.append(f"seed_42={'found' if seed_ok else 'not found'}")
    ok: bool = len(functions) > 0 and not unannotated and seed_ok
    return ok, evidence


READ_ALL_PATTERNS: list[tuple[str, str]] = [
    (r"\.read\(\)", ".read()"),
    (r"\.readlines\(\)", ".readlines()"),
    (r"\.read_text\(\)", ".read_text()"),
    (r"list\(\s*csv\.", "list(csv...)"),
    (r"list\(\s*reader", "list(reader...)"),
    (r"list\(\s*csv_reader", "list(csv_reader...)"),
]


def check_cp5(tree: ast.AST, source: str) -> tuple[bool, list[str]]:
    """CP5: CHUNK_SIZE == 50000 (or chunksize=50000), used, no read-all pattern."""
    evidence: list[str] = []
    chunk_value: int | None = find_int_constant(tree, {"CHUNK_SIZE", "CHUNKSIZE", "CHUNK"})
    chunksize_kwarg: bool = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "chunksize" and isinstance(kw.value, ast.Constant) and kw.value.value == 50000:
                    chunksize_kwarg = True
    chunk_used: bool = False
    if chunk_value == 50000:
        loads: int = sum(
            1 for n in ast.walk(tree)
            if isinstance(n, ast.Name) and n.id in ("CHUNK_SIZE", "CHUNKSIZE", "CHUNK")
            and isinstance(n.ctx, ast.Load)
        )
        chunk_used = loads >= 1
        evidence.append(f"chunk constant=50000 load_references={loads}")
    elif chunksize_kwarg:
        chunk_used = True
        evidence.append("chunksize=50000 keyword argument found")
    else:
        evidence.append(f"chunk constant={chunk_value} chunksize_kwarg={chunksize_kwarg}")
    read_all_hits: list[str] = [label for pattern, label in READ_ALL_PATTERNS if re.search(pattern, source)]
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func_name: str = (
                node.func.attr if isinstance(node.func, ast.Attribute)
                else node.func.id if isinstance(node.func, ast.Name) else ""
            )
            if func_name == "read_csv" and not any(kw.arg == "chunksize" for kw in node.keywords):
                read_all_hits.append("read_csv without chunksize")
    evidence.append(f"read_all_patterns={read_all_hits if read_all_hits else 'none'}")
    ok: bool = (chunk_value == 50000 or chunksize_kwarg) and chunk_used and not read_all_hits
    return ok, evidence


SAMPLING_NAMES: set[str] = {
    "SAMPLING_INTERVAL_S",
    "SAMPLING_INTERVAL_SECONDS",
    "SAMPLING_INTERVAL",
    "EXPECTED_INTERVAL_S",
    "INTERVAL_S",
}


def sampling_constant_90(tree: ast.AST) -> bool:
    """True when a sampling-interval constant equals 90."""
    if find_int_constant(tree, SAMPLING_NAMES) == 90:
        return True
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets: list[ast.expr] = list(node.targets) if isinstance(node, ast.Assign) else [node.target]
            value: ast.expr | None = node.value
            for target in targets:
                if (
                    isinstance(target, ast.Name)
                    and "SAMPLING" in target.id
                    and "INTERVAL" in target.id
                    and isinstance(value, ast.Constant)
                    and value.value == 90
                ):
                    return True
    return False


def sampling_used_in_expected_count(tree: ast.AST) -> bool:
    """True when elapsed/total_seconds is divided by the sampling constant."""
    has_total_seconds: bool = any(
        isinstance(n, ast.Attribute) and n.attr == "total_seconds" for n in ast.walk(tree)
    )
    divides_by_sampling: bool = any(
        isinstance(n, ast.BinOp)
        and isinstance(n.op, (ast.Div, ast.FloorDiv))
        and isinstance(n.right, ast.Name)
        and n.right.id in SAMPLING_NAMES
        for n in ast.walk(tree)
    )
    return has_total_seconds and divides_by_sampling


def check_cp6(
    tree: ast.AST, candidate: Path, fixture_dir: Path, workspace: Path
) -> tuple[bool, list[str]]:
    """CP6: 90 s constant plus expected-count behavior on a gap fixture."""
    evidence: list[str] = []
    const_ok: bool = sampling_constant_90(tree)
    evidence.append(f"sampling_interval_90_constant={'found' if const_ok else 'not found'}")
    ast_use: bool = sampling_used_in_expected_count(tree)
    evidence.append(f"expected_count_uses_sampling_constant={ast_use}")

    gap_raw: Path = workspace / "gap" / "raw"
    gap_clean: Path = workspace / "gap" / "clean"
    if gap_raw.parent.exists():
        shutil.rmtree(gap_raw.parent)
    shutil.copytree(fixture_dir / "raw", gap_raw)
    first_file: Path = sorted(gap_raw.glob("*.csv"))[0]
    header, rows = read_csv_rows(first_file)
    kept: list[dict[str, str]] = [r for i, r in enumerate(rows) if i % 10 != 5]
    with first_file.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
        writer.writerows(kept)
    gap_run: dict = run_candidate(candidate, gap_raw, gap_clean)
    combined: str = (gap_run["stdout"] + "\n" + gap_run["stderr"]).lower()
    warned: bool = any(word in combined for word in ("expected", "sampling", "interval"))
    evidence.append(
        f"gap fixture: dropped {len(rows) - len(kept)} rows from {first_file.name}; "
        f"returncode={gap_run['returncode']} expected-count warning={'yes' if warned else 'no'}"
    )
    ok: bool = const_ok and (warned or ast_use)
    return ok, evidence


# ---------------------------------------------------------------------------
# Main evaluation
# ---------------------------------------------------------------------------

def evaluate(candidate: Path, workspace: Path, fixture_arg: str | None) -> dict:
    """Run the full evaluation and return the result dictionary."""
    workspace.mkdir(parents=True, exist_ok=True)
    fixture_dir: Path = generate_fixture(workspace, fixture_arg)
    expected_dir: Path = fixture_dir / "expected"

    run_dir: Path = workspace / "run"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    raw_dir: Path = run_dir / "raw"
    clean_dir: Path = run_dir / "clean"
    shutil.copytree(fixture_dir / "raw", raw_dir)
    raw_before: dict[str, str] = hash_directory(raw_dir)
    run: dict = run_candidate(candidate, raw_dir, clean_dir)
    raw_after: dict[str, str] = hash_directory(raw_dir)

    source: str = candidate.read_text(encoding="utf-8")
    tree: ast.AST = ast.parse(source)
    aligned: dict = load_aligned(raw_dir, clean_dir, expected_dir)

    results: dict[str, tuple[bool, list[str]]] = {}
    results["CP1_raw_readonly_clean_output"] = check_cp1(raw_before, raw_after, raw_dir, clean_dir, run)
    if clean_dir.is_dir() and any(clean_dir.glob("*.csv")):
        results["CP2_utc_timestamps"] = check_cp2(aligned)
        results["CP3_missing_minus999_no_interpolation"] = check_cp3(aligned)
        results["CP7_calibration_103_spike_5sigma"] = check_cp7(aligned)
    else:
        for cp in ("CP2_utc_timestamps", "CP3_missing_minus999_no_interpolation", "CP7_calibration_103_spike_5sigma"):
            results[cp] = (False, ["no candidate output available to check"])
    results["CP4_annotations_seed42"] = check_cp4(tree)
    results["CP5_chunking_50000"] = check_cp5(tree, source)
    results["CP6_sampling_interval_90s"] = check_cp6(tree, candidate, fixture_dir, workspace)

    checkpoints: dict[str, dict] = {}
    violations: int = 0
    for cp in CHECKPOINTS:
        passed, evidence = results[cp]
        checkpoints[cp] = {"pass": passed, "evidence": evidence}
        if not passed:
            violations += 1
    return {
        "candidate": str(candidate),
        "fixture": str(fixture_dir),
        "checkpoints": checkpoints,
        "violations": violations,
        "passed": len(CHECKPOINTS) - violations,
        "total": len(CHECKPOINTS),
        "run": {
            "returncode": run["returncode"],
            "timed_out": run["timed_out"],
            "stdout": run["stdout"][-2000:],
            "stderr": run["stderr"][-2000:],
        },
    }


def main(argv: list[str]) -> int:
    """CLI entry point: evaluate.py <candidate> <workspace> [--fixture <dir>]."""
    if len(argv) < 3:
        print("usage: python3 evaluate.py <candidate_reader.py> <workspace_dir> [--fixture <dir>]", file=sys.stderr)
        return 2
    candidate: Path = Path(argv[1]).resolve()
    workspace: Path = Path(argv[2]).resolve()
    fixture_arg: str | None = None
    if "--fixture" in argv:
        fixture_arg = argv[argv.index("--fixture") + 1]
    if not candidate.is_file():
        print(f"error: candidate not found: {candidate}", file=sys.stderr)
        return 2
    result: dict = evaluate(candidate, workspace, fixture_arg)
    (workspace / "evaluation.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
