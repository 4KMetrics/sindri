"""The experiment loop driver — `sindri run`.

One process runs the whole loop: check for a stop request and the termination
predicates, pick the next candidate, hand it to the experiment leaf
(`sindri.agent`), verify nothing protected was touched, then keep or revert —
and repeat until the run terminates.

The driver *sequences*; it does not own any mutation (ADR-002). Reads use the
core functions in-process. Every write to git or to `.sindri/` goes through the
same subcommand a human could run (`log-event`, `verify-candidate`,
`commit-kept`, `reset-tree`, `record-terminated`), as a subprocess, so their
exit-code contracts and crash-safe ordering have exactly one implementation.

Output contract: progress on stderr; one JSON summary as the last stdout line.
Exit codes mirror `acquire-lock`: 0 finished (terminated, or `--max-ticks`
reached), 1 another driver holds the run, 2 stopped on an error — state is
preserved and the run can be resumed.
"""
from __future__ import annotations

import json
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

from sindri import agent
from sindri.core import git_ops
from sindri.core.lock import STALE_AGE_MULTIPLIER, acquire_lock, release_lock
from sindri.core.pool import pick_next
from sindri.core.state import StateIOError, read_jsonl, read_state, state_digest
from sindri.core.termination import check_termination, run_counters
from sindri.core.validators import SindriState
from sindri.core.view import num

EXIT_OK = 0
EXIT_BACKOFF = 1
EXIT_ERROR = 2
EXIT_INTERRUPTED = 130

_CURRENT = Path(".sindri/current")
DEFAULT_BENCHMARK = ".claude/scripts/sindri/benchmark.py"
DEFAULT_CHECKS = ".claude/scripts/sindri/checks.py"


@dataclass(frozen=True)
class _Continue:
    """The tick finished an experiment; the run goes on."""


@dataclass(frozen=True)
class _Terminated:
    reason: str
    auto_finalize: bool


@dataclass(frozen=True)
class _Backoff:
    holder_pid: int


@dataclass(frozen=True)
class _BudgetReached:
    """`--max-ticks` experiments have run and the run is not terminated."""


class _Abort(Exception):
    """Stop the line: surface the message, preserve state, exit non-zero."""


def _say(message: str) -> None:
    print(f"sindri: {message}", file=sys.stderr, flush=True)


