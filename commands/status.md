---
description: Print the status of the current sindri run (or report that there is no active run).
---

# /sindri:status — run status

Run this one Bash command and print its output verbatim. No skill invocation, no other tool calls.

```bash
FORGE="${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh"; "$FORGE" status
```

Claude Code fills in the plugin root when it loads this file. If the path was not filled in (it still begins with `${`), this Claude Code is too old to substitute it: the plugin root is then the directory above this file's `commands/` folder.

This is a fast read — the first-ever call does a one-time backend fetch; subsequent calls are cached.
