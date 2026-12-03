# C26 — Restore recoverable terminal filing reviews

Add an opt-in `resumable: true` to `POST /v1/filings/desk` with an explicit
`operation_id`. Reuse the C24 journal, existing quote verification and terminal
receipt. Preserve old requests, old pending operations and old workspace bundles.

- Reserve one local operation before model access. Freeze its verified evidence
  packet and a stable journal path in protected workspace state. Bind the journal
  and packet to the operation ID and the normalized command. An already reserved
  journal that disappears must fail closed. Concurrent requests cannot rerun the
  same model stage. A changed research command with the same ID stays a conflict.
- On retry, resume an existing completed role from its durable outcome and make
  only the eligible next call. A stage whose outcome is uncertain cannot be
  reissued. Return the original verified receipt on completed retries, including
  recovery after a response or receipt-publication failure. Keep failed provider
  outcomes explicit. Preserve the old request shape and final receipt lookup.
- Quiesced backup, offline verification and restore preserve each recoverable
  operation's bound packet and its journal, including an incomplete or uncertain
  journal. Check regular files, bounds, hash linkage, association with the indexed
  operation and any finalized receipt. Exclude unrelated files and preserve the
  ability to read pre-C26 bundles. A missing or invalid required journal blocks
  recovery. Archived data and credentials remain separate concerns.
- Independently exercise a restart after the analyst commits, backup and restore
  before review, concurrent retry, uncertainty, command conflict, corrupt or
  missing journals, lost final publication, and legacy compatibility. Keep this
  ticket inside the local terminal, using injected model replies for the sealed
  tests. The CLI journal and paper execution retain their current semantics.
