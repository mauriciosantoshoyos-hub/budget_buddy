#!/usr/bin/env bash
# Launch BudgetBuddy with python + python:tk from manifest.scm.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
exec guix shell -m manifest.scm -- python3 -m budgetbuddy "$@"
