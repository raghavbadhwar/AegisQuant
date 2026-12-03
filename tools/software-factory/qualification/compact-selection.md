# C19 — Exact evidence selection under an explicit model budget

The current analyst generates full evidence quotes and opaque source IDs. The local
four-case Apple development run completed one case at both 15 and 30 seconds per
call. Build a compact research mode that lets the model select from a deterministic
catalog of exact eligible excerpts, then expands the selected aliases locally to
the original packet source IDs and verbatim quotes. It uses the same provider, clock,
budgets, receipt and separate reviewer authority. Keep this mode an explicit
challenger until independent real-data evaluation and human promotion.

- Use an opt-in `AEGIS_DESK_RESPONSE_MODE=selection-v1` in the configured CLI and API
  and a typed optional mode on `run_desk`. Preserve the default full-quote route.
  Invalid explicit configuration fails before model requests.
- Build the short-ID catalog once per run from sources with
  `available_at <= packet.as_of`. Preserve sentence text as an exact substring.
  Preserve dates and units in the visible evidence where the meaning depends on
  them. Bind each choice to all eligible matching source IDs under the existing
  per-finding and request caps. Never pass future rows to either model role.
- Require small strict JSON for both model roles. The analyst selects at most six
  unique IDs or abstains. Reject invalid IDs, unknown fields and conflicting output
  shapes. The reviewer separately accepts or withholds the proposed selections
  against all eligible excerpts and the question. No tool calls or automatic retries.
- Expand a valid choice into a typed DeskAnswer, verify exact citations, apply any
  approved output policy through the existing boundary and save the original
  source IDs and quotes. Keep raw response hashes, budget and model usage fields.
  Distinguish the protocol in receipts and retain verification of legacy hashes.
  An operational failure or rejection yields an explicit outcome.

Provide independent success and adversarial tests including a long source ID, multiple
exact matches, a future-only source, a malformed selector, and separate reviewer
rejection. Verify existing full-quote receipt behavior. Produce frozen, paired baseline
and challenger results. Measurements on known development inputs guide engineering and
remain separate from promotion evidence.
