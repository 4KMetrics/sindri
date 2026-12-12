# Plan — backend-owned experiment loop

- **Decision:** Nimesh, 2026-12-11 — option C. The Python backend drives the loop; Claude is only the
  experiment leaf. Rationale and consequences: `docs/design/adr-002-backend-owned-loop.md`.
- **Branch:** `feat/backend-owned-loop`, stacked on `fix/plugin-platform-conformance` (PR #79).

## User journeys

| Journey | Before | After |
|---|---|---|
| Start | `/sindri:forge <goal>` → approve pool → wakeup every 60s | Same front door. After approval the skill starts `sindri run` as a background task in the session |
| Watch | `/sindri:status` | Same, plus the background task's own progress lines |
| Stop | `/sindri:stop`, honored at the next wakeup | Same command, honored before the next experiment |
| Finish | Loop skill invokes `sindri-finalize` | `run` exits with a JSON summary; the session is re-invoked and finalizes when `auto_finalize` is true |
| Resume after the session closed | A new wakeup never came; run stranded | `/sindri:forge` on an active run restarts the driver (the lock prevents two) |
| Single manual tick | `/sindri:loop` runs the skill once | `/sindri:loop` runs `sindri run --max-ticks 1` |
| No Claude Code session at all | Not possible | `uvx --from sindri-forge python -m sindri run` in any terminal |

## Edge cases the driver must handle

- Stop sentinel present at the top of a tick → `halted_by_user`, before taking the lock.
- Lock held by a live driver → exit 1, no work.
- Not on the run branch → exit 2 before any experiment.
- Dirty tree from an interrupted experiment → reset, then continue.
- Leaf cannot run at all (no `claude`, not logged in, API failure) → abort, candidate stays pending.
- Leaf runs but returns nothing valid → record `errored`.
- Leaf exceeds the per-experiment timeout → kill its process group, record `timeout`.
- Leaf moved `HEAD`, switched branch, or wrote `.sindri/` → abort, no commit, no reset.
- Claimed improvement that the backend cannot reproduce → reset, recorded under the verified status.
- Driver killed mid-tick → lock released on the way out; next start resets the tree and re-picks.

## Steps

- [x] ADR-002.
- [x] `core/termination.run_counters` — pure counter derivation from the run log.
- [x] `sindri/agent.py` — prompt rendering, leaf command, output parsing, process-group timeout.
- [x] `sindri/loop.py` — the driver, composing the existing seam subcommands.
- [x] `sindri run` subcommand (`--max-ticks`, `--script`, `--checks`).
- [x] Experiment prompt moves into the package (`src/sindri/prompts/experiment.md`).
- [x] Plugin: delete `skills/sindri-loop`, `prompts/`; update `sindri-start`, `forge`, `loop`, `stop`,
      `finalize`, `help`.
- [x] Docs: README, AGENTS.md, DOGFOOD.
- [x] Dogfood: a real multi-experiment run through `sindri run` with the real leaf.

## Found along the way (fixed in this branch)

- `git reset --hard` left a reverted experiment's new files behind; the next experiment was measured
  with them and `git add -A` committed them. `reset_hard_to_head` now also cleans untracked files.
- `SINDRI_FORGE_SOURCE=<dir>` ran a stale build: `uvx --from <dir>` caches the tool environment per
  version. A local directory now runs editable.
- A first experiment blocked by Claude Code permissions burned the whole pool as `errored` in the
  first real run. The driver now stops on it and names the denied action.

## Dogfood record (Claude Code 2.1.346, real leaf)

- `sindri run`, 3 candidates: 1 reverted, 2 kept, target hit, 36 s wall clock, $1.28 total leaf cost.
- `/sindri:loop` headless: skill started the driver in the background, was re-invoked on exit,
  reported the kept experiment. Orchestrating session: 2 turns.
- `/sindri:forge` on the active run: resumed, ran to target, handed off to `sindri-finalize`, which
  re-validated the tip and stopped cleanly at the push (no remote in the throwaway repo).
- Not exercised: a fresh interactive `/sindri:forge` start (pool approval) and a real push + PR.

## Testing strategy

- Unit: counters, prompt rendering, output parsing (envelope, bare JSON, garbage), leaf command shape.
- End to end (`pytest -m e2e`): `sindri run` against a throwaway repo with a scripted agent
  (`SINDRI_AGENT_CMD`) — target hit, all reverted, stop sentinel, lock held, wrong branch, agent
  tampering with git and with `.sindri/`, unverifiable claim, agent unavailable, timeout, `--max-ticks`.
- Real leaf: one headless dogfood run, recorded in the PR.
