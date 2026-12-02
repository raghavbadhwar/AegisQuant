#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo_root"
if [[ ! -x .venv/bin/python ]]; then
    echo "Run bash scripts/codex-cloud-setup.sh to prepare this checkout." >&2
    exit 1
fi
export PATH="$repo_root/.venv/bin:$PATH"

# Both cases use checked-in fixtures and pytest's temporary output directory.
.venv/bin/python -m pytest -q \
    tests/fundamentals/test_fundamental_graph_cli.py::test_company_research_cli_is_fund_independent_and_replay_safe \
    tests/integration/test_replay_cycle.py::test_replay_cycle_is_byte_identical_and_reconciled
