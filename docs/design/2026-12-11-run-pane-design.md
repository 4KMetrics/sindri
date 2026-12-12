# Design: a live run pane, and the rest of the current plugin platform

- **Status:** Built on `feat/run-pane`. Scope widened on 2026-12-11 by Nimesh's direction ("I want to
  have all the features ... all the modernization"); this document records what was built and why.
  The real pane has not been seen by a person yet (see Risks).
- **Date:** 2026-12-11
- **Stacks on:** PR #80 (the cost and turn numbers come from what it logs).

## Intent

Nimesh's words: "a visual flow for the tests that are running which show the stats", "a prettier
status in TUI or something", "I want the newest features", and then "I want to have all the
features".

Before this, `/sindri:status` printed six lines when asked. Since #80 the loop runs as a background
task, so while a run was going the chat showed nothing at all.

## What you see

A pane beside the chat. It opens when a run starts and redraws as experiments finish:

```
 reduce bundle_bytes by 15%                         running  8:25

 1,240,000 → 1,131,500 bundle_bytes   −8.8% of −15%
 ███████████████████████████░░░░░░░░░░░░░░░░░░░

 ✔ 1 kept   ✗ 1 reverted   ! 1 errored   · 2 pending        $1.42

 ✔ 1  Replace moment with date-fns     1,240,000 → 1,131,500 · kept · $0.62
 ✗ 2  Inline the icon sprite           1,131,500 → 1,139,250.5 · reverted · $0.42
 ! 3  Drop the lodash import           1,131,500 → 1,100,000 · checks failed · $0.38
 ▶ 4  Lazy-load the settings route     running 0:35
 · 5  Tree-shake the charts package

 [ Stop ] [ Close ]
```

`running` is a filled badge (`finished` turns green when the target was hit), the
bar is the terminal's own progress bar, and the outcomes line up in a column.
As the pane narrows a candidate takes two lines, then one clipped line with only
its outcome word, then a window around the running one.

One line under the prompt during a run: `sindri: ▶ 4/5 · −8.8% of −15% · $1.42`. A toast per finished
experiment. A notification when the run ends. `/sindri:status` prints the same picture as text.

## Goals

- See, without asking, which experiment is running, what each finished one did to the number, and
  what the run has cost.
- Use every part of the current Claude Code plugin platform that fits Sindri, not a subset.

## Non-goals

- A separate full-screen terminal program (`status --watch`).
- Charts or history across past runs.

## Anti-goals

- The pane must never write inside `.sindri/`, with one exception: the stop file, which is the
  documented way to halt a run. The driver treats any other change there during an experiment as
  tampering and aborts the run.
- The code must do nothing in a project that has no Sindri run. It ships to every user of the plugin
  and loads in every session. (Built: one `exists` check at session start, no timer.)
- A broken pane must not break a run. Skills keep working if the pane fails to load. (Claude Code
  skips a failing hook and carries on.)
- Nothing that names the user's work leaves the machine. Telemetry carries numbers and status words.

## Approaches considered

1. **Prettier `/sindri:status` snapshot.** Cheapest, works everywhere, never updates by itself.
2. **Snapshot plus `sindri status --watch`** in a second terminal pane. Live, works without Claude
   Code, but it is a second window and a command to type. This was the agent's recommendation.
3. **A pane inside Claude Code.** No second window. Only works inside Claude Code.

**Picked: 3**, by Nimesh ("I want the newest features"). Approach 1 was built as well, because the
pane and the text status share one view of the run.

## What was adopted from the platform

| Feature | Where | What it does for Sindri |
|---|---|---|
| Hooks module ("mod") | `hooks/register.tsx` | pane, status line, toasts, notification |
| Pane with buttons | same | the run, with Stop and Close |
| Plugin telemetry | same | `experiment_finished`, `run_finished` to the user's own collector |
| State contract | `types/index.d.ts`, `plugin.json` `types` | the validator checks the pane's stored state |
| `userConfig` | `plugin.json` | `auto_open_pane` |
| `engines` | `plugin.json` | Claude Code 2.1.287 or newer |
| Skills instead of `commands/` | `skills/<name>/` | the eight commands, same typed names |
| `disable-model-invocation` | `stop`, `clear`, `loop`, `finalize`, `help` | only a person can stop, abandon or force-finalize |
| `allowed-tools` | `status`, `stop` | no permission prompt for the two harmless calls |
| `claude plugin test` | `hooks/*.test.ts*`, CI | the pane is tested against the engine |
| `claude plugin eval` | `evals/`, `scripts/run-plugin-evals.sh` | skills checked against a real model |
| One-line install | README | `/plugin install sindri --marketplace 4KMetrics/sindri` |
| Icon | `.claude-plugin/icon.png` | the logo Nimesh supplied: centred, resized to 1024 px, background made transparent |

## What was left out, and why

- **Monitors.** Each line a monitor prints wakes Claude. That puts a model turn back on every
  experiment, which is what the backend-owned loop (#80) removed.
- **Plugin subagents.** The experiment runs in its own headless session with its own tool rules;
  a subagent of the chat session would share the chat's permissions and context.
- **MCP server, LSP, output styles, themes, sounds, `bin/`.** Sindri has nothing for them to do.

## Decisions (the agent's calls, open to correction)

- **The pane reads the two state files itself**, in TypeScript, instead of calling
  `sindri status --json`. A backend call from the pane would start `uv` every two seconds and could
  raise a permission prompt. The cost is two implementations of one view; a shared fixture
  (`tests/fixtures/run_view/`) holds both to the same answer, and a pytest fails if the TypeScript
  test data is stale.
- **Polling by timer, only while a run exists:** every 2 s while a driver is working the run, every
  15 s when a run is paused or finished, not at all when there is no run. Any call of the
  launcher makes it look at once.
- **The pane opens by itself once per run.** Closed, it stays closed until `/sindri:status`,
  `/sindri:forge` or `/sindri:loop` is typed.
- **Stop writes the same `HALT` file as `/sindri:stop`.** No new stop mechanism.
- **Permission prompts stay on everything that changes something.** Only the status read and the
  stop file skip the prompt. Pre-approving the calls that start a run or push a branch is a security
  decision left to Nimesh.
- **Evals are not in CI.** They need a model credential in the repository's secrets and spend money
  on every run; that is Nimesh's decision.

## Risks not yet closed

- **Nobody has seen the real pane.** It is drawn in the engine's test harness on the terminal,
  desktop and VS Code surfaces, and a real headless session loaded the module and set the status
  line. The first interactive run needs Nimesh's eyes.
- **Marketplace review.** The validator says the plugin directory "has rules of its own" for plugins
  that ship code and does not apply them locally. Whether the nightly community sync accepts Sindri
  with this code in it is unknown until a release tries.
- **Stopping mid-experiment still aborts that experiment** (ADR-001: the stop file sits inside the
  protected folder). Recommended follow-up, not done here because it changes ADR-001: leave the stop
  file out of the tamper check so a stop lets the running experiment finish.
- **Two sessions open on one project** both send telemetry, so events arrive twice.
