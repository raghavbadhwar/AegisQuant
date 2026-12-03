# C17 — Keep operational failures out of abstention credit

The six-case public benchmark reports operational failures separately. A failed model
receipt may carry an abstention-shaped answer so downstream consumers cannot use it.
That status does not earn a correct reference response or valid abstention. The
synthetic comparison scorer must mark these cases incorrect and exclude them from
observed abstention precision and recall numerators. Preserve the expected-abstention
denominator and operational failure tally. Preserve the actual answer, route status,
attempts and timing for audit.

Independent acceptance covers an expected-abstention case with a provider failure,
an expected-abstention case with a deliberate model abstention, and an answerable case
with a failure. The public deterministic baseline and labeled script continue to run.
Keep the original pinned score receipts reproducible by retaining the application
revision used to generate them.
