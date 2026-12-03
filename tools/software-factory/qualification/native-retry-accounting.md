# C40 TradingAgents wire retry accounting

Base: 7f081485cb62c9948765ba6e3414a55c7d14d020.

The archived free synthetic corroboration run has four request/response
observations. The relay rejected two responses with finish reason length.
TradingAgents only counted the other two in its native terminal token totals.
The comparison must retain all four billed/served wire observations. This
ticket uses approved archived data without making network calls.

- Extend the existing native completion call projection with an optional
  `finish_reason` whose supported values are `stop`, `tool_calls`, and
  `length`. Missing or null finish reasons retain the previous accounting,
  as do stop and tool_calls. A length response is independently attested
  to have been received by the relay and withheld from Python's native
  comparison transport by the adapter. Use the same `request_sha256`,
  requested and served model, strict token counters and latency structure.
  All four attempts must retain model identity, token counts and time.
  A trace must contain at least one response counted by the engine.
- Reconcile the outcome and its terminal event against exactly the sum of
  native-accepted calls. Return usage and latency from all wire calls.
  Count retries even when their request digest repeats. Require one run
  object per trace, and fail with input validation for empty/multiple runs.
- Keep the capture approval and same-input qualification contracts strict.
  Missing or malformed accounting, wrong model, contradictory exact
  accepted totals and nonfinite latency remain invalid. A valid native
  answer uses the same scoring, a malformed native answer remains an
  operating failure with telemetry. Keep C38 and C39 archived reports
  byte identical, with no report shape change. Do not rewrite recorded
  answers or invent telemetry. Do not award qualification points.

Acceptance can exercise the public CLI with the retained structure or
a separate fixture. Evidence operators may bind approved enriched traces
to the retained provider-call metadata by exact request hash and order.
