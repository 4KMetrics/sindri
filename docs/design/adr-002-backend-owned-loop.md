# ADR-002 — The backend owns the experiment loop

- **Status:** Accepted — Nimesh, 2026-12-11
- **Builds on:** [ADR-001](adr-001-architecture-cluster.md). Supersedes its D3 "Option B rejected"
  finding and completes the counter-derivation follow-up it deferred.

## Context

ADR-001 moved every *mutation* (commit, reset, push, terminate record) out of LLM-authored Bash and
into tested backend subcommands. The *sequencing* of those subcommands stayed in
`skills/sindri-loop/SKILL.md`: 316 lines of prose that Claude re-read and re-executed on every
wakeup, rescheduling itself with `ScheduleWakeup`.

Measured on Claude Code 2.1.346 with a one-file candidate: one tick took 15 turns and $1.56, and 12
of the 15 orchestrator tool calls were deterministic backend sequencing. The loop also had a 60 s
floor between experiments (the tool's minimum delay), grew the main session's context every tick, and
stranded the run if the session closed.

## Decision

`sindri run` — a backend subcommand — drives the whole loop. Claude runs only the experiment itself,
as a headless leaf session (`claude -p`) started by the driver.

| Concern | Owner |
|---|---|
| Goal parsing, benchmark scaffolding, candidate pool, approval | Claude, interactively (`sindri-start`) |
| Tick sequencing, counters, termination, lock, integrity checks | `sindri run` (Python, tested) |
| Applying one candidate and measuring it | Claude, headless leaf, one fresh session per experiment |
| Keep or revert, the committed number | `commit-kept` / `reset-tree` (unchanged) |
| Push and PR | `sindri-finalize` skill (unchanged) |

## Rules and consequences

**The driver composes the existing seam; it does not reimplement it.** Reads use the core functions
in-process. Every mutation goes through the same subcommand the skill called (`log-event`,
`verify-candidate`, `commit-kept`, `reset-tree`, `record-terminated`), as a subprocess, so the
exit-code contracts and crash-safety ordering ADR-001 established have exactly one implementation.
The cost is a few process starts per tick, which is noise next to an experiment.

**What the leaf may do is now explicit.** Before, the experiment subagent inherited whatever the
interactive session allowed, and its git boundaries were prompt-only. The leaf is started with:

- `--permission-mode acceptEdits`, and `Bash`, `Read`, `Edit`, `Write`, `Glob`, `Grep` allowed. Open
  Bash is required: benchmarks and package managers are arbitrary commands.
- Denied: `Agent`, `Task`, `ScheduleWakeup`, `CronCreate`, and the git verbs that move history or
  branches (`commit`, `push`, `checkout`, `switch`, `reset`, `rebase`, `merge`, `branch`, `stash`,
  `worktree`, `tag`).
- Anything else that would prompt (web access, MCP tools) is refused, because nobody is there to
  answer. A user who wants the leaf to have such a tool allows it in their own Claude Code settings,
  which the leaf loads.

**This is prevention where ADR-001 D3 had only detection.** D3 rejected a Bash allowlist as
unenforceable because no mechanism existed. Deny rules now exist and were verified to block
`git commit` in a headless session. They are still not a sandbox — a denied verb is reachable through
a script the leaf writes — so the post-experiment checks stay and remain the authority: branch and
`HEAD` unchanged, `.sindri/` digest unchanged, or the run aborts without committing or resetting.

**Leaf failure is split in two.** A leaf that ran and failed its experiment is recorded (`errored`,
`timeout`) and counts toward `max_reverts_in_a_row`, as before. A leaf that could not run at all (no
`claude` on PATH, not logged in, API failure) aborts the run and leaves the candidate pending, so an
expired login cannot burn the pool.

**A first experiment blocked by permissions stops the run.** If the first experiment of an invocation
comes back `errored` with permission denials and no files changed, the cause is the environment, not
the candidate, and every other candidate would fail the same way. The driver aborts, names the denied
actions, and leaves the candidate pending. The first real run showed why: the target repo sat under
`~/.claude`, Claude Code treats that tree as sensitive, and all three candidates were spent as
`errored` at about $0.60 each. A blocked experiment later in a run is recorded normally — it is that
candidate wanting something the others did not.

**The run lives as long as its driver process.** `sindri-start` launches it as a background task of
the session: visible in the task list, killed with the session, and the session is re-invoked when it
exits (which is when finalize runs). There is deliberately no hidden daemon. A run that outlived its
driver is resumed with `/sindri:forge`; a session-independent run is `sindri run` in any terminal.

**The experiment prompt ships inside the Python package** (`src/sindri/prompts/experiment.md`),
because the backend now renders it. The result contract is enforced with `--json-schema` generated
from `SubagentResult`, not parsed out of prose.

**Every experiment's session id, cost, and turn count go into the run log** (`candidate_returned`
event), so an overnight run can be costed and any experiment's transcript reopened.

**Test seam:** `SINDRI_AGENT_CMD` replaces the leaf command (prompt on stdin, result JSON on stdout).
The end-to-end suite uses it to drive the real driver; it also means the leaf is not hard-wired to one
harness.

## Not changed, stated so nobody assumes otherwise

- The lock is still taken per tick with age-based liveness (ADR-001 D2). Two drivers on one run
  alternate ticks; they never overlap.
- `/sindri:stop` during an experiment still trips the `.sindri/` digest check (the sentinel is inside
  the protected directory by design). The run aborts and the stop is honored at the next start.
- A transient API failure at 1 a.m. stops the run. It does not retry; resume with `/sindri:forge`.
- Finalize still needs a Claude Code session. A terminal-only run ends at the terminated record.
