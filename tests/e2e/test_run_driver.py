"""End-to-end tests of `sindri run` — the real driver, a scripted experiment leaf.

Each test builds a throwaway repo, starts a run with `sindri init`, then lets
`sindri run` drive it with `tests/e2e/scripted_agent.py` standing in for the
headless Claude session (via SINDRI_AGENT_CMD). Everything else is real: the
lock, the integrity checks, the independent re-measurement, the git commits.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

AGENT = Path(__file__).with_name("scripted_agent.py")

DELETE_ALL = {
    "delete a.py": {"delete_file": "src/a.py"},
    "delete b.py": {"delete_file": "src/b.py"},
    "delete c.py": {"delete_file": "src/c.py"},
}


def _pool(*names: str) -> list[dict]:
    return [{"id": i, "name": n, "expected_impact_pct": -10, "files": []}
            for i, n in enumerate(names, start=1)]


def _sindri(repo: Path, *args: str, stdin: str | None = None, env: dict | None = None):
    return subprocess.run(
        [sys.executable, "-m", "sindri", *args],
        cwd=repo, input=stdin, capture_output=True, text=True, check=False,
        env={**os.environ, **(env or {})},
    )


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def _init(repo: Path, names: tuple[str, ...], goal: str = "reduce lines by 99%") -> None:
    r = _sindri(repo, "init", "--goal", goal, "--pool-json", json.dumps(_pool(*names)),
                "--script", ".claude/scripts/sindri/benchmark.py")
    assert r.returncode == 0, r.stderr


def _run(repo: Path, recipes: dict, *args: str):
    recipes_file = repo.parent / "recipes.json"
    recipes_file.write_text(json.dumps(recipes))
    return _sindri(repo, "run", *args, env={
        "SINDRI_AGENT_CMD": f"{sys.executable} {AGENT}",
        "SINDRI_STUB_RECIPES": str(recipes_file),
    })


def _summary(proc) -> dict:
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _records(repo: Path, type_: str) -> list[dict]:
    lines = (repo / ".sindri/current/sindri.jsonl").read_text().splitlines()
    return [r for r in map(json.loads, lines) if r.get("type") == type_]


def _events(repo: Path, name: str) -> list[dict]:
    return [r for r in _records(repo, "event") if r["event"] == name]


def _kept_subjects(repo: Path) -> list[str]:
    return [s for s in _git(repo, "log", "--format=%s").splitlines() if s.startswith("kept:")]


def _pool_status(repo: Path) -> dict[str, str]:
    state = json.loads(_sindri(repo, "read-state").stdout)
    return {c["name"]: c["status"] for c in state["pool"]}


def test_runs_to_target_and_reports_ready_to_finalize(target_repo: Path) -> None:
    _init(target_repo, tuple(DELETE_ALL))
    proc = _run(target_repo, DELETE_ALL)

    assert proc.returncode == 0, proc.stderr
    assert _summary(proc) == {
        "terminated": True, "reason": "target_hit", "auto_finalize": True,
        "experiments_this_invocation": 3, "kept": 3, "experiments_run": 3, "pending": 0,
    }
    assert len(_kept_subjects(target_repo)) == 3
    assert [t["reason"] for t in _records(target_repo, "terminated")] == ["target_hit"]
    assert not (target_repo / ".sindri/current/RUNNING").exists(), "lock must be released"
    assert _git(target_repo, "status", "--porcelain").strip() == ""
    # Every experiment is bracketed in the run log.
    assert len(_events(target_repo, "candidate_dispatched")) == 3
    assert len(_events(target_repo, "candidate_returned")) == 3
    assert "delete a.py → kept" in proc.stderr


def test_pool_of_regressions_ends_without_a_pr(target_repo: Path) -> None:
    _init(target_repo, ("worse 1", "worse 2"))
    proc = _run(target_repo, {"worse 1": {"add_lines": 5}, "worse 2": {"add_lines": 5}})

    s = _summary(proc)
    assert proc.returncode == 0, proc.stderr
    assert (s["reason"], s["auto_finalize"], s["kept"]) == ("pool_empty", False, 0)
    assert _kept_subjects(target_repo) == []
    assert _git(target_repo, "status", "--porcelain").strip() == "", "reverted work must not linger"


def test_stop_request_wins_before_any_experiment(target_repo: Path) -> None:
    _init(target_repo, tuple(DELETE_ALL))
    (target_repo / ".sindri/current/HALT").touch()
    proc = _run(target_repo, DELETE_ALL)

    s = _summary(proc)
    assert (s["reason"], s["auto_finalize"], s["experiments_run"]) == ("halted_by_user", False, 0)
    assert not (target_repo / ".sindri/current/HALT").exists(), "the stop request is consumed"


def test_stop_after_a_keep_is_ready_to_finalize(target_repo: Path) -> None:
    _init(target_repo, tuple(DELETE_ALL))
    first = _run(target_repo, DELETE_ALL, "--max-ticks", "1")
    assert _summary(first) == {
        "terminated": False, "experiments_this_invocation": 1,
        "kept": 1, "experiments_run": 1, "pending": 2,
    }
    (target_repo / ".sindri/current/HALT").touch()
    s = _summary(_run(target_repo, DELETE_ALL))
    assert (s["reason"], s["auto_finalize"], s["kept"]) == ("halted_by_user", True, 1)


def test_max_ticks_still_notices_a_finished_run(target_repo: Path) -> None:
    """A manual single tick that hits the target must terminate, not leave it for later."""
    _init(target_repo, ("delete a.py",), goal="reduce lines by 30%")
    s = _summary(_run(target_repo, DELETE_ALL, "--max-ticks", "1"))
    assert (s["terminated"], s["reason"], s["auto_finalize"]) == (True, "target_hit", True)


def test_second_driver_backs_off(target_repo: Path) -> None:
    _init(target_repo, tuple(DELETE_ALL))
    held = _sindri(target_repo, "acquire-lock")
    assert held.returncode == 0
    proc = _run(target_repo, DELETE_ALL)

    assert proc.returncode == 1
    assert _summary(proc)["backoff"] is True
    assert _records(target_repo, "experiment") == []
    assert (target_repo / ".sindri/current/RUNNING").exists(), "must not release a lock it does not hold"


def test_refuses_to_experiment_off_the_run_branch(target_repo: Path) -> None:
    start_branch = _git(target_repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    _init(target_repo, tuple(DELETE_ALL))
    _git(target_repo, "checkout", "-q", start_branch)
    proc = _run(target_repo, DELETE_ALL)

    assert proc.returncode == 2
    assert "sindri/reduce-lines-99pct" in proc.stderr
    assert _records(target_repo, "experiment") == []
    assert _kept_subjects(target_repo) == []


def test_leftovers_of_an_interrupted_experiment_are_discarded(target_repo: Path) -> None:
    _init(target_repo, ("delete a.py",), goal="reduce lines by 30%")
    (target_repo / "src/b.py").write_text("x = 1\n")  # half-applied edit from a dead run
    proc = _run(target_repo, DELETE_ALL)

    assert proc.returncode == 0, proc.stderr
    assert len(_events(target_repo, "preflight_reset")) == 1
    assert _git(target_repo, "show", "--stat", "--format=", "HEAD").count("src/") == 1, (
        "the kept commit must contain only the candidate's change"
    )


def test_agent_that_commits_stops_the_run(target_repo: Path) -> None:
    _init(target_repo, tuple(DELETE_ALL))
    rogue = {"delete a.py": {"delete_file": "src/a.py", "git": [["commit", "-qam", "rogue"]]}}
    proc = _run(target_repo, rogue)

    assert proc.returncode == 2
    assert "altered git state" in proc.stderr
    assert _records(target_repo, "experiment") == []
    assert _kept_subjects(target_repo) == []
    assert _pool_status(target_repo)["delete a.py"] == "pending"
    assert not (target_repo / ".sindri/current/RUNNING").exists(), "lock released on abort"


def test_agent_that_switches_branch_stops_the_run(target_repo: Path) -> None:
    start_branch = _git(target_repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    _init(target_repo, tuple(DELETE_ALL))
    proc = _run(target_repo, {"delete a.py": {"git": [["checkout", "-q", start_branch]]}})

    assert proc.returncode == 2
    assert "altered git state" in proc.stderr
    assert _records(target_repo, "experiment") == []


def test_agent_that_writes_run_state_stops_the_run(target_repo: Path) -> None:
    _init(target_repo, tuple(DELETE_ALL))
    proc = _run(target_repo, {"delete a.py": {"delete_file": "src/a.py", "write_sindri": True}})

    assert proc.returncode == 2
    assert ".sindri/" in proc.stderr
    assert _records(target_repo, "experiment") == []
    assert _kept_subjects(target_repo) == []


def test_unreproducible_claim_is_not_kept(target_repo: Path) -> None:
    """The leaf says "improved" without changing anything; the backend's own
    re-measurement disagrees, so nothing is committed and the loop moves on."""
    _init(target_repo, ("free lunch", "delete a.py"), goal="reduce lines by 30%")
    recipes = {"free lunch": {"claim": {"status": "improved", "metric_value": 1}}, **DELETE_ALL}
    proc = _run(target_repo, recipes)

    assert proc.returncode == 0, proc.stderr
    assert _pool_status(target_repo) == {"free lunch": "reverted", "delete a.py": "kept"}
    assert _kept_subjects(target_repo) == ["kept: delete a.py (Δ-10)"]
    lie = _records(target_repo, "experiment")[0]
    assert lie["status"] != "improved" and lie["commit_sha"] is None


def test_agent_that_cannot_start_stops_the_run_and_spends_no_candidate(target_repo: Path) -> None:
    _init(target_repo, tuple(DELETE_ALL))
    proc = _run(target_repo, {"delete a.py": {"exit": 3}})

    assert proc.returncode == 2
    assert "could not run the experiment agent" in proc.stderr
    assert _records(target_repo, "experiment") == []
    assert set(_pool_status(target_repo).values()) == {"pending"}


def test_first_experiment_blocked_by_permissions_stops_the_run(target_repo: Path) -> None:
    """If the very first experiment cannot edit anything because Claude Code denied
    it, every other candidate will fail the same way. Stop before burning the pool."""
    _init(target_repo, tuple(DELETE_ALL))
    proc = _run(target_repo, {"delete a.py": {"blocked": True}})

    assert proc.returncode == 2
    assert "blocked by Claude Code permissions" in proc.stderr
    assert "rm src/a.py" in proc.stderr, "the denied action must be named so the user can fix it"
    assert _records(target_repo, "experiment") == []
    assert set(_pool_status(target_repo).values()) == {"pending"}
    assert len(_events(target_repo, "agent_blocked")) == 1


def test_a_later_blocked_experiment_is_recorded_and_the_loop_continues(target_repo: Path) -> None:
    """Once one experiment has run, a blocked one is that candidate's problem
    (it wanted something the others did not) — record it and move on."""
    _init(target_repo, ("delete a.py", "needs the web", "delete b.py"), goal="reduce lines by 60%")
    proc = _run(target_repo, {**DELETE_ALL, "needs the web": {"blocked": True}})

    assert proc.returncode == 0, proc.stderr
    assert _pool_status(target_repo) == {
        "delete a.py": "kept", "needs the web": "errored", "delete b.py": "kept",
    }
    assert "2 permission denials" in proc.stderr


def test_agent_that_returns_nonsense_is_recorded_and_the_loop_continues(target_repo: Path) -> None:
    _init(target_repo, ("mumble", "delete a.py"), goal="reduce lines by 30%")
    proc = _run(target_repo, {"mumble": {"garbage": True}, **DELETE_ALL})

    assert proc.returncode == 0, proc.stderr
    assert _pool_status(target_repo) == {"mumble": "errored", "delete a.py": "kept"}


def test_experiment_over_its_time_budget_is_stopped_and_recorded(target_repo: Path) -> None:
    from sindri.core.state import read_state, write_state

    _init(target_repo, ("hang", "delete a.py"), goal="reduce lines by 30%")
    state_dir = target_repo / ".sindri/current"
    state = read_state(dir=state_dir)
    write_state(
        state.model_copy(update={
            "guardrails": state.guardrails.model_copy(update={"timeout_per_experiment_seconds": 2})
        }),
        dir=state_dir,
    )
    proc = _run(target_repo, {"hang": {"sleep": 60}, **DELETE_ALL})

    assert proc.returncode == 0, proc.stderr
    assert _records(target_repo, "experiment")[0]["status"] == "timeout"
    assert _pool_status(target_repo) == {"hang": "errored", "delete a.py": "kept"}


def test_reverted_experiments_new_files_do_not_leak_into_the_next_keep(target_repo: Path) -> None:
    """A reverted candidate that CREATED a file must not have it swept into the
    next kept commit (git reset --hard alone leaves untracked files behind)."""
    _init(target_repo, ("add a module", "delete a.py"), goal="reduce lines by 30%")
    recipes = {"add a module": {"new_file": "src/extra.py"}, **DELETE_ALL}
    proc = _run(target_repo, recipes)

    assert proc.returncode == 0, proc.stderr
    assert not (target_repo / "src/extra.py").exists(), "the reverted candidate's file lingered"
    assert "extra.py" not in _git(target_repo, "show", "--stat", "--format=", "HEAD")


def test_no_active_run(target_repo: Path) -> None:
    proc = _run(target_repo, {})
    assert proc.returncode == 2
    assert "no active run" in proc.stderr


def test_default_command_is_wired_into_the_cli() -> None:
    help_text = subprocess.run(
        [sys.executable, "-m", "sindri", "run", "--help"], capture_output=True, text=True, check=True
    ).stdout
    assert "--max-ticks" in help_text and "--script" in help_text
