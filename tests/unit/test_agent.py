"""Tests for sindri.agent — the experiment leaf: prompt, command, output parsing."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from sindri import agent
from sindri.core.validators import Baseline, Candidate, Goal, Guardrails, SindriState

GOOD = {
    "metric_value": 40.0,
    "reps_used": 3,
    "confidence_ratio": 4.2,
    "status": "improved",
    "files_modified": ["src/e.py"],
    "notes": "deleted it",
}


def _state(current_best: float | None = None) -> SindriState:
    return SindriState(
        goal=Goal(metric_name="lines", direction="reduce", target_pct=40.0),
        baseline=Baseline(value=50.0, noise_floor=0.5, samples=[50.0, 50.0, 50.0]),
        pool=[Candidate(id=1, name="Delete src/e.py", expected_impact_pct=-20.0, files=["src/e.py"])],
        branch="sindri/reduce-lines-40pct",
        started_at=datetime.now(tz=timezone.utc),
        guardrails=Guardrails(mode="local"),
        mode="local",
        current_best=current_best,
    )


def _context(prompt: str) -> dict:
    """The JSON context block the driver renders into the prompt."""
    start = prompt.index("```json\n") + len("```json\n")
    return json.loads(prompt[start : prompt.index("\n```", start)])


class TestRenderPrompt:
    def test_context_block_is_valid_json_with_every_input(self) -> None:
        state = _state()
        prompt = agent.render_prompt(
            state=state, candidate=state.pool[0],
            benchmark_cmd=".claude/scripts/sindri/benchmark.py", checks_cmd=None,
        )
        ctx = _context(prompt)
        assert ctx["candidate"]["name"] == "Delete src/e.py"
        assert ctx["benchmark_cmd"] == ".claude/scripts/sindri/benchmark.py"
        assert ctx["checks_cmd"] == ""
        assert ctx["metric"] == {"name": "lines", "direction": "reduce"}
        assert ctx["noise_floor"] == 0.5
        assert ctx["mode"] == "local"
        assert ctx["reps_policy"]["max"] == 10
        assert ctx["timeout_seconds"] == 1800
        assert "{{" not in prompt, "an unrendered placeholder leaked into the prompt"

    def test_current_best_falls_back_to_baseline(self) -> None:
        s = _state()
        kw = {"candidate": s.pool[0], "benchmark_cmd": "b.py", "checks_cmd": "c.py"}
        assert _context(agent.render_prompt(state=s, **kw))["current_best"] == 50.0
        s2 = _state(current_best=44.0)
        ctx = _context(agent.render_prompt(state=s2, **kw))
        assert ctx["current_best"] == 44.0
        assert ctx["checks_cmd"] == "c.py"

    def test_prompt_keeps_the_boundaries(self) -> None:
        s = _state()
        body = agent.render_prompt(
            state=s, candidate=s.pool[0], benchmark_cmd="b.py", checks_cmd=None
        ).lower()
        assert "do not `git commit`" in body
        assert "do not `git push`" in body
        assert ".sindri/" in body


class TestLeafCommand:
    def test_default_is_headless_claude_with_explicit_permissions(self, monkeypatch) -> None:
        monkeypatch.delenv("SINDRI_AGENT_CMD", raising=False)
        cmd = agent.leaf_command()
        assert cmd[:2] == ["claude", "-p"]
        assert cmd[cmd.index("--output-format") + 1] == "json"
        assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits"
        schema = json.loads(cmd[cmd.index("--json-schema") + 1])
        assert set(schema["required"]) >= {"metric_value", "reps_used", "status", "files_modified"}
        allowed = cmd[cmd.index("--allowedTools") + 1 : cmd.index("--disallowedTools")]
        denied = cmd[cmd.index("--disallowedTools") + 1 :]
        assert "Bash" in allowed and "Edit" in allowed
        for rule in ("Agent", "ScheduleWakeup", "Bash(git commit:*)", "Bash(git push:*)",
                     "Bash(git checkout:*)", "Bash(git reset:*)"):
            assert rule in denied, f"leaf must be denied {rule}"
        assert "bypassPermissions" not in cmd
        assert "--dangerously-skip-permissions" not in cmd

    def test_override_replaces_the_whole_command(self, monkeypatch) -> None:
        monkeypatch.setenv("SINDRI_AGENT_CMD", "python3 'my agent.py' --flag")
        assert agent.leaf_command() == ["python3", "my agent.py", "--flag"]


class TestParseOutput:
    def test_claude_envelope_structured_output(self) -> None:
        env = {"type": "result", "is_error": False, "structured_output": GOOD, "result": "ignored",
               "session_id": "abc", "total_cost_usd": 0.41, "num_turns": 5,
               "permission_denials": [{"tool_name": "Bash"}]}
        run = agent.parse_output(json.dumps(env), returncode=0, stderr="")
        assert run.result.status == "improved" and run.result.metric_value == 40.0
        assert run.meta == {"session_id": "abc", "cost_usd": 0.41, "num_turns": 5,
                            "permission_denials": 1, "denied": ["Bash"]}

    def test_denied_actions_are_named(self) -> None:
        env = {"type": "result", "is_error": False, "structured_output": GOOD,
               "permission_denials": [
                   {"tool_name": "Bash", "tool_input": {"command": "rm src/e.py"}},
                   {"tool_name": "Edit", "tool_input": {"file_path": "/repo/src/a.py"}},
                   {"tool_name": "WebFetch", "tool_input": {"url": "https://example.com"}},
               ]}
        meta = agent.parse_output(json.dumps(env), returncode=0, stderr="").meta
        assert meta["permission_denials"] == 3
        assert meta["denied"] == ["Bash `rm src/e.py`", "Edit `/repo/src/a.py`", "WebFetch"]

    def test_claude_envelope_result_text_fallback(self) -> None:
        env = {"type": "result", "is_error": False, "result": json.dumps(GOOD)}
        assert agent.parse_output(json.dumps(env), returncode=0, stderr="").result.reps_used == 3

    def test_bare_result_json(self) -> None:
        run = agent.parse_output(json.dumps(GOOD), returncode=0, stderr="")
        assert run.result.files_modified == ["src/e.py"]
        assert run.meta == {}

    def test_bare_result_may_follow_log_noise(self) -> None:
        out = "building...\nstill building\n" + json.dumps(GOOD) + "\n"
        assert agent.parse_output(out, returncode=0, stderr="").result.status == "improved"

    @pytest.mark.parametrize("out", ["", "not json at all", "[1, 2]", json.dumps({"status": "improved"}),
                                     json.dumps({**GOOD, "status": "amazing"})])
    def test_ran_but_returned_nothing_valid_is_errored(self, out: str) -> None:
        run = agent.parse_output(out, returncode=0, stderr="")
        assert run.result.status == "errored"
        assert run.result.metric_value == 0 and run.result.confidence_ratio == 0
        assert run.result.files_modified == []

    def test_envelope_without_a_result_is_errored_not_unavailable(self) -> None:
        env = {"type": "result", "is_error": False, "result": "I could not decide."}
        assert agent.parse_output(json.dumps(env), returncode=0, stderr="").result.status == "errored"

    def test_envelope_error_means_the_leaf_never_ran(self) -> None:
        env = {"type": "result", "is_error": True, "result": "Invalid API key · Please run /login"}
        with pytest.raises(agent.AgentUnavailable, match="Invalid API key"):
            agent.parse_output(json.dumps(env), returncode=1, stderr="")

    def test_nonzero_exit_without_a_result_means_the_leaf_never_ran(self) -> None:
        with pytest.raises(agent.AgentUnavailable, match="boom"):
            agent.parse_output("", returncode=2, stderr="traceback\nboom")

    def test_nonzero_exit_with_a_valid_result_is_still_a_result(self) -> None:
        assert agent.parse_output(json.dumps(GOOD), returncode=1, stderr="").result.status == "improved"


class TestRunAgent:
    def test_missing_binary_is_unavailable(self, monkeypatch) -> None:
        monkeypatch.setenv("SINDRI_AGENT_CMD", "sindri-no-such-agent-binary")
        with pytest.raises(agent.AgentUnavailable, match="sindri-no-such-agent-binary"):
            agent.run_agent("prompt", timeout=5)

    def test_prompt_arrives_on_stdin(self, monkeypatch, tmp_path) -> None:
        script = tmp_path / "echo_agent.py"
        script.write_text(
            "import json, sys\n"
            "p = sys.stdin.read()\n"
            "print(json.dumps({'metric_value': len(p), 'reps_used': 1, 'confidence_ratio': 0,\n"
            "                  'status': 'inconclusive', 'files_modified': []}))\n"
        )
        monkeypatch.setenv("SINDRI_AGENT_CMD", f"python3 {script}")
        run = agent.run_agent("12345", timeout=30)
        assert run.result.metric_value == 5

    def test_timeout_kills_the_whole_process_group(self, monkeypatch, tmp_path) -> None:
        marker = tmp_path / "child-survived"
        script = tmp_path / "slow_agent.sh"
        # The agent starts a child (a stand-in for a benchmark) and both hang.
        script.write_text(f"#!/bin/sh\n(sleep 3; touch {marker}) &\nsleep 30\n")
        script.chmod(0o755)
        monkeypatch.setenv("SINDRI_AGENT_CMD", str(script))
        run = agent.run_agent("prompt", timeout=1)
        assert run.result.status == "timeout"
        import time
        time.sleep(3.5)
        assert not marker.exists(), "the agent's child process outlived the timeout"
