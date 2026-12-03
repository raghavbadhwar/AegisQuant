# Audited annual and quarterly filing comparisons

C31 recognizes the exact consolidated fiscal-year window in original EDGAR
10-K and 10-K/A documents. It retains the established quarterly logic.
Annual margin uses only the matching full-year revenue and gross-profit
contexts. Balance values must match the exact period-end instant. Mixed
annual and quarterly windows, ambiguous values and missing scope remain
observable outcomes. The filing desk labels annual and quarterly tables
from the returned observations.

| Issuer, sector | Forms and periods | Independently audited result |
|---|---|---|
| Apple, consumer electronics | 10-Q, 2024 and 2025 Q3 | Margin +0.2335505057 percentage points, inventory −$240M. |
| Caterpillar, heavy equipment | 10-Q, 2024 and 2025 Q2 | Inventory +$1.513B. A consolidated gross-profit cell and a supported net trade receivables comparison were unavailable. |
| Tesla, autos | 10-K, 2023 and 2024 FY | Margin −0.3862650601 percentage points, inventory −$1.609B. Receivables were withheld because the captions did not identify trade scope. |
| Coca-Cola, beverages | 10-K, 2023 and 2024 FY | Margin +1.5406361373 percentage points, inventory +$304M and net trade receivables +$159M. |

The annual originals were audited independently of the candidate output.
Coca-Cola's four annual revenue and gross-profit operands were $45.754B,
$27.234B, $47.061B and $28.737B. Tesla's were $96.773B, $17.660B,
$97.690B and $17.450B. Some equivalent full-year facts occur twice in
notes or under synonymous concepts. The exact chosen source anchors and all
operands appear in the comparison receipts. Both pairs yielded zero
source cells one microsecond before the current filing cutoff.

[Annual capture ledger](annual-ledger.jsonl) · [Exact receipts](receipts/) ·
[Tesla comparison](TSLA-cutoff.json) · [Coca-Cola comparison](KO-cutoff.json) ·
[Quarterly audit](../original-sec-primary/)

## Workspace compatibility

The new deterministic source-tool receipt is versioned. Existing v1
reservations retain their quarterly-only policy for replay. An actual C30
workspace verified and restored under the C31 runtime. Its original annual
abstention and empty packet reopened byte for byte and the same operation made
zero extra model calls. A fresh annual operation on the same synthetic source
fixture produced a populated packet and two local scripted calls. This
compatibility check exercises versioning and restore.

These four development issuers and their source accessions remain excluded
from the primary blinded model holdout.

Independent review also rejected an initial browser label that claimed
quarterly frequency when the response carried no eligible fiscal basis. The
revised label is neutral when eligibility or ambiguity prevents identification
of the period type. Fully supported quarterly and annual results retain their
distinct labels.
[Review record](C31-review.json) · [Rejected browser patch](C31b-rejected-label.patch.gz)
