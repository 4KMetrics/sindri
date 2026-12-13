---
description: Signal the current sindri run to halt before its next experiment.
---

# /sindri:stop — halt the run

`touch .sindri/current/HALT` — a sentinel file. The loop driver checks for it before every experiment and treats it as a `halted_by_user` termination. Then print verbatim:

`sindri: halt signal sent. The run stops before its next experiment; one already in flight is discarded. If no driver is running, /sindri:forge consumes the signal.`

No backend call, no skill invocation.
