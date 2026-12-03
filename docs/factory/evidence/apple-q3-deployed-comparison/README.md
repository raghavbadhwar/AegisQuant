# Deployed prompts on the Apple development cases

The exact application at `8517bfffc071c8ce973617f73413597ddafd0257` ran its
default full-quote route and opt-in `selection-v1` route on four previously seen
Apple questions. A packet-only TradingAgents v1.0.1 adapter ran the same frozen
questions and evidence. Both application roles and the comparator used the
same local Qwen3-4B-Instruct-2507 Q4_K_M model. [Model and runtime digests](../../QUALIFICATION_EVIDENCE.md#genuine-local-inference)

| Route | Correct on the four references | Operational failures | Unsupported assertions |
|---|---:|---:|---:|
| Deterministic literal extraction | 2 | 0 | 0 |
| AegisQuant full quote | 1 | 3 | 0 |
| AegisQuant `selection-v1` | 3 | 0 | 1 |
| TradingAgents, packet-only native engine | Unscored | 4 | Unscored |

The compact route answered inventory and gross margin with the expected
sources, and it correctly abstained before the filing cutoff. Both application
routes correctly abstained at the cutoff. The compact reviewer accepted two
exact Apple net receivables excerpts even though the question required net
**trade** receivables. The excerpts did not establish that scope. The earlier
short-prompt prototype withheld this case. The supported scope remains a
model-quality gap in the deployed prompt.

The compact route reported 2,553 input and 43 output tokens across seven
attempts. The full-quote route reported 452 input and 93 output tokens on
the one completed attempt. The three other full-quote attempts timed out.
TradingAgents timed out in its first streaming model request on each case,
before a committed filing tool call or a terminal answer. No final native
usage event was returned. The initialized zero counters in these raw traces
represent unavailable usage.

## Run boundaries and replay

The local llama.cpp b12774 server used four CPU threads and a 4,096-token
context. The application and TradingAgents had 15 seconds per model request.
The application modes used their shipped role bounds (full quote 700 analyst
and 256 reviewer output tokens, compact 64 and 32). The packet-only native
engine allowed up to six question steps, 384 tokens per step and final answer,
and 60 seconds per turn. Its tool-based path uses a different prompt and
workflow. One warm server handled calls serially. Full quote ran first for
inventory and cutoff. Compact ran first for margin and receivables. The native
engine ran after the two application modes per case. Latencies reflect this
execution order, the shared host and default prompt caching. These are
descriptive results from one issuer and two mirror-derived filings.
[Native adapter and exact revision](../tradingagents-comparator/README.md)

From the repository root, verify receipt integrity, exact packet and evidence
bindings, and the paired scores without contacting any model.

```bash
study=docs/factory/evidence/apple-q3-deployed-comparison
PYTHONPATH=. .venv/bin/python "$study/score.py" | cmp - "$study/results.json"
```

The scorer reuses the frozen exploratory references. It verifies native case
identities, model pins, packet digests and cutoff-specific source sets and
reports native operational status separately from the typed AegisQuant scores.
It supplies no holdout, latency promise, promotion decision or general ranking.
