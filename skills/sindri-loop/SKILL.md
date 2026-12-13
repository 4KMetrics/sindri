---
name: sindri-loop
description: Starts the sindri loop driver for the active run as a background task, and acts on its summary when it exits (finalize, report, or relay an error). Used by sindri-start once a run is initialized, by /sindri:forge to resume a run, and by /sindri:loop for a single experiment. Do not invoke for anything else.
user-invocable: false
---

# sindri-loop — start the driver, act on its exit

The loop itself is **not yours to run**. The backend command `run` drives it in one process: for each candidate it starts a fresh headless Claude Code session to apply and measure the change, re-measures any claimed win itself, then commits or reverts — until the run terminates. Your job is the two ends: start it, and act on how it ended.

`FORGE` is this plugin's backend launcher, at the absolute path `${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh` (Claude Code fills in the plugin root when it loads this file). Shell variables do not survive from one Bash call to the next, so begin every Bash call that uses it with `FORGE="${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh"`. If that path was not filled in (it still begins with `${`), this Claude Code is too old to substitute it: the plugin root is then two directories above this file.

## 1. Start the driver

Start it with the Bash tool as a **background task** (`run_in_background: true`), with nothing else in the command:

```bash
FORGE="${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh"; "$FORGE" run
```

For a single manual experiment (`/sindri:loop`), add `--max-ticks 1`.

Then tell the user it is running, and stop. Claude Code re-invokes you when the task exits — an experiment can take many minutes, and a run can take hours.

## 2. When the driver exits

Its **last stdout line is a JSON summary**; its stderr holds one progress line per experiment. Act on the summary:

| Summary | What you do |
|---|---|
| `"terminated": true`, `"auto_finalize": true` | Invoke skill `sindri-finalize`. |
| `"terminated": true`, `"auto_finalize": false`, `"kept": 0` | Report: *"sindri: run ended (`<reason>`). 0 kept out of `<experiments_run>` tried. No PR created. See `.sindri/current/`."* |
| `"terminated": true`, `"auto_finalize": false`, `"kept"` ≥ 1 | Report the reason and the kept count, and that `/sindri:finalize` ships the kept commits if the user wants them. |
| `"terminated": false`, `"experiments_this_invocation"` set, no `error` | A `--max-ticks` run finished its experiments; the run is still active. Report the latest progress line. |
| `"backoff": true` (exit 1) | Another driver is already running this run. Say so. Nothing else. |
| `"error"` (exit 2) | Relay the driver's stderr message **verbatim**. State is preserved. Do not restart it yourself — the user decides after reading the message. |
| `"interrupted": true` | The driver was stopped mid-run. The run is still active; `/sindri:forge` resumes it. |

## Anti-patterns

- **Never run an experiment yourself.** Not with a subagent, not by hand. Only the driver picks, measures, keeps, and reverts.
- **Never `git commit`, `git reset`, or edit `.sindri/`.** The backend owns every one of those.
- **Never use `ScheduleWakeup` or poll the task.** The exit notification is the only signal you need.
- **Never restart the driver after an error exit** without the user asking. An error means stop the line.
- **Never finalize unless the summary says `"auto_finalize": true`** or the user asks for `/sindri:finalize`.
