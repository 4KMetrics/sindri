"""One read-only picture of a run, for anything that displays it.

`build_view` folds the state file and the run log into a `RunView`; `render_text`
draws that as the `status` text. The live pane in Claude Code (`hooks/view.ts`)
derives the same picture from the same two files. Both are held to
`tests/fixtures/run_view/expected.json`, so they cannot drift apart silently.

Pure: no file I/O, no clock. The caller passes `now` and whether the tick lock
is held.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from sindri.core.validators import (
    JsonlEvent,
    JsonlExperiment,
    JsonlTerminated,
    SindriState,
)

RowStatus = Literal["pending", "running", "kept", "reverted", "errored", "check_failed"]


class ViewRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    name: str
    status: RowStatus
    # The experiment's own verdict (`regressed`, `timeout`, ...); None until it ran.
    result: str | None = None
    before: float | None = None
    after: float | None = None
    cost_usd: float | None = None
    turns: int | None = None
    # Seconds the experiment has been running; only for the `running` row.
    running_seconds: int | None = None


class RunView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Tells one run from the next, so a display never compares across runs.
    run_id: str
    goal: str
    metric: str
    direction: Literal["reduce", "increase"]
    target_pct: float
    branch: str
    baseline: float
    current: float
    # Signed change against the baseline, in percent: -20.0 for "down a fifth".
    delta_pct: float
    # Share of the target reached, clamped to 0..1.
    progress: float
    # running: a driver is working the run. idle: a run exists, no driver has it.
    # finished: the run has its terminated record.
    state: Literal["running", "idle", "finished"]
    reason: str | None = None
    elapsed_seconds: int
    kept: int
    reverted: int
    errored: int
    pending: int
    cost_usd: float
    rows: list[ViewRow]


def _round(value: float, digits: int) -> float:
    """Round half up, spelled out so `hooks/view.ts` can do the identical
    arithmetic. Python's `round` is banker's rounding; JavaScript's is not."""
    scale = 10**digits
    return math.floor(value * scale + 0.5) / scale


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def build_view(
    state: SindriState,
    records: Sequence[object],
    *,
    now: datetime,
    lock_held: bool,
) -> RunView:
    baseline = state.baseline.value
    current = state.current_best if state.current_best is not None else baseline
    delta_pct = ((current - baseline) / baseline) * 100 if baseline else 0.0
    toward = -delta_pct if state.goal.direction == "reduce" else delta_pct
    progress = min(1.0, max(0.0, toward / state.goal.target_pct))

    experiments: dict[int, JsonlExperiment] = {}
    cost: dict[int, float] = {}
    turns: dict[int, int] = {}
    dispatched_at: dict[int, datetime] = {}
    in_flight: int | None = None
    terminated: JsonlTerminated | None = None

    for rec in records:
        if isinstance(rec, JsonlExperiment):
            experiments[rec.id] = rec
            if in_flight == rec.id:
                in_flight = None
        elif isinstance(rec, JsonlTerminated):
            terminated = rec
            in_flight = None
        elif isinstance(rec, JsonlEvent):
            details = rec.details or {}
            cid = details.get("candidate_id")
            if not isinstance(cid, int) or isinstance(cid, bool):
                continue
            if rec.event == "candidate_dispatched":
                in_flight = cid
                dispatched_at[cid] = rec.ts
            elif rec.event == "candidate_returned":
                spent = _num(details.get("cost_usd"))
                if spent is not None:
                    cost[cid] = cost.get(cid, 0.0) + spent
                n = details.get("num_turns")
                if isinstance(n, int) and not isinstance(n, bool):
                    turns[cid] = turns.get(cid, 0) + n

    # A dispatch with no result only means "running" while the tick lock is held;
    # without it the driver is gone and the candidate is simply still pending.
    running_id = in_flight if lock_held and terminated is None else None

    rows: list[ViewRow] = []
    for cand in state.pool:
        exp = experiments.get(cand.id)
        row = ViewRow(
            id=cand.id,
            name=cand.name,
            status=cand.status,
            result=exp.status if exp else None,
            before=exp.metric_before if exp else None,
            after=exp.metric_after if exp else None,
            cost_usd=_round(cost[cand.id], 2) if cand.id in cost else None,
            turns=turns.get(cand.id),
        )
        if cand.id == running_id and cand.status == "pending":
            row.status = "running"
            row.running_seconds = max(0, int((now - dispatched_at[cand.id]).total_seconds()))
        rows.append(row)

    if terminated is not None:
        run_state: Literal["running", "idle", "finished"] = "finished"
        elapsed = terminated.wall_clock_seconds
    else:
        # The driver holds the lock from before an experiment until after it
        # has re-measured and committed, so "held" is "running" even when no
        # candidate is in flight.
        run_state = "running" if lock_held else "idle"
        elapsed = max(0, int((now - state.started_at).total_seconds()))

    return RunView(
        run_id=state.run_id,
        goal=(
            f"{state.goal.direction} {state.goal.metric_name} by "
            f"{signed_pct(state.goal.target_pct)[1:]}"
        ),
        metric=state.goal.metric_name,
        direction=state.goal.direction,
        target_pct=state.goal.target_pct,
        branch=state.branch,
        baseline=baseline,
        current=current,
        delta_pct=_round(delta_pct, 2),
        progress=_round(progress, 4),
        state=run_state,
        reason=terminated.reason if terminated else None,
        elapsed_seconds=elapsed,
        kept=sum(1 for r in rows if r.status == "kept"),
        reverted=sum(1 for r in rows if r.status == "reverted"),
        errored=sum(1 for r in rows if r.status in {"errored", "check_failed"}),
        pending=sum(1 for r in rows if r.status in {"pending", "running"}),
        cost_usd=_round(sum(cost.values()), 2),
        rows=rows,
    )


