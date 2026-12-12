---
name: forge
description: Start a new sindri optimization run from a goal statement — bounded, target-driven experiments on any deterministic metric.
argument-hint: <goal statement>  e.g. reduce bundle_bytes by 15%
---

# /sindri:forge — start (or resume) an optimization run

The user's goal statement is in `$ARGUMENTS`.

## Routing

- **Active run exists** (`.sindri/current/` is present): do **not** start a new run. Tell the user *"There's already an active run — resuming it. Abandon it with `/sindri:clear` to start fresh."* and invoke skill `sindri-loop`, which restarts the driver (harmless if one is already running: the second backs off).
- **No goal given** (`$ARGUMENTS` is empty) and no active run: print the two accepted shapes and stop — do **not** guess a goal:
  - `reduce <metric> by <N>%`     e.g. `reduce bundle_bytes by 15%`
  - `increase <metric> by <N>%`   e.g. `increase test_coverage by 10%`

  Ask the user to re-run `/sindri:forge` with one of these.
- **Otherwise**: invoke skill `sindri-start` with `$ARGUMENTS` as the goal statement.

## Invariants

- **One run per repo.** Never start a new run while `.sindri/current/` exists.
- **Never start from an unparseable goal.** `sindri-start` normalizes and confirms before touching git.

## After dispatch

`sindri-start` produces all user-visible output and ends by starting the loop driver as a background task. The driver — a backend process, not you — runs every experiment. When it exits you are re-invoked; `sindri-loop` says what to do with its summary (on a clean termination with ≥1 kept commit, that is `sindri-finalize`: push the branch and open the PR).
