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

Requirements:

- [`uv`](https://docs.astral.sh/uv/getting-started/installation/) — runs the backend in an isolated environment
- `git` ≥ 2.30
- `gh` CLI (authenticated) — needed only for `sindri-finalize` PR creation
- Claude Code, with `claude` on your `PATH` — every experiment runs in its own headless session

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

## Architecture

- **Python core** (`src/sindri/`) — statistics, state file I/O, git wrappers, pool ordering, termination predicates, PR body rendering, and **the loop driver** (`sindri run`): one process that picks each candidate, runs it, checks nothing protected was touched, and keeps or reverts.
- **Skills** (`skills/sindri-*/SKILL.md`) — prose prompts for the decisions that need Claude's inference: scaffolding a benchmark, proposing a candidate pool. They start the driver and act on its result; they do not run the loop.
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
