# C24 — Recover interrupted filing desk stages

Give the local model desk CLI an opt-in `run --journal PATH` for a single bounded
filing review. Reuse the existing role execution, packet checks, attempt contracts,
and final receipt. This ticket covers the local CLI. The terminal API and paper
execution keep their existing authority and behavior.

- Bind a new journal to the exact packet digest, response protocol and prompt
  identities, non-secret provider endpoint and analyst/reviewer model pins, and
  verified policy release. A resume with a different binding fails before model
  access. Credentials and duplicated raw filing packets stay out of journal state.
- Persist a role's claim with its invocation digest before the provider call.
  Durably record the outcome and canonical integrity digest before invoking any
  subsequent role. Retain the original attempt data, including failed outcomes.
  Validate identity, position, integrity and packet eligibility on reuse. Limit
  bytes and record count. A started call without a committed outcome is uncertain
  and must remain blocked on reopen. Concurrent use cannot duplicate a request.
- Once the analyst result is committed, an interruption before the next role
  must allow the same journal to complete with only the unfinished role invoked.
  Save the final verified receipt in the journal before external output publication.
  A repeat can export that exact receipt to a new output path without model calls.
  Existing no-clobber output, exit status and no-journal behavior remain compatible.
- Store records privately in a local durable journal. Reject mismatched and
  corrupted records without exposing stored model output or configuration values.
  Exercise a resumed analyst result, an uncertain call, binding changes, tamper
  detection, final export replay, and the original unjournaled path in isolated QA.
