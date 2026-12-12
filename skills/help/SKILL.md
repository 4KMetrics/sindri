---
name: help
description: Show the sindri command list and a one-line overview of each.
disable-model-invocation: true
---

# /sindri:help — command overview

Print this table verbatim. No backend call, no skill invocation.

| Command | What it does |
|---|---|
| `/sindri:forge <goal>` | Start a new optimization run (e.g. `reduce bundle_bytes by 15%`), or resume the active one. |
| `/sindri:status` | Print the current run's status and open the live run pane. |
| `/sindri:stop` | Signal the run to halt before its next experiment. |
| `/sindri:clear` | Abandon the run (destructive — deletes state + branch). |
| `/sindri:setup` | Scaffold or repair the benchmark script. |
| `/sindri:help` | This overview. |
| `/sindri:loop` | ADVANCED/DEBUG — run one experiment by hand. |
| `/sindri:finalize` | ADVANCED/DEBUG — force a push + PR from kept commits. |
