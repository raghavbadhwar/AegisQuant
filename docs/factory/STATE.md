# AegisQuant build state

The integration branch `codex/institutional-platform` starts at Cloud handoff commit
`d005e921504e385d3cc65469cdbdea5f027eda57`. The [reconciled backlog](../codex-cloud/backlog.md)
tracks delivery and the [component decisions](../codex-cloud/components.md) track architecture.
The verified application checkpoint is `4378c9f9cc63304831e8e44556e837d894844c8b`.
See [verification](VERIFICATION.md) for commands and [blocking dependencies](BLOCKERS.md) for scope.

## Integrated product workflows

- **Company research.** The existing verified fundamental graph produces the recorded operating model,
  DCF, reverse DCF, comparables, thesis, report and specialist artifacts. A two-vintage CMPD example
  exercises analyst approval on explicit synthetic data. Approved revisions retain the original
  forecast, filing cutoff, reviewer and stable operation ID.
- **Filing intelligence.** SEC ingestion retains immutable bytes and rejects a changed document
  under an existing accession. The offline review compares consolidated quarter metrics where
  exact source cells support the calculation. The desk exports the same comparison and source
  links. Unsupported data produces an explicit abstention.
- **Quant lab.** Existing point-in-time universe, factor, regime and event modules are available in
  the terminal. An offline receipt compares ridge against simple return baselines and EWMA against
  rolling volatility on purged date folds. The labeled demo measures reproducibility on illustrative
  data.
- **Paper and research governance.** Historical fixture decisions use eligible subsequent opens.
  Orders are independently risk-checked against opening prices and buying power. Accounting
  includes opening costs and executed turnover. Baselines and scenario results remain research
  artifacts subject to separate promotion review.
- **Research terminal.** The loopback React and FastAPI desk provides company selection, watchlist,
  statement lineage, valuation sensitivities, filing comparisons, approvals, report export,
  backtests, and experiment receipts. The existing CLI and read-only dashboard remain available.
  The [research workspace](../../apps/terminal/README.md#research-workspace) incorporates
  Vibe-Trading's prompt-to-run interaction using AegisQuant's local engine and saved receipts.
  Editable setup, searchable run history, and equity and drawdown inspection are available
  in the same workbench.

## Responsibilities and checkpoints

Native Codex workers handled thesis approval and backup, filing capture and comparison, paper
execution, forecast evaluation, cited research and retrieval, and independent browser QA. The
coordinator reviewed their interfaces, connected the terminal, applied dependency updates,
and ran integrated checks. The Chief Architect, data, investment research, quant, model, risk,
security, optimization and release responsibilities were assigned to these scoped workstreams.

The economic-correctness branch has a separate root and package architecture. Its compatible
timing and accounting requirements were implemented within the shared AegisQuant cycle.
The existing Cloud setup PR is the starting review base.

## Resume

Review the integrated PR and CI, then capture a legally accessible real SEC filing pair and verify
the archive-to-source-cell comparison on an allowed host. Supply independent point-in-time
research inputs before approving a forecast from a real filing. Review the backlog against
observed pilot use, data rights and published validation gates.

## Model-assisted research

The [filing desk](MODEL_DESK.md) can run an explicitly configured model on captured filing
evidence, record a separate review decision, and persist either an answer, an abstention,
or a failure. The [upstream comparison](HARNESS_GAPS.md) records the pre-integration
baseline and distinguishes implemented controls from gaps in stage recovery and evaluation.

The [filing desk learning loop](DESK_LEARNING.md) turns reviewed outcomes into candidate
policies. It records rejected edits, selects on discovery runs and checks the selection
against independent holdout evidence. Approved releases can seed later cycles.
