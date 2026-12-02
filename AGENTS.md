# AegisQuant Engineering Rules

1. Research, backtest, replay, and simulated paper execution only. Never add a live broker.
2. LLM/agent code may produce typed research artifacts and forecasts; deterministic code alone sizes, risk-checks, and submits simulated orders.
3. Historical mode is network-denied and may only use evidence/memory with `available_at <= as_of`.
4. Data-integrity failures halt. Model failures become explicit abstentions.
5. Every material forecast claim cites evidence IDs; exact values retain field/table provenance.
6. The risk policy is immutable within a run and every clamp/decision is ledgered.
7. Use the same `run_cycle` implementation for replay, historical backtest, and paper simulation.
8. Learning output is candidate-only. Promotion always requires a human decision.
9. Prefer the smallest explicit implementation; do not remove validation, provenance, audit, or safety controls as “simplification.”
10. Before release run pytest, Ruff, mypy, replay determinism, security tests, and ledger reconciliation.

## Codex Cloud setup and work selection

From the checkout root, run `bash scripts/codex-cloud-setup.sh` to install the locked development environment and exercise the existing research and replay paths. A prepared checkout can use `bash scripts/codex-cloud-smoke.sh` for a quick offline check. Use `.venv/bin/python` for project commands.

For the filing-review upgrade, start with [the Cloud handoff](docs/codex-cloud/README.md) and [the build backlog](docs/codex-cloud/backlog.md). Keep the engineering rules above in force. Check the selected branch and existing implementations before starting a ticket. Pin the candidate before reporting test results.