# ---- text ----

_BAR_CELLS = 20
_MARK = {"kept": "✔", "reverted": "✗", "errored": "!", "check_failed": "!",
         "running": "▶", "pending": "·"}


def clock(seconds: int) -> str:
    """`0:24`, `12:05`, `1:02:03`."""
    hours, rest = divmod(max(0, seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def bar(progress: float, cells: int = _BAR_CELLS) -> str:
    # Half a cell rounds up, as JavaScript's Math.round does in the pane.
    filled = math.floor(min(1.0, max(0.0, progress)) * cells + 0.5)
    return "█" * filled + "░" * (cells - filled)


def num(value: float) -> str:
    """`1,234,567`, `40`, `12.5` — never scientific notation, at most 2 decimals."""
    rounded = _round(value, 2)
    if rounded.is_integer():
        return f"{int(rounded):,}"
    return f"{rounded:,.2f}".rstrip("0").rstrip(".")


def signed_pct(value: float) -> str:
    """`−20%`, `+3.5%`, `0%` — a real minus sign, one decimal at most."""
    shown = f"{_round(abs(value), 1):.1f}".rstrip("0").rstrip(".")
    if shown == "0":
        return "0%"
    return f"{'−' if value < 0 else '+'}{shown}%"


def headline(view: RunView) -> str:
    target = -view.target_pct if view.direction == "reduce" else view.target_pct
    return (
        f"{num(view.baseline)} → {num(view.current)} {view.metric}  {bar(view.progress)}  "
        f"{signed_pct(view.delta_pct)} of {signed_pct(target)}"
    )


def summary(view: RunView) -> str:
    lead = {"running": "running", "idle": "paused",
            "finished": f"finished ({view.reason})"}[view.state]
    parts = [lead, clock(view.elapsed_seconds), f"{view.kept} kept", f"{view.reverted} reverted"]
    if view.errored:
        parts.append(f"{view.errored} errored")
    if view.pending:
        parts.append(f"{view.pending} pending")
    if view.cost_usd:
        parts.append(f"${view.cost_usd:.2f}")
    return " · ".join(parts)


def _outcome(row: ViewRow) -> str:
    if row.status == "running":
        return f"running {clock(row.running_seconds or 0)}"
    if row.status == "pending":
        return ""
    parts = []
    if row.before is not None and row.after is not None:
        parts.append(f"{num(row.before)} → {num(row.after)}")
    parts.append(row.status if row.status != "check_failed" else "checks failed")
    if row.cost_usd is not None:
        parts.append(f"${row.cost_usd:.2f}")
    return " · ".join(parts)


def render_text(view: RunView) -> str:
    lines = [
        f"sindri: {view.goal}    {view.branch}",
        f"  {headline(view)}",
        f"  {summary(view)}",
        "",
    ]
    width = max((len(r.name) for r in view.rows), default=0)
    for row in view.rows:
        outcome = _outcome(row)
        line = f"  {_MARK[row.status]} {row.id:>2}  {row.name:<{width}}"
        lines.append(f"{line}  {outcome}" if outcome else line.rstrip())
    return "\n".join(lines)
