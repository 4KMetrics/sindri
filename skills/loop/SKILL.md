---
name: loop
description: ADVANCED/DEBUG. Run exactly one experiment of the active run, then stop. The loop is normally automatic.
disable-model-invocation: true
---

# /sindri:loop — one experiment by hand (advanced)

**Normally automatic.** `/sindri:forge` starts a driver that runs every experiment. Use this to step a stopped run forward by one experiment while debugging.

## Guard

If `.sindri/current/` does not exist, print `sindri: no active run. Start one with /sindri:forge <goal>.` and stop.

## Run exactly one experiment

Invoke skill `sindri-loop` in its single-experiment form (`run --max-ticks 1`). If a driver is already running this run, the manual one backs off and says so — two drivers never work the same run at once.
