"""The experiment leaf — the one place sindri asks a model to do something.

The driver (`sindri.loop`) hands this module one candidate. It renders the
experiment prompt, starts a fresh headless agent session, and turns whatever
comes back into a validated ``SubagentResult``.

Two failure classes are kept apart, because they mean different things to the
loop (ADR-002):

- the leaf **ran** and the experiment failed, timed out, or returned nothing
  usable → a result with status ``errored`` / ``timeout``. It is recorded and
  counts toward ``max_reverts_in_a_row``.
- the leaf **could not run at all** (no binary, not logged in, API failure) →
  ``AgentUnavailable``. The driver aborts and the candidate stays pending, so an
  expired login cannot burn the pool.
"""
from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
from dataclasses import dataclass, field
from importlib import resources

from pydantic import ValidationError

from sindri.core.validators import Candidate, SindriState, SubagentResult

# What the unattended leaf may do. Open Bash is required (benchmarks and package
# managers are arbitrary commands); everything that would otherwise prompt is
# refused, because nobody is there to answer.
LEAF_ALLOWED_TOOLS = ("Bash", "Read", "Edit", "Write", "Glob", "Grep")

# What it may not do: spawn or schedule more work, or move history / branches.
# Deny rules are prevention, not a sandbox — a denied verb is reachable through a
# script the leaf writes — so the driver's post-experiment branch/HEAD/.sindri
# checks remain the authority.
_DENIED_GIT_VERBS = (
    "commit", "push", "checkout", "switch", "reset", "rebase",
    "merge", "branch", "stash", "worktree", "tag",
)
LEAF_DENIED_TOOLS = (
    "Agent", "Task", "ScheduleWakeup", "CronCreate",
    *(f"Bash(git {verb}:*)" for verb in _DENIED_GIT_VERBS),
)

# How many denied actions are carried into the run log / an abort message.
_MAX_DENIALS_NAMED = 5

# Seconds a timed-out leaf gets to exit after SIGTERM before SIGKILL.
_KILL_GRACE_SECONDS = 5


class AgentUnavailable(RuntimeError):
    """The leaf could not run at all. Not an experiment outcome."""


@dataclass(frozen=True)
class AgentRun:
    result: SubagentResult
    # session_id / cost_usd / num_turns / permission_denials / denied when the leaf
    # reports them (Claude Code does); empty for a custom agent.
    meta: dict[str, object] = field(default_factory=dict)


def render_prompt(
    *, state: SindriState, candidate: Candidate, benchmark_cmd: str, checks_cmd: str | None
) -> str:
    """The experiment prompt for one candidate, with its context filled in."""
    guardrails = state.guardrails
    assert guardrails.reps_policy is not None  # resolved by Guardrails.model_post_init
    context = {
        "candidate": candidate.model_dump(mode="json"),
        "benchmark_cmd": benchmark_cmd,
        "checks_cmd": checks_cmd or "",
        "metric": {"name": state.goal.metric_name, "direction": state.goal.direction},
        "current_best": (
            state.current_best if state.current_best is not None else state.baseline.value
        ),
        "noise_floor": state.baseline.noise_floor,
        "mode": state.mode,
        "reps_policy": guardrails.reps_policy.model_dump(mode="json"),
        "timeout_seconds": guardrails.timeout_per_experiment_seconds,
    }
    template = resources.files("sindri").joinpath("prompts", "experiment.md").read_text("utf-8")
    return template.replace("{{CONTEXT_JSON}}", json.dumps(context, indent=2))


def leaf_command() -> list[str]:
    """The command that runs one experiment: prompt on stdin, result on stdout.

    ``SINDRI_AGENT_CMD`` replaces it wholesale (tests, or another harness). The
    replacement prints either a bare result object or a Claude Code result
    envelope.
    """
    override = os.environ.get("SINDRI_AGENT_CMD")
    if override:
        return shlex.split(override)
    return [
        "claude", "-p",
        "--output-format", "json",
        "--json-schema", json.dumps(SubagentResult.model_json_schema()),
        "--permission-mode", "acceptEdits",
        "--allowedTools", *LEAF_ALLOWED_TOOLS,
        "--disallowedTools", *LEAF_DENIED_TOOLS,
    ]


