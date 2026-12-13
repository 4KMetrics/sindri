---
name: stop
description: Signal the current sindri run to halt before its next experiment.
disable-model-invocation: true
allowed-tools: Bash(touch .sindri/current/HALT)
---

# /sindri:stop — halt the run

Check with the Glob or Read tool (not Bash) whether `.sindri/current/sindri.md` exists. If it does not, print `sindri: no active run (.sindri/current/ not found)` and stop: there is nothing to halt.

Otherwise `touch .sindri/current/HALT` — a sentinel file. The loop driver checks for it before every experiment and treats it as a `halted_by_user` termination. Then print verbatim:

`sindri: halt signal sent. The run stops before its next experiment; one already in flight is discarded. If no driver is running, /sindri:forge consumes the signal.`

No backend call, no skill invocation. The Stop button in the Sindri pane writes the same file.
