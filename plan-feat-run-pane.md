# Plan: live run pane and the current plugin platform

Branch `feat/run-pane`, stacked on `feat/backend-owned-loop` (PR #80), which stacks on PR #79.
Design: `docs/design/2026-12-11-run-pane-design.md`. Direction from Nimesh, 2026-12-11: adopt every
part of the current Claude Code plugin platform that fits Sindri.

`plan-feat-backend-owned-loop.md` belongs to PR #80 and moves to `progress/archive/` when #80 merges.

## Done

- [x] One view of a run in Python (`core/view.py`); `sindri status` lists every candidate and has
      `--json`.
- [x] The same view in TypeScript (`hooks/view.ts`), held to one fixture with the Python.
- [x] Hooks module (`hooks/register.tsx`): pane with Stop and Close, status line, toast per
      experiment, end-of-run notification, telemetry events, timer only while a run exists.
- [x] Manifest: `engines`, `types`, `userConfig.auto_open_pane`.
- [x] The eight commands are skills; `commands/` is gone. `status` and `stop` skip the permission
      prompt; `stop`, `clear`, `loop`, `finalize`, `help` are person-only.
- [x] `claude plugin test .` in CI (35 tests).
- [x] `evals/` suite (4 cases) and `scripts/run-plugin-evals.sh`.
- [x] README, AGENTS.md, DOGFOOD.md, design doc.

## Verified

- `pytest`, `claude plugin validate .`, `claude plugin test .`, type-check with `tsc`.
- A real headless session loaded the module, set the status line, and ran `/sindri:status` and
  `/sindri:stop` in the strict permission mode with no prompt; with the allow rule removed the same
  call was refused.
- The four eval cases pass on the small model, one run each.

## Needs Nimesh

- [ ] Look at the real pane once: `claude --plugin-dir <this checkout>` in a repo with a run.
- [x] Plugin icon: `.claude-plugin/icon.png`, from the logo Nimesh supplied on 2026-12-12 (centred, resized, background made transparent).
- [ ] Pre-approve the calls that start a run and push a branch, or keep the prompts.
- [ ] Evals in CI (needs a model credential in repository secrets).
- [ ] Let a stop finish the running experiment (changes ADR-001).

## Release

The published backend (0.7.0) has neither `sindri run` nor the new status text. Merge order:
#79, #80, this. Then merge the Release PR and approve the PyPI publish before the next nightly sync.
