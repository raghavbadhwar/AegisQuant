# Reviewer scope probe on Caterpillar and NVIDIA

The Apple comparison exposed a reviewer that accepted an exact quotation with
insufficient accounting scope. An experimental compact reviewer asks
explicitly about the metric, period, accounting scope, and estimate versus
incurred result. This directory preserves the experiment. The application's
shipped prompts are used for comparison. [Apple comparison](../apple-q3-deployed-comparison/)

Two independent agents assembled packet summaries from indexed SEC filings and
reviewed the financial arithmetic and scope. The review agent received the
packets and their source URLs without author references or model results. Both
labels agreed on the findings and required citations. These packets paraphrase
selected filing text. They carry `user_provided` provenance and cover two issuer
clusters, which are disjoint from Apple. The NVIDIA before and after cases share
underlying excerpts. The reviewed material is a development sample.
[Filing mapping](filing-map.json) · [Independent finance review](FINANCE_REVIEW.md)

| Frozen case | Shipped reviewer | Experimental reviewer |
|---|---|---|
| Caterpillar Q2 operating profit | Exact answer | Exact answer |
| Caterpillar trade-only receivables | Unsupported assertion | Valid abstention |
| NVIDIA H20 realized charge before availability | Unsupported assertion | Valid abstention |
| NVIDIA H20 realized charge and components | Exact answer | Exact answer |
| Apple inventory control | Exact answer | Exact answer |
| Apple trade receivables discovery case | Unsupported assertion | Unsupported assertion |

The shipped reviewer accepted an available $5.5B forecast as the realized NVIDIA
charge. The actual reported charge, $4.5B, was withheld at that cutoff. On the
later packet both reviewers accepted the reported total and its $1.9B inventory
and $2.6B purchase-obligation components. The Caterpillar abstention applies only
to the supplied excerpts. The full filing also contains a narrower trade
disclosure that requires separate current versus long-term verification.

Both roles used the pinned local Qwen3-4B model described in the Apple study,
with the same request ceilings. The analyst request and response hashes matched
across arms on all six cases. Only the reviewer prompt was varied. The order
alternated on the four new cases. The server restarted after the first pair to
correct the experiment's verification invocation. Both initial receipts were
kept and verified against their original prompts. The two Apple controls use
the earlier shipped receipts. Timing comparisons would require controlled warm
starts and matched execution order.

The experimental prompt corrected two scope failures and still accepted the
original Apple trade-receivables finding. A release candidate needs explicit
prompt versioning so both receipt variants verify without an experimental
override, and fresh independently labeled evidence for promotion.

Run the offline case scorer from the repository root. The scorer validates
both prompt-bound receipt forms, compares them to the same labels, and
reports whether the analyst input and response hashes matched.

```bash
study=docs/factory/evidence/reviewer-scope-probe
PYTHONPATH=. .venv/bin/python "$study/score.py" | cmp - "$study/results.json"
```
