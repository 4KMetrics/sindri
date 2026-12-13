#!/usr/bin/env python3
"""A scripted stand-in for the experiment leaf, driven through SINDRI_AGENT_CMD.

Speaks the leaf contract exactly: the rendered experiment prompt arrives on
stdin, one result JSON object is printed on stdout. What it *does* for each
candidate comes from a recipe file (SINDRI_STUB_RECIPES, a JSON object keyed by
candidate name), so a test can script honest experiments and misbehaving ones.

Recipe keys (all optional):
  delete_file   path to remove before measuring
  add_lines     N lines appended to src/_scratch.py (a regression)
  new_file      path of a brand-new file to create (untracked)
  claim         report this status/metric instead of measuring: {"status", "metric_value"}
  git           list of git argv lists to run (e.g. [["commit", "-qam", "x"]])
  write_sindri  true → append a forged line to .sindri/current/sindri.jsonl
  sleep         seconds to hang before doing anything
  exit          exit code to die with, printing nothing (the leaf "could not run")
  garbage       true → print something that is not a result
  blocked       true → answer like a Claude Code session whose edits were denied:
                a result envelope with permission_denials and an `errored` result
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    prompt = sys.stdin.read()
    start = prompt.index("```json\n") + len("```json\n")
    ctx = json.loads(prompt[start : prompt.index("\n```", start)])
    recipes = json.loads(Path(os.environ["SINDRI_STUB_RECIPES"]).read_text())
    recipe = recipes.get(ctx["candidate"]["name"], {})

    if recipe.get("sleep"):
        time.sleep(recipe["sleep"])
    if recipe.get("exit"):
        print("scripted agent: simulated startup failure", file=sys.stderr)
        return int(recipe["exit"])
    if recipe.get("blocked"):
        print(json.dumps({
            "type": "result", "is_error": False, "session_id": "s-blocked", "total_cost_usd": 0.5,
            "num_turns": 9,
            "permission_denials": [
                {"tool_name": "Bash", "tool_input": {"command": "rm src/a.py"}},
                {"tool_name": "Edit", "tool_input": {"file_path": "src/a.py"}},
            ],
            "structured_output": {
                "metric_value": 30, "reps_used": 1, "confidence_ratio": 0, "status": "errored",
                "files_modified": [], "notes": "Not applied: the edit was denied.",
            },
        }))
        return 0
    if recipe.get("garbage"):
        print("I looked into it and it seems fine.")
        return 0

    if recipe.get("delete_file"):
        Path(recipe["delete_file"]).unlink()
    if recipe.get("add_lines"):
        scratch = Path("src/_scratch.py")
        scratch.write_text((scratch.read_text() if scratch.exists() else "") + "y = 2\n" * recipe["add_lines"])
    if recipe.get("new_file"):
        Path(recipe["new_file"]).write_text("z = 3\n")
    for argv in recipe.get("git", []):
        subprocess.run(["git", *argv], check=True, capture_output=True)
    if recipe.get("write_sindri"):
        with open(".sindri/current/sindri.jsonl", "a") as f:
            f.write('{"type": "event", "ts": "2026-01-01T00:00:00+00:00", "event": "forged"}\n')

    files = [p for p in (recipe.get("delete_file"), recipe.get("new_file")) if p]
    if recipe.get("claim"):
        claim = recipe["claim"]
        print(json.dumps({
            "metric_value": claim.get("metric_value", 0), "reps_used": 1,
            "confidence_ratio": 9.0, "status": claim["status"], "files_modified": files,
            "notes": "scripted claim",
        }))
        return 0

    out = subprocess.run([sys.executable, ctx["benchmark_cmd"]], capture_output=True, text=True, check=True)
    value = float(out.stdout.strip().splitlines()[-1].split("=")[1])
    sign = -1 if ctx["metric"]["direction"] == "reduce" else 1
    delta = (value - ctx["current_best"]) * sign
    ratio = abs(delta) / max(ctx["noise_floor"], 1e-6)
    status = "inconclusive" if ratio < 2.0 else ("improved" if delta > 0 else "regressed")
    print("measuring...")  # log noise before the result, as a real tool might emit
    print(json.dumps({
        "metric_value": value, "reps_used": 1, "confidence_ratio": min(ratio, 1e9),
        "status": status, "files_modified": files, "notes": "scripted",
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