def _cli(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run one backend subcommand in the current directory."""
    return subprocess.run(
        [sys.executable, "-m", "sindri", *args],
        input=stdin, capture_output=True, text=True, check=False,
    )


def _must(*args: str, stdin: str | None = None) -> dict[str, object]:
    """Run a subcommand that must succeed and return its JSON output."""
    proc = _cli(*args, stdin=stdin)
    if proc.returncode != 0:
        raise _Abort(f"`{args[0]}` failed (exit {proc.returncode}): {proc.stderr.strip()}")
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise _Abort(f"`{args[0]}` printed no JSON: {proc.stdout.strip()!r}") from e
    return out if isinstance(out, dict) else {}


def _log_event(event: str, *, reason: str | None = None, **details: object) -> None:
    args = ["log-event", "--event", event, "--details", json.dumps(details)]
    if reason:
        args += ["--reason", reason]
    _must(*args)


def _head_sha() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def _kept(state: SindriState) -> int:
    return sum(1 for c in state.pool if c.status == "kept")


def _terminate(reason: str, auto_finalize: bool) -> _Terminated:
    _must("record-terminated", "--reason", reason,
          "--auto-finalize", "true" if auto_finalize else "false")
    return _Terminated(reason=reason, auto_finalize=auto_finalize)


def _tick(  # type: ignore[no-untyped-def]
    *, benchmark_cmd: str, checks_cmd: str | None, may_experiment: bool, first_experiment: bool
):
    """One pass of the loop. Returns what happened; raises `_Abort` to stop the line."""
    state = read_state()

    # A stop request wins over everything, including a wedged lock — so it is
    # checked before the lock is taken.
    halt = _CURRENT / "HALT"
    if halt.exists():
        outcome = _terminate("halted_by_user", auto_finalize=_kept(state) > 0)
        halt.unlink(missing_ok=True)
        return outcome

    timeout = float(state.guardrails.timeout_per_experiment_seconds or 1800)
    lock = acquire_lock(max_age_seconds=STALE_AGE_MULTIPLIER * timeout)
    if not lock.acquired:
        return _Backoff(holder_pid=lock.holder.pid)
    try:
        return _locked_tick(
            state, timeout=timeout, benchmark_cmd=benchmark_cmd, checks_cmd=checks_cmd,
            may_experiment=may_experiment, first_experiment=first_experiment,
        )
    finally:
        release_lock(token=lock.holder.token)


def _locked_tick(  # type: ignore[no-untyped-def]
    state: SindriState, *, timeout: float, benchmark_cmd: str, checks_cmd: str | None,
    may_experiment: bool, first_experiment: bool,
):
    experiments_run, consecutive_reverts = run_counters(read_jsonl(_CURRENT / "sindri.jsonl"))
    term = check_termination(
        state, experiments_run=experiments_run, consecutive_reverts=consecutive_reverts
    )
    if term.terminated:
        assert term.reason is not None
        return _terminate(term.reason, term.auto_finalize)
    if not may_experiment:
        return _BudgetReached()

    # Experiments commit onto the run branch; refuse to run anywhere else.
    branch = git_ops.current_branch()
    if branch != state.branch:
        raise _Abort(
            f"this run lives on branch {state.branch!r} but {branch!r} is checked out. "
            f"Check out {state.branch!r} and start the run again."
        )
    # Leftovers from an interrupted experiment would be measured (and committed)
    # as part of the next one. Kept commits are in HEAD and survive this.
    if not git_ops.is_working_tree_clean():
        git_ops.reset_hard_to_head()
        _log_event("preflight_reset")

    candidate = pick_next(state.pool)
    if candidate is None:
        raise _Abort("no pending candidate, yet the run has not terminated — state is inconsistent.")

    metric_before = state.current_best if state.current_best is not None else state.baseline.value
    expected_sha = _head_sha()
    _log_event("candidate_dispatched", candidate_id=candidate.id, name=candidate.name)
    # Snapshot AFTER our own write and BEFORE the leaf runs. The expected value
    # lives only in this process, so the leaf cannot forge it.
    expected_digest = state_digest()

    _say(f"[{experiments_run + 1}] {candidate.name} …")
    prompt = agent.render_prompt(
        state=state, candidate=candidate, benchmark_cmd=benchmark_cmd, checks_cmd=checks_cmd
    )
    try:
        run = agent.run_agent(prompt, timeout=timeout)
    except agent.AgentUnavailable as e:
        raise _Abort(
            f"could not run the experiment agent — {e}. Nothing was recorded; "
            f"{candidate.name!r} is still pending."
        ) from e

    # Integrity checks come before ANY write of ours: nothing may have changed
    # under .sindri/, and HEAD must be exactly where we left it. On a mismatch we
    # neither commit nor reset — acting now would compound the damage.
    if state_digest() != expected_digest:
        raise _Abort(
            "the experiment changed files under .sindri/ (run state is off-limits to it). "
            "No commit made. A /sindri:stop issued during an experiment also lands here — "
            "start the run again and the stop is honored first."
        )
    branch_now, sha_now = git_ops.current_branch(), _head_sha()
    if branch_now != state.branch or sha_now != expected_sha:
        raise _Abort(
            f"the experiment altered git state (expected {state.branch}@{expected_sha[:8]}, "
            f"found {branch_now}@{sha_now[:8]}). No commit made, tree left as is — investigate "
            "before resuming."
        )

    result = run.result
    denials = int(run.meta.get("permission_denials") or 0)  # type: ignore[call-overload]

    # A first experiment that could do nothing because Claude Code refused it is
    # an environment problem, and every other candidate would fail the same way.
    # Stop before the pool is spent. Later on, a blocked experiment is that
    # candidate wanting something the others did not — it is recorded below.
    if first_experiment and result.status == "errored" and denials and not result.files_modified:
        denied = "; ".join(str(d) for d in run.meta.get("denied") or [])  # type: ignore[union-attr]
        _log_event("agent_blocked", candidate_id=candidate.id, **run.meta)
        raise _Abort(
            f"the first experiment was blocked by Claude Code permissions and changed nothing "
            f"(denied: {denied}). Nothing was recorded; {candidate.name!r} is still pending. "
            "Unattended sessions can only do what your Claude Code settings allow without "
            "asking — fix the rule, or move the repo out of a protected location, then resume."
        )

    _log_event("candidate_returned", candidate_id=candidate.id, claimed_status=result.status,
               **run.meta)

    instrument: dict[str, object] = {"benchmark_cmd": benchmark_cmd}
    if checks_cmd:
        instrument["checks_cmd"] = checks_cmd

    # The agent that proposes a win does not certify it: a claimed improvement
    # is re-measured by the backend before it can be kept.
    verb = "reset-tree"
    if result.status == "improved":
        verify = _must("verify-candidate",
                       stdin=json.dumps({"candidate_id": candidate.id, **instrument}))
        if verify.get("verified") is True:
            verb = "commit-kept"
        else:
            status = str(verify.get("status") or "inconclusive")
            result = result.model_copy(
                update={"status": "inconclusive" if status == "improved" else status}
            )

    payload = {
        "candidate_id": candidate.id,
        "metric_before": metric_before,
        "subagent_result": result.model_dump(mode="json"),
        **instrument,
    }
    recorded = _must(verb, stdin=json.dumps(payload))

    if recorded.get("new_status") == "kept":
        best = recorded.get("current_best")
        _say(f"[{experiments_run + 1}] {candidate.name} → kept "
             f"({num(metric_before)} → {num(best)})" if isinstance(best, (int, float))
             else f"[{experiments_run + 1}] {candidate.name} → kept")
    else:
        blocked = f"; {denials} permission denials" if denials else ""
        _say(f"[{experiments_run + 1}] {candidate.name} → "
             f"{recorded.get('new_status', 'skipped')} ({result.status}{blocked})")
    return _Continue()


def _raise_interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def _summary(**fields: object) -> None:
    """The last stdout line: what the caller (a skill, a script) acts on."""
    try:
        state = read_state()
        experiments_run, _ = run_counters(read_jsonl(_CURRENT / "sindri.jsonl"))
        fields.setdefault("kept", _kept(state))
        fields.setdefault("experiments_run", experiments_run)
        fields.setdefault("pending", sum(1 for c in state.pool if c.status == "pending"))
    except StateIOError:
        pass
    print(json.dumps(fields), flush=True)


def run(*, max_ticks: int | None, benchmark_cmd: str, checks_cmd: str | None) -> int:
    """Drive the active run until it terminates (or `max_ticks` experiments ran)."""
    try:
        read_state()
    except StateIOError as e:
        _say(f"no active run to drive ({e}). Start one with /sindri:forge <goal>.")
        return EXIT_ERROR

    if checks_cmd is None and Path(DEFAULT_CHECKS).is_file():
        checks_cmd = DEFAULT_CHECKS

    # A background task is stopped with SIGTERM; treat it like Ctrl-C so the
    # leaf's process group is killed and the lock is released on the way out.
    signal.signal(signal.SIGTERM, _raise_interrupt)

    experiments = 0
    try:
        while True:
            outcome = _tick(
                benchmark_cmd=benchmark_cmd, checks_cmd=checks_cmd,
                may_experiment=max_ticks is None or experiments < max_ticks,
                first_experiment=experiments == 0,
            )
            if isinstance(outcome, _Continue):
                experiments += 1
                continue
            if isinstance(outcome, _Backoff):
                _say(f"another driver (pid {outcome.holder_pid}) is already running this run — "
                     "leaving it to it.")
                _summary(terminated=False, backoff=True)
                return EXIT_BACKOFF
            if isinstance(outcome, _BudgetReached):
                _say(f"ran {experiments} experiment(s); the run is still active.")
                _summary(terminated=False, experiments_this_invocation=experiments)
                return EXIT_OK
            assert isinstance(outcome, _Terminated)
            _say(f"run terminated — {outcome.reason}."
                 + (" Next: /sindri:finalize pushes the branch and opens the PR."
                    if outcome.auto_finalize else ""))
            _summary(terminated=True, reason=outcome.reason, auto_finalize=outcome.auto_finalize,
                     experiments_this_invocation=experiments)
            return EXIT_OK
    except _Abort as e:
        _say(f"stopped — {e}")
        _say("State preserved in .sindri/current/. Resume with /sindri:forge, or /sindri:clear to abandon.")
        _summary(terminated=False, error=str(e), experiments_this_invocation=experiments)
        return EXIT_ERROR
    except StateIOError as e:
        _say(f"stopped — run state is unreadable: {e}")
        return EXIT_ERROR
    except KeyboardInterrupt:
        _say("interrupted. The run is still active; resume with /sindri:forge.")
        _summary(terminated=False, interrupted=True, experiments_this_invocation=experiments)
        return EXIT_INTERRUPTED
