---
name: status
description: Print the status of the current sindri run (or report that there is no active run).
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh" status)
---

# /sindri:status — run status

Run this one Bash command and print its output verbatim, in a code block. No other tool calls.

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh" status
```

Claude Code fills in the plugin root when it loads this file. If the path was not filled in (it still begins with `${`), this Claude Code is too old to substitute it: the plugin root is then two directories above this file.

This is a fast read — the first-ever call does a one-time backend fetch; subsequent calls are cached. In Claude Code the same run is also shown live in the Sindri pane, which this command opens.
