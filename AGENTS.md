# AGENTS.md — sindri

Canonical, tool-neutral context for any AI agent (Claude Code, Gemini CLI, …) working in this repo.
`CLAUDE.md` and `GEMINI.md` are loaders that point here — edit **this** file, not the loaders.

## What sindri is

A Claude Code plugin for **bounded, target-driven optimization loops**: make a change, benchmark it,
keep it if it's better, revert otherwise — repeat until the target is hit or the idea pool is
exhausted. One commit per kept experiment; git is the audit log. Named for the dwarf smith who forged
Mjölnir by iterating under adversity.

The published PyPI distribution is **`sindri-forge`** (the name `sindri` was taken by an unrelated
ZK-proof SDK); the imported module is still `sindri`.

## Architecture

- **Python core** — `src/sindri/core/`. Pure functions only: statistics, state file I/O
  (`core/state.py`), git wrappers, pool ordering, termination predicates, PR-body rendering. The CLI
  (`src/sindri/cli.py`, entry `src/sindri/__main__.py`) dispatches subcommands
  (`init`, `validate-benchmark`, `detect-mode`, `read-state`, `pick-next`, `record-result`,
  `check-termination`, `generate-pr-body`, `archive`, `status`, the seam verbs `commit-kept` /
  `reset-tree` / `verify-candidate` / `record-terminated` / `log-event` / `push-branch`, and `run`).
- **Loop driver** — `src/sindri/loop.py` (`sindri run`). One process drives the whole loop. It
  *sequences only*: reads go through `core/` in-process, every mutation goes through a seam
  subcommand as a subprocess, so each contract has one implementation. See
  `docs/design/adr-002-backend-owned-loop.md` before changing it.
- **Experiment leaf** — `src/sindri/agent.py`. Renders `src/sindri/prompts/experiment.md`, runs one
  headless `claude -p` session per candidate with an explicit allow/deny tool list, and validates the
  result against `SubagentResult`. "Leaf ran and failed" is a recorded result; "leaf could not run"
  raises `AgentUnavailable` and aborts the run without spending the candidate.
- **Internal skills** — `skills/sindri-*/SKILL.md`. Prose prompts for decisions needing inference:
  `sindri-start`, `sindri-loop` (starts the driver as a background task and acts on its exit
  summary — it must never sequence experiments itself), `sindri-finalize`,
  `sindri-scaffold-benchmark`. Auto/model-invoked, never typed by users (`user-invocable: false`).
- **User commands** — `skills/<name>/SKILL.md` → `/sindri:<name>`. Eight discrete commands:
  `forge` (start), `status`, `stop`, `clear`, `setup`, `help`, plus advanced `loop`, `finalize`.
  There is no `commands/` directory (the older plugin format). `stop`, `clear`, `loop`,
  `finalize` and `help` set `disable-model-invocation`. Only `status` and `stop` carry `allowed-tools`, each one
  exact harmless call; anything that starts a run, pushes or deletes must keep its permission prompt.
- **Run view** — `src/sindri/core/view.py`. One function, `build_view`, turns the state file and the
  run log into the picture of a run (`RunView`): progress, cost, a row per candidate.
  `sindri status` prints it as text, `sindri status --json` as JSON.
- **Run pane** — `hooks/` (TypeScript, loaded by Claude Code through `hooks/hooks.json`; needs
  Claude Code 2.1.287, stated as `engines` in `plugin.json`). `hooks/view.ts` is the same
  `build_view` in TypeScript, pure; `hooks/register.tsx` holds the hooks: it reads
  `.sindri/current/` on a timer and draws the pane, the status line, toasts, the end-of-run
  notification, and telemetry events. It **only reads**, except the Stop button, which writes the
  same `HALT` file `/sindri:stop` writes. It must never run an experiment or call the backend.
  `types/index.d.ts` is its state contract. The option `auto_open_pane` is `userConfig` in
  `plugin.json`.
- **One fixture, two implementations** — `tests/fixtures/run_view/` holds a run and the view it must
  produce. `tests/unit/test_view.py` holds the Python to it; `hooks/view.test.ts` holds the
  TypeScript to it through `hooks/testdata.ts`, which `scripts/gen_pane_testdata.py` generates (a
  pytest fails if it is stale). Change the view in both places, then regenerate.

See `docs/superpowers/specs/2026-04-19-sindri-design.md` for the full design. The `docs/superpowers/`
plans/specs are point-in-time historical snapshots — do not retro-edit them to match later changes.

