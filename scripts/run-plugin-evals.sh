#!/usr/bin/env bash
# Skill checks against a real model (the cases under evals/).
#
# Unlike pytest and `claude plugin test`, this spends money: every case is a
# real Claude Code session on your account, run several times. It is not part
# of CI. Extra arguments go to `claude plugin eval`, e.g.
#
#   ./scripts/run-plugin-evals.sh --case 'help-*' --runs 1
#   SINDRI_EVALS_MAX_USD=2 ./scripts/run-plugin-evals.sh --tag smoke
set -euo pipefail

cd "$(dirname "$0")/.."

exec claude plugin eval . \
  --trust-plugin \
  --no-publish \
  --max-cost-usd "${SINDRI_EVALS_MAX_USD:-5}" \
  "$@"
