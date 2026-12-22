#!/usr/bin/env python3
"""Local manifest structure check for the LabMemory Forge skeleton.

Verifies manifest.yml against the documented Forge / Rovo MCP rules that
can be checked without an Atlassian login:
- rovo:mcp tools reference existing action keys (<= 50, keys < 64 chars)
- every action has name/function/actionVerb/description/inputs, with
  actionVerb in {GET, CREATE, UPDATE, DELETE, TRIGGER} and input types
  in {string, integer, number, boolean}
- every action's function key exists, and its handler export exists in
  src/index.js
- app.rovo metadata present with tag <= 8 chars, description <= 100
  chars, combined keywords <= 50 chars (required for rovo:mcp apps,
  enforced from 2027-01-05)
- issuePanel module, runtime, scopes unchanged; no external egress

This does NOT replace `forge lint`, which requires an Atlassian login
(see VERIFY.md). Exit 0 = all assertions passed.
"""

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
manifest = yaml.safe_load((ROOT / "manifest.yml").read_text())
index_js = (ROOT / "src" / "index.js").read_text()

failures = 0


def check(name, condition, detail=""):
    global failures
    if condition:
        print(f"PASS  {name}")
    else:
        failures += 1
        print(f"FAIL  {name}" + (f" — {detail}" if detail else ""))


modules = manifest.get("modules", {})

# issuePanel + resolver function
panels = modules.get("jira:issuePanel", [])
check("jira:issuePanel module present", len(panels) == 1 and panels[0].get("key") == "labmemory-issue-panel")

functions = {f["key"]: f["handler"] for f in modules.get("function", [])}
check("resolver function present", functions.get("resolver") == "index.handler")

# rovo:mcp structure
mcp_modules = modules.get("rovo:mcp", [])
check("exactly one rovo:mcp module", len(mcp_modules) == 1, f"count={len(mcp_modules)}")
mcp = mcp_modules[0] if mcp_modules else {}
check("rovo:mcp name within 30 chars", 0 < len(mcp.get("name", "")) <= 30, mcp.get("name", ""))
tools = mcp.get("tools", [])
check("rovo:mcp tools list non-empty and <= 50", 0 < len(tools) <= 50, f"tools={tools}")
check("tool keys under 64 chars", all(len(t) < 64 for t in tools))

# actions
actions = {a["key"]: a for a in modules.get("action", [])}
check("every rovo:mcp tool is a declared action", all(t in actions for t in tools),
      f"tools={tools} actions={list(actions)}")
check("no unexposed actions", set(actions) == set(tools),
      f"actions={list(actions)} tools={tools}")

VALID_VERBS = {"GET", "CREATE", "UPDATE", "DELETE", "TRIGGER"}
VALID_TYPES = {"string", "integer", "number", "boolean"}
for key, action in actions.items():
    check(f"action {key}: key regex", bool(re.fullmatch(r"[a-zA-Z0-9_-]+", key)))
    check(f"action {key}: has name/description",
          bool(action.get("name")) and bool(action.get("description")))
    check(f"action {key}: actionVerb valid", action.get("actionVerb") in VALID_VERBS,
          str(action.get("actionVerb")))
    fn_key = action.get("function")
    check(f"action {key}: function key exists", fn_key in functions, str(fn_key))
    if fn_key in functions:
        handler = functions[fn_key]
        export_name = handler.split(".", 1)[1] if "." in handler else ""
        check(f"action {key}: handler export {export_name} exists in src/index.js",
              bool(re.search(rf"export (async )?function {re.escape(export_name)}\b", index_js)))
    inputs = action.get("inputs", {})
    check(f"action {key}: inputs declared", isinstance(inputs, dict) and len(inputs) > 0)
    for input_name, spec in inputs.items():
        check(f"action {key} input {input_name}: title/type/required valid",
              bool(spec.get("title")) and spec.get("type") in VALID_TYPES
              and isinstance(spec.get("required"), bool),
              str(spec))

# app.rovo metadata limits
rovo = manifest.get("app", {}).get("rovo", {})
check("app.rovo present", bool(rovo))
check("app.rovo tag <= 8 chars", 0 < len(rovo.get("tag", "")) <= 8, rovo.get("tag", ""))
check("app.rovo description <= 100 chars", 0 < len(rovo.get("description", "")) <= 100,
      rovo.get("description", ""))
keywords = rovo.get("keywords", [])
check("app.rovo keywords combined <= 50 chars",
      bool(keywords) and sum(len(k) for k in keywords) <= 50, str(keywords))

# runtime / scopes / egress unchanged
check("runtime nodejs24.x", manifest.get("app", {}).get("runtime", {}).get("name") == "nodejs24.x")
check("app.id absent pre-register", "id" not in manifest.get("app", {}))
scopes = manifest.get("permissions", {}).get("scopes", [])
check("scopes exactly read:jira-work + storage:app",
      scopes == ["read:jira-work", "storage:app"], str(scopes))
check("no external egress permissions", "external" not in manifest.get("permissions", {}))

print("\nAll manifest checks passed." if failures == 0 else f"\n{failures} manifest check(s) FAILED.")
sys.exit(0 if failures == 0 else 1)