def _errored(notes: str) -> SubagentResult:
    return SubagentResult(
        metric_value=0, reps_used=1, confidence_ratio=0, status="errored",
        files_modified=[], notes=notes[:200],
    )


def _last_json_object(text: str) -> object | None:
    """The whole text as JSON, else its last line that parses as JSON."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for line in reversed(text.strip().splitlines()):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return None


def _validated(obj: object) -> SubagentResult | None:
    if not isinstance(obj, dict):
        return None
    try:
        return SubagentResult.model_validate(obj)
    except ValidationError:
        return None


def _describe_denial(denial: object) -> str:
    """Name one denied action (tool plus its command or path) so a person can
    find the rule that blocked it."""
    if not isinstance(denial, dict):
        return "unknown"
    tool = str(denial.get("tool_name") or "unknown")
    tool_input = denial.get("tool_input")
    target = None
    if isinstance(tool_input, dict):
        target = tool_input.get("command") or tool_input.get("file_path")
    return f"{tool} `{str(target)[:80]}`" if target else tool


def parse_output(stdout: str, *, returncode: int, stderr: str) -> AgentRun:
    """Turn a finished leaf's output into a result, or raise ``AgentUnavailable``."""
    parsed = _last_json_object(stdout)
    is_envelope = isinstance(parsed, dict) and (
        parsed.get("type") == "result" or "structured_output" in parsed or "is_error" in parsed
    )

    if is_envelope:
        assert isinstance(parsed, dict)
        meta: dict[str, object] = {}
        for key, name in (("session_id", "session_id"), ("total_cost_usd", "cost_usd"),
                          ("num_turns", "num_turns")):
            if parsed.get(key) is not None:
                meta[name] = parsed[key]
        denials = parsed.get("permission_denials")
        if isinstance(denials, list):
            meta["permission_denials"] = len(denials)
            if denials:
                meta["denied"] = [_describe_denial(d) for d in denials[:_MAX_DENIALS_NAMED]]

        result = _validated(parsed.get("structured_output"))
        text = parsed.get("result")
        if result is None and isinstance(text, str):
            result = _validated(_last_json_object(text))
        if result is not None:
            return AgentRun(result=result, meta=meta)
        if parsed.get("is_error"):
            raise AgentUnavailable(str(text or "the agent session reported an error"))
        return AgentRun(result=_errored("agent returned no valid result object"), meta=meta)

    result = _validated(parsed)
    if result is not None:
        return AgentRun(result=result)
    if returncode != 0:
        tail = (stderr.strip().splitlines() or ["no output"])[-1]
        raise AgentUnavailable(f"agent exited {returncode}: {tail}")
    return AgentRun(result=_errored("agent returned no valid result object"))


def _kill_group(proc: subprocess.Popen[str]) -> None:
    """Stop the leaf and everything it started (a benchmark, a dev server)."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=_KILL_GRACE_SECONDS)
            return
        except subprocess.TimeoutExpired:
            continue


def run_agent(prompt: str, *, timeout: float) -> AgentRun:
    """Run one experiment in the current directory and return its result.

    The leaf gets its own process group so a timeout (or the driver being
    interrupted) takes its children down with it.
    """
    cmd = leaf_command()
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        )
    except OSError as e:
        raise AgentUnavailable(f"could not start the agent ({cmd[0]}): {e}") from e

    try:
        stdout, stderr = proc.communicate(prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        return AgentRun(
            result=SubagentResult(
                metric_value=0, reps_used=1, confidence_ratio=0, status="timeout",
                files_modified=[], notes=f"experiment exceeded {timeout:g}s and was stopped",
            )
        )
    except BaseException:
        _kill_group(proc)
        raise
    return parse_output(stdout, returncode=proc.returncode, stderr=stderr)
