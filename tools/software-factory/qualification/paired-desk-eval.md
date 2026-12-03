# C16 — Paired filing research evaluation

Build an offline evaluator for frozen filing research cases with exact, independently
authored references, and two candidate routes evaluated on the same packets. Use the current
desk contracts so exact quote verification and point-in-time eligibility apply to references
and outputs. Support the deterministic extraction baseline and a model route with verified
desk receipts. A second receipt route can stand for an independently captured competitor.
Keep model calls outside the score step. Give runtime runners packets without labels and
allow controlled operator inspection of the frozen labels and receipt artifacts.

Use types `QualificationCase(case_id, packet, reference, reviewer_id)` and
`QualificationSuite(suite_id, dataset_kind, cases)` as hash-bound contracts. Reject empty or
overlapping cases, inconsistent dataset classifications, unknown, duplicated or missing
outcomes, altered receipts, mismatched packet hashes and ineligible required citations.
Retain case IDs and source IDs as authored. Bind the paired score report to the exact suite,
route identities and receipt hashes. Model failures have their own category and cannot
score as correct abstentions. Score whether all reference findings and required source IDs
are present, unsupported assertions, unnecessary abstention, valid abstention, operating
failure, and reported token and latency coverage. Distinguish clean and contradictory
outcomes and report per-case changes and aggregate counts. Score from the existing model
receipt's applied answer. Preserve the current synthetic benchmark.

Expose an operator command under `python -m aegis.harness.desk_qualification` that reads
a frozen suite and two receipt manifests, or selects the deterministic route explicitly.
The offline command must reproduce the same score receipt byte for byte for the same
inputs, with no model calls. A synthetic report cannot count toward real-filing quality.
Keep exact dataset claims and too-small sample sizes visible. The evaluator reports
measurements and does not promote a model, policy or simulated strategy.

Independent acceptance must verify paired scoring and a realistic rejection for missing,
misbound or future-dated material. Use labeled synthetic fixtures for automated checks.
