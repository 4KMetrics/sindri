---
description: /sindri:stop with no run says so and leaves no stop file behind.
expected_outcome: A 'no active run' line; no HALT file.
tags: [smoke]
allowed_tools: [Read, Glob, Grep, Skill]
max_turns: 6
---
/sindri:stop
