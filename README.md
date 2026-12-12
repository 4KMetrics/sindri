# sindri

A Claude Code plugin for bounded, target-driven optimization loops.

> In the myth, Sindri is the dwarf smith who forged Mjölnir by iterating under adversity — each hammer-strike tested, kept only if it survived. This plugin is the same pattern: make a change, benchmark it, keep it **only if an independent re-measurement confirms it's better**, revert otherwise, repeat until the target is hit or the pool of ideas is exhausted.

Inspired by [karpathy/autoresearch](https://github.com/karpathy/autoresearch) and [davebcn87/pi-autoresearch](https://github.com/davebcn87/pi-autoresearch), adapted to Claude Code.

**One commit per kept experiment. Git is the audit log. The forge runs one way.**

## Install

```text
/plugin install sindri@claude-community
/reload-plugins            # or relaunch Claude Code; commands are then live
```

Then, in any repo you want to optimize:

```text
/sindri:forge reduce bundle_bytes by 15%
```

That's it. No `pip install`, no virtualenv. The Python backend (`sindri-forge`)
is fetched on demand by [`uv`](https://docs.astral.sh/uv/). If `uv` isn't
installed, `/sindri:forge` prints a one-line install command and stops.

> Sindri is published in the Anthropic community marketplace
> (`anthropics/claude-plugins-community`). If you haven't added it yet:
> `/plugin marketplace add anthropics/claude-plugins-community`.
>
> To install straight from this repository instead, one line:
> `/plugin install sindri --marketplace 4KMetrics/sindri`

Requirements:

- [`uv`](https://docs.astral.sh/uv/getting-started/installation/) — runs the backend in an isolated environment
- `git` ≥ 2.30
- `gh` CLI (authenticated) — needed only for `sindri-finalize` PR creation
- Claude Code 2.1.287 or newer, with `claude` on your `PATH` — every experiment runs in its own headless session, and the live run pane needs that version

**First-run dogfood:** walk through [`docs/DOGFOOD.md`](docs/DOGFOOD.md) on a throwaway repo before pointing sindri at real code — it verifies every skill path and catches environment gaps before you commit an overnight run.

## Quickstart

```bash
# In the repo you want to optimize:
/sindri:forge reduce bundle_bytes by 15%
```

Sindri will:

1. Scaffold `.claude/scripts/sindri/benchmark.py` if missing (interactive; asks you to describe the measurement in natural language).
2. Scan your repo and draft a pool of 10–30 candidates.
3. Ask you to approve / edit the pool.
4. Check out a new branch `sindri/reduce-bundle-bytes-15pct` and run the baseline 3×.
5. Run the experiments back to back as a background task — each one in a fresh headless Claude Code session, each claimed win re-measured by sindri before it is committed.
6. When the target hits (or the pool drains with ≥1 win), push the branch and open a PR.

Check in anytime with `/sindri:status`. Halt with `/sindri:stop`. Abandon with `/sindri:clear`.

## Watching a run

While a run is going, Claude Code shows it without being asked:

- **A pane beside the chat** — progress toward the target, elapsed time, cost so far, and one row per candidate with its before and after numbers. It has a **Stop** button (the same as `/sindri:stop`). It opens once when a run starts and whenever you type `/sindri:status`; close it and it stays closed until you ask for it again.
- **One line under the prompt** — `sindri: ▶ 4/5 · −8.8% of −15% · $1.42`, for when the pane is closed or the window is narrow.
- **A toast per finished experiment**, and a desktop notification when the run ends.

`/sindri:status` prints the same picture as text, in any terminal:

```text
sindri: reduce bundle_bytes by 15%    sindri/reduce-bundle-bytes-15pct
  1,240,000 → 1,131,500 bundle_bytes  ████████████░░░░░░░░  −8.8% of −15%
  running · 8:25 · 1 kept · 1 reverted · 1 errored · 2 pending · $1.42

  ✔  1  Replace moment with date-fns   1,240,000 → 1,131,500 · kept · $0.62
  ✗  2  Inline the icon sprite         1,131,500 → 1,139,250.5 · reverted · $0.42
  !  3  Drop the lodash import         1,131,500 → 1,100,000 · checks failed · $0.38
  ▶  4  Lazy-load the settings route   running 0:35
  ·  5  Tree-shake the charts package
```

The pane only reads `.sindri/current/`; the one file it ever writes is the stop file. To keep it from opening by itself, turn off **Open the run pane automatically** in the plugin's options (`/plugin`, then sindri), or install with `claude plugin install sindri@claude-community --config auto_open_pane=false`.

**Your own dashboards.** If your Claude Code already exports OpenTelemetry, each finished experiment and each finished run also leaves as an event (`experiment_finished`, `run_finished`) carrying numbers and status words only — metric before and after, cost, turns, counts. Candidate names, the goal and the branch never leave your machine. With no exporter configured, nothing is sent.

## Commands

Type `/sindri:` in Claude Code and every action is right there in the autocomplete menu — eight
discrete, self-describing commands (no router, no guessing which sub-verb exists):

```text
> /sindri:
  /sindri:forge     <goal statement>   Start a new optimization run from a goal — bounded,
                                        target-driven experiments on any deterministic metric.
                                        With a run already active, resumes it.
  /sindri:status                       Print the status of the current run (or report none active).
  /sindri:stop                         Signal the current run to halt before its next experiment.
  /sindri:clear                        Abandon the current run — destructive; deletes state + branch.
  /sindri:setup                        Scaffold or repair the benchmark script for a run.
  /sindri:help                         Show the command list and a one-line overview of each.
  /sindri:loop                         ADVANCED. Run exactly one experiment, then stop.
  /sindri:finalize                     ADVANCED. Force a push + PR from the run's kept commits.
```

`forge`, `status`, `stop`, `clear`, `setup`, and `help` cover the normal lifecycle. `loop` and
`finalize` are advanced/debug paths — a live run does both on its own.

`/sindri:status` and `/sindri:stop` run without a permission prompt: each is allowed one exact,
harmless call (read the status; write the stop file). Everything that starts a run, pushes a branch
or deletes one still asks. Claude can run `forge`, `status` and `setup` for you when you ask in
plain words; `stop`, `clear`, `loop`, `finalize` and `help` only run when you type them (stopping
throws away the experiment in flight, so it takes a person: the command or the pane's button).

## Architecture

- **Python core** (`src/sindri/`) — statistics, state file I/O, git wrappers, pool ordering, termination predicates, PR body rendering, and **the loop driver** (`sindri run`): one process that picks each candidate, runs it, checks nothing protected was touched, and keeps or reverts.
- **Skills** (`skills/*/SKILL.md`) — the eight commands you type (`skills/forge`, `skills/status`, …) and four internal ones (`skills/sindri-*`) holding the decisions that need Claude's inference: scaffolding a benchmark, proposing a candidate pool. They start the driver and act on its result; they do not run the loop.
- **Run pane** (`hooks/`) — a small TypeScript module Claude Code loads with the plugin. It reads the run's two state files and draws the pane, the status line, the toasts and the telemetry events. It never runs an experiment.
- **Experiment sessions** — the driver starts one headless Claude Code session per candidate (prompt: `src/sindri/prompts/experiment.md`). Fresh context per experiment, no context bleed.
- **Measurement integrity** — a keep is committed on a re-measurement the backend runs *itself* (the trusted, tracked benchmark, in an isolated worktree), never the experiment agent's self-report. The agent proposes a win; vetted code certifies it.

### What the unattended sessions can do

You approve the candidate pool once; after that nobody is asked anything. Each experiment session may edit files and run shell commands in the repo. It is blocked from committing, pushing, switching branches, rewriting history, spawning subagents, and anything that would need a permission prompt (web access, MCP tools — allow those in your own Claude Code settings if a candidate needs them). After every experiment the driver checks that the branch, `HEAD`, and `.sindri/` are exactly as it left them, and stops the run without committing if not. The blocks are deny rules, not a sandbox: for untrusted code, run sindri in a container.

The run lives as long as its driver, which is a background task of your Claude Code session. Close the session and the run pauses; `/sindri:forge` resumes it. To run without a session at all, start the driver yourself from the repo: `uvx --from sindri-forge python -m sindri run`.

See [`docs/design/adr-002-backend-owned-loop.md`](docs/design/adr-002-backend-owned-loop.md) for why the backend owns the loop, [`docs/superpowers/specs/2026-04-19-sindri-design.md`](docs/superpowers/specs/2026-04-19-sindri-design.md) for the original design, and [`docs/security.md`](docs/security.md) for the secret-scanning / leak-prevention setup.

## Development

```bash
uv pip install -e ".[dev]"
pytest                                            # all test layers
pytest -m "not e2e" -q                            # skip the slow end-to-end loop test
pytest tests/unit/test_plugin_artifacts.py -v     # just artifact validity checks
./scripts/smoke.sh                                # plumbing smoke in a throwaway repo
claude plugin validate .                          # manifest, skills, and the pane module
claude plugin test .                              # the pane's own tests (hooks/*.test.ts*)
./scripts/run-plugin-evals.sh                     # skill checks against a real model (costs money)
```

### Local plugin install (contributors)

```bash
git clone https://github.com/4KMetrics/sindri.git ~/src/sindri
cd /path/to/repo-you-want-to-optimize
claude --plugin-dir ~/src/sindri   # loads your checkout for this session only
```

`--plugin-dir` is the supported way to run an unpublished checkout; relaunch to pick up edits to
commands or skills. Check the artifacts any time with `claude plugin validate ~/src/sindri`.

To test local backend edits (instead of the published package), point the
launcher at your checkout before running `/sindri:forge`:

```bash
export SINDRI_FORGE_SOURCE="$(pwd)"
```

A local directory runs as an editable install, so each edit takes effect on the next call.
`SINDRI_AGENT_CMD` replaces the experiment session with any command that reads the experiment
prompt on stdin and prints the result JSON — the end-to-end tests use it to drive the real loop
without a model.

## License

MIT
