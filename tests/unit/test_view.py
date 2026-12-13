"""The run view: one picture of a run, shared by `status` and the live pane."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from sindri.core import view as view_mod
from sindri.core.state import read_jsonl, read_state
from sindri.core.validators import JsonlTerminated
from sindri.core.view import build_view, render_text

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "run_view"
CASES = json.loads((FIXTURE / "format_cases.json").read_text(encoding="utf-8"))
NOW = datetime.fromisoformat(CASES["now"].replace("Z", "+00:00"))


def _view(*, lock_held: bool = True, extra: tuple[object, ...] = (), now: datetime = NOW):
    records = [*read_jsonl(FIXTURE / "sindri.jsonl"), *extra]
    return build_view(read_state(dir=FIXTURE), records, now=now, lock_held=lock_held)


def _terminated() -> JsonlTerminated:
    return JsonlTerminated(
        ts=NOW, run_id="r-fixture", reason="pool_empty", final_metric=1131500.0,
        delta_pct=-8.75, kept=1, reverted=1, errored=1, wall_clock_seconds=470,
        auto_finalize=True,
    )


class TestBuildView:
    def test_matches_the_shared_fixture(self) -> None:
        """`expected.json` is the contract `hooks/view.ts` is held to as well."""
        expected = json.loads((FIXTURE / "expected.json").read_text(encoding="utf-8"))
        assert json.loads(_view().model_dump_json()) == expected

    def test_a_run_in_flight(self) -> None:
        v = _view()
        assert v.state == "running"
        assert (v.kept, v.reverted, v.errored, v.pending) == (1, 1, 1, 2)
        running = [r for r in v.rows if r.status == "running"]
        assert [(r.id, r.running_seconds) for r in running] == [(4, 35)]

    def test_progress_is_the_share_of_the_target_reached(self) -> None:
        v = _view()
        assert v.delta_pct == -8.75
        assert v.progress == pytest.approx(8.75 / 15, abs=1e-4)

    def test_cost_is_summed_from_what_each_session_reported(self) -> None:
        v = _view()
        assert v.cost_usd == 1.42
        assert [r.cost_usd for r in v.rows] == [0.62, 0.42, 0.38, None, None]
        assert [r.turns for r in v.rows] == [14, 9, 11, None, None]

    def test_without_the_lock_nothing_is_running(self) -> None:
        """A dispatch with no result and no lock means the driver is gone: the
        candidate is simply still pending, not 'running' forever."""
        v = _view(lock_held=False)
        assert v.state == "idle"
        assert [r.status for r in v.rows][3] == "pending"
        assert all(r.running_seconds is None for r in v.rows)
        assert v.pending == 2

    def test_between_experiments_a_live_driver_is_still_running(self) -> None:
        """The driver holds its lock while it re-measures and commits, after the
        experiment's result is logged. The run is not 'paused' then."""
        from sindri.core.validators import JsonlExperiment

        done = JsonlExperiment(
            ts=NOW, run_id="r-fixture", id=4, candidate="Lazy-load the settings route",
            reps_used=3, metric_before=1131500.0, metric_after=1131500.0, delta=0.0,
            confidence_ratio=1.0, status="regressed",
        )
        v = _view(extra=(done,))
        assert v.state == "running"
        assert all(r.status != "running" for r in v.rows)
        assert "  running · " in render_text(v)

    def test_a_terminated_run_is_finished_with_its_recorded_duration(self) -> None:
        v = _view(extra=(_terminated(),), now=NOW + timedelta(hours=5))
        assert (v.state, v.reason, v.elapsed_seconds) == ("finished", "pool_empty", 470)
        assert all(r.status != "running" for r in v.rows)

    def test_increase_goals_count_progress_upward(self) -> None:
        state = read_state(dir=FIXTURE)
        state = state.model_copy(update={
            "goal": state.goal.model_copy(update={"direction": "increase", "target_pct": 10.0}),
            "current_best": 1302000.0,
        })
        v = build_view(state, [], now=NOW, lock_held=False)
        assert v.delta_pct == 5.0
        assert v.progress == 0.5

    def test_progress_never_leaves_zero_to_one(self) -> None:
        state = read_state(dir=FIXTURE)
        worse = state.model_copy(update={"current_best": 1500000.0})
        far = state.model_copy(update={"current_best": 100.0})
        assert build_view(worse, [], now=NOW, lock_held=False).progress == 0.0
        assert build_view(far, [], now=NOW, lock_held=False).progress == 1.0


class TestFormatting:
    @pytest.mark.parametrize(("value", "text"), CASES["num"])
    def test_num(self, value: float, text: str) -> None:
        assert view_mod.num(value) == text

    @pytest.mark.parametrize(("value", "text"), CASES["signed_pct"])
    def test_signed_pct(self, value: float, text: str) -> None:
        assert view_mod.signed_pct(value) == text

    @pytest.mark.parametrize(("value", "text"), CASES["clock"])
    def test_clock(self, value: int, text: str) -> None:
        assert view_mod.clock(value) == text

    @pytest.mark.parametrize(("value", "text"), CASES["bar"])
    def test_bar(self, value: float, text: str) -> None:
        assert view_mod.bar(value) == text


class TestRenderText:
    def test_the_status_text(self) -> None:
        assert render_text(_view()).splitlines() == [
            "sindri: reduce bundle_bytes by 15%    sindri/reduce-bundle-bytes-15pct",
            "  1,240,000 → 1,131,500 bundle_bytes  ████████████░░░░░░░░  −8.8% of −15%",
            "  running · 8:25 · 1 kept · 1 reverted · 1 errored · 2 pending · $1.42",
            "",
            "  ✔  1  Replace moment with date-fns   1,240,000 → 1,131,500 · kept · $0.62",
            "  ✗  2  Inline the icon sprite         1,131,500 → 1,139,250.5 · reverted · $0.42",
            "  !  3  Drop the lodash import         1,131,500 → 1,100,000 · checks failed · $0.38",
            "  ▶  4  Lazy-load the settings route   running 0:35",
            "  ·  5  Tree-shake the charts package",
        ]

    def test_a_finished_run_says_why(self) -> None:
        text = render_text(_view(extra=(_terminated(),)))
        assert "finished (pool_empty) · 7:50 · 1 kept" in text

    def test_a_paused_run_says_so(self) -> None:
        assert "  paused · " in render_text(_view(lock_held=False))


def test_pane_testdata_is_in_sync_with_the_fixture() -> None:
    """hooks/testdata.ts is generated from the fixture. If this fails:
    `python scripts/gen_pane_testdata.py`."""
    spec = importlib.util.spec_from_file_location(
        "gen_pane_testdata", REPO_ROOT / "scripts" / "gen_pane_testdata.py"
    )
    assert spec and spec.loader
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert gen.TARGET.read_text(encoding="utf-8") == gen.render(), (
        "hooks/testdata.ts is stale — run: python scripts/gen_pane_testdata.py"
    )
