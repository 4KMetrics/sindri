# Design: a live run pane inside Claude Code

- **Status:** Proposed, waiting for Nimesh's approval. Nothing is built.
- **Date:** 2026-12-11
- **Stacks on:** PR #80 (the cost and turn numbers come from what it logs).

## Intent

Nimesh's words: "a visual flow for the tests that are running which show the stats", "a prettier
status in TUI or something", and "I want the newest features".

Today `/sindri:status` prints six lines when asked. Since #80 the loop runs as a background task, so
while a run is going the chat shows nothing at all.

## What you would see

A pane beside the chat. It opens when a run starts and redraws as experiments finish:

```
Sindri run
reduce lines by 40%
50 → 40  ██████████░░░░░░░░░░  −20% of −40%
0:24 · 1 kept · 1 reverted · $0.84

✗ 1 Add a docstring to src/a.py
    50 → 51 · reverted · $0.41
✔ 2 Delete src/e.py
    50 → 40 · kept · $0.43
▶ 3 Delete src/d.py
    running 0:12
· 4 Inline the helper
```

One line under the prompt, always there during a run: `sindri ▶ 3/4 · −20% of −40% · $0.84`.

## Goals

- See, without asking, which experiment is running, what each finished one did to the number, and
  what the run has cost.
- Use Claude Code's plugin UI ("mods": pane, status line) rather than a separate terminal program.

## Non-goals (this slice)

- A separate full-screen terminal program (`status --watch`).
- Buttons that act on the run (stop, skip). The pane only shows.
- Charts or history across past runs.

## Anti-goals

- The pane must never write inside `.sindri/`. The driver treats any change there during an
  experiment as tampering and aborts the run.
- The code must do nothing in a project that has no Sindri run. It ships to every user of the plugin
  and loads in every session.
- A broken pane must not break a run. Skills and commands keep working if the pane fails to load.

## Approaches considered

1. **Prettier `/sindri:status` snapshot.** Cheapest, works everywhere, never updates by itself.
2. **Snapshot plus `sindri status --watch`** in a second terminal pane. Live, works without Claude
   Code, but it is a second window and a command to type. This was the agent's recommendation.
3. **A pane inside Claude Code.** No second window. Only works inside Claude Code.

**Picked: 3**, by Nimesh, after asking for it to be checked: "I want the newest features".

## What the check found (2026-12-11)

- Documented and on by default since Claude Code 2.1.287. The stable channel is 2.1.332, the latest
  2.1.346, so current users have it.
- A plugin may carry skills, commands and this code together. A throwaway copy of Sindri with a
  40-line pane passed `claude plugin validate` on 2.1.346.
- A test fed that pane the log from the real run in #80 and it drew `1 kept · 1 reverted · $0.84`
  and the right rows (`claude plugin test`, pass).
- A pane that opens by itself docks beside the chat only at 144 columns or wider. Narrower, Claude
  Code puts it above the prompt instead. Draws in the terminal, the desktop app and VS Code; not on
  mobile.

## Risks not yet closed

- **Marketplace review.** The validator says the plugin directory "has rules of its own" for plugins
  that ship code, and does not apply them locally. Whether the nightly community sync accepts Sindri
  with this code in it is unknown until a release tries.
- **Very old Claude Code** (before 2.1.287): what it does with the new file is not documented.
- **Nobody has seen the real pane yet.** The check drew it in a test harness. The first interactive
  run needs Nimesh's eyes.

## Decisions (the agent's calls, open to correction)

- The pane opens by itself when a run starts or resumes, and a command reopens it after it is closed.
- The Python backend stays the one place that computes the numbers: a new read-only
  `sindri status --json` gives one view of the run, and the pane only draws it.
- The pane wakes when Sindri's own commands run in the session, not on a timer in every project.
- TypeScript, loaded by Claude Code directly, no build step. Tests run with `claude plugin test` in
  the existing CI job.

## Left to the builder

- Exact polling: watch the log's size cheaply, fetch the view only when it grows.
- Whether calling the backend from the pane asks the user for permission. If it does, parse the log
  in the pane instead and keep the Python view for `status`.
- Command name, colours, how many rows show when the pool is long.
- Whether to declare a minimum Claude Code version in the manifest.
