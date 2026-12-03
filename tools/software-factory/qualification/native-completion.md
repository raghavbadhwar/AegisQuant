# C39 offline scoring of TradingAgents completions

Base: bb3d62a5b166b219b0b6ad47288d4c957e95fc1f.

Add a separate input contract for externally captured TradingAgents v1.0.1
completions. Preserve C38's allowlisted failures, existing AegisQuant receipts,
and their report bytes. This ticket does not generate or certify a provider
capture, deploy a model, or add qualification points.

- Add `native-completions --approval FILE --trace FILE [--trace FILE ...]`.
  Approval JSON is an operator-supplied independent capture record with
  `route_id`, `reviewer_id`, `revision`, `adapter_sha256`, `expected_model`,
  and `trace_sha256` (array). Require v1.0.1 commit
  `121265d18d467ac717f7af99cb0d669c15d2e73c`, valid hashes, nonblank IDs,
  exactly one approved exact byte digest per single-run file; no unapproved,
  missing, or duplicate traces. Approval is an external trust input and carries
  no self-asserted third-party guarantee. Keep it and exact raw trace bytes
  in the hashed manifest. Support independently pinned manifest file digest at
  scoring with `--left-sha256` / `--right-sha256`; require the corresponding
  option for the new native completion schema only. Base routes remain compatible.
- Use the existing native trace structure at its root (`route` equals
  `tradingagents-native-v1.0.1`, pinned `revision`, one `runs` object).
  That run supplies `case_id`, `packet_sha256`, `model`, `mode` (literal
  `loopback`), `fixed_clock`, `eligible` ordered array of source ID/hash pairs,
  `withheld_source_ids`, `calls`, and `outcome` with `status`, `answer`
  (JSON string), `usage` (native `inputTokens`/`outputTokens` totals).
  Also require root `adapter_sha256` equal to the independent approval. Each
  call supplies the existing `request_sha256`, `model`, `stream` and
  new wire `served_model`, `prompt_tokens`, `completion_tokens`, `latency_ms`.
  Require exact expected model across requested and served per call, finite
  nonnegative per-call latency, nonnegative strict integers for usage, and
  native totals that reconcile. Bound trace bytes and ensure nonempty calls.
  No fallback to configured identity or wall clock.
- Score a single full coverage manifest against the frozen suite. Verify
  exact packet hash, cutoff string, ordered eligible source IDs and hashes,
  and order of withheld IDs before grading. Only a completed native outcome
  with a valid DeskAnswer and exact eligible citations may count. Invalid
  answer JSON or shape is an operating failure with preserved telemetry.
  Citation or packet integrity violations fail loudly. Unknown native or
  scripted modes and incomplete native outcomes may never earn completion credit.
  Use the same paired case logic and charge native usage accurately.
- Exercise CLI and library entry points. Rehashed invalid data must still fail
  applicable semantic checks; original digests are the independent trust anchor.
  No fixture may be described as a provider run. The historical failure adapter
  and sealed report formats retain behavior.