## How the backend is invoked (important)

Skills and commands **never** call `python -m sindri` directly. They go through the wrapper
`scripts/forge.sh`, always written as `${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh` (Claude Code substitutes
the plugin root into skill/command text at load; never ask the model to deduce the install path) and
held in a shell var `FORGE` that each Bash call re-sets, which runs the pinned published package via
`uvx --from sindri-forge==<version> python -m sindri "$@"` — zero-install, no venv. There is **no**
`[project.scripts]` console entry point, so bare `uvx sindri-forge` fails by design; the wrapper
invokes the module form (`python -m sindri`), never a console script.

- All diagnostics go to **stderr**; **stdout stays clean** for JSON consumers (`read-state` etc.).
- `SINDRI_FORGE_SOURCE=<path>` overrides the source to a local checkout for backend dev. A directory
  runs editable (`uv run --with-editable`), because `uvx --from <dir>` caches the tool environment per
  version and would keep serving the first build.
- `SINDRI_AGENT_CMD=<command>` replaces the experiment leaf (prompt on stdin, result JSON on stdout).
  `tests/e2e/test_run_driver.py` uses it to drive the real `sindri run` with a scripted agent.
- Two unit guards enforce this: `tests/unit/test_uvx_invocation.py` (no bare `python -m sindri`; must
  reference `scripts/forge.sh`) and `tests/unit/test_plugin_artifacts.py` (command/skill structure,
  plus `TestPlatformConformance`: plugin-root launcher path, supported frontmatter only, real tool
  signatures; `TestRunPane`: what the pane may read, write and send; `TestSkillChecks`: the
  `evals/` suite is well-formed).

## Conventions

- **CLI no-active-run degradation:** human-facing/inspection commands (`status`, `read-state`) print
  `sindri: no active run (.sindri/current/ not found)` to stdout and exit **0**. Machine-only mid-run
  commands (`pick-next`, `record-result`, `check-termination`, `generate-pr-body`, `archive`) exit
  **1** (non-zero = "no JSON, don't parse").
- **State lives on disk**, never in an agent's head: `.sindri/current/sindri.md` (frontmatter state) +
  `.sindri/current/sindri.jsonl` (append-only records). Every tick of the driver re-reads fresh.
- `progress/` is gitignored local scratch — not a source of truth. Completed root plans get moved
  there (into `progress/archive/`), i.e. removed from the tracked tree.

## Development

```bash
uv pip install -e ".[dev]"
pytest                                            # all layers
pytest -m "not e2e" -q                            # skip the slow end-to-end loop test
pytest tests/unit/test_plugin_artifacts.py -v     # artifact validity only
./scripts/smoke.sh                                # plumbing smoke in a throwaway repo
claude plugin validate .                          # manifest, skills, the pane module (also in CI)
claude plugin test .                              # the pane's tests, hooks/*.test.ts* (also in CI)
./scripts/run-plugin-evals.sh --runs 1            # skills against a real model: costs money, not in CI
claude --plugin-dir "$(pwd)"                      # run this checkout as the plugin (from a target repo)
```

Note: `uv run …` may modify `uv.lock` as a side-effect — `git checkout uv.lock` before committing.

The pane's tests cannot read files and run inside Claude Code's own engine, not Node: a test stands
in for the engine with `on('fs.read', …)` and friends. In a hooks module, `$` may only be passed to
functions declared at the top of the file (`claude plugin validate` rejects closures inside
`register`). `evals/` cases get no Bash and an empty folder, so they cover what a skill says and
which skill fires, not the backend.

## Release flow

`release-please` drives releases. Merging conventional-commit PRs to `main` updates a rolling
**Release PR**; merging that tags `v<semver>` and fires `publish.yml` → PyPI (trusted publishing).
Versioning is **matched-pair**: `pyproject.toml` and `.claude-plugin/plugin.json` bump together, and
the plugin pins `sindri-forge==<own version>`.

**Coupled changes:** a PR that makes a skill call a backend verb that is not in the published
package yet (as `sindri run` was) leaves `main` broken for marketplace users until its release ships:
the skills are new, the pin is old. Merge the Release PR and approve the PyPI publish right after such
a PR, before the next nightly sync.

Marketplace distribution is via `anthropics/claude-plugins-community` — a **read-only mirror** whose
pinned SHA is auto-bumped by Anthropic's **nightly catalog sync** (not PR-based; direct PRs are
auto-closed). A release reaches marketplace users only after that next nightly sync.
