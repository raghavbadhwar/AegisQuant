# C22 — Replay archived policy promotion evidence

Archived desk policy promotion currently verifies a report's content hash and
declared trial outcomes. Require the original observations and a deterministic
replay that reproduces the report before the operator can promote an archived
policy. Verify the replay again when that release is selected for use.

- Extend `apps.model_desk approve` with `--discovery` and `--holdout` observation
  paths and an optional `--parent` release path. Archived approval requires
  both splits. Recompute the report using the existing learner and require exact
  equality, including trial outcomes, reviewers, discovery selection and
  parent identity. Retain the named independent operator approval.
- Publish one versioned, bounded, hash-bound archived release artifact holding
  the observations and its approved lineage. Each generation must replay from
  its verified immediate predecessor, and any changed, missing or reordered
  generation fails validation. Retain source disjointness and no-regression
  checks. Activation and archived `evolve --parent` accept verified replayable
  archived releases. A report-only legacy archived file cannot activate or
  seed learning. Its original observations can be used to approve a replayable
  release. Never consult a provider during approval or proof verification.
- Keep existing synthetic demonstrations, explicit rollbacks, receipt schemas
  and receipt verification compatible. Preserve the existing CLI invocations
  for synthetic approval. The configured archived route binds the verified
  release hash in its policy receipt. A failure returns the existing policy
  configuration outcome before provider calls. Keep paper execution isolated.
- Document bounded proof size, recovery from older archived release files and
  operator steps. Local hashes and declared reviewer IDs protect the record and
  do not authenticate an operator or certify a filing's origin.

Independently check valid archived approval, use and two-generation rollback,
unreproducible trial claims under a fresh canonical hash, wrong or missing
parent, disjointness checks, legacy archived refusal before provider calls and
synthetic behavior. Tests use scripted inference to validate the mechanism.
