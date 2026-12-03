# SEC original-primary capture

C29 adds `aegis pit ingest-sec --original-primary`. It retains the complete
submission and its first retrieval receipt, verifies the EDGAR header against
the submissions feed, then records the exact embedded primary document and
its derivation receipt. The ledger binds both full receipt hashes and the
byte range. Offline comparison re-verifies those bytes before citing cells.
Use a fresh archive if an accession has already been recorded in legacy mode.

The live capture acquired six first-party filings across Apple, Caterpillar
and Tesla. Two same-issuer quarterly pairs verified cell provenance. The Tesla
2024 annual report and its subsequent amendment share a reporting period and
retain distinct accessions and hashes. Only the original was eligible one
microsecond before the amendment's availability cutoff. Both were eligible
at the cutoff.

| Issuer | Live check | Observed result |
|---|---|---|
| Apple | Gross margin and inventory comparison | Margin +0.23355050572473256186334204699674 percentage points and inventory −$240M. Six source cells and two calculated excerpts entered the packet. |
| Caterpillar | Inventory and absent gross-profit cell | Inventory +$1.513B. Two source cells and one calculated excerpt entered the packet. Other metrics reported missing input. |
| Tesla | Original and amended FY2024 annual filings | Separate captures for `0001628280-25-003063` and `0001104659-25-042659`. The amendment first became eligible at 2025-05-01T00:00:00Z. |

The Apple and Caterpillar packets each held zero excerpts one microsecond
before the current filing cutoff. Reingesting Apple accession
`0000320193-25-000073` preserved the four-row ledger digest
`40235f7c2705b19d7bbe22f71f53fc76209bf51b6fad82cef1c7fdb33c1386aa`.

For a fresh archive, run the repository ingest command with a contact-bearing
SEC user agent and these filing-date windows.

| Ticker | Filing-date windows |
|---|---|
| AAPL | 2024-08-01 to 2024-08-02, 2025-08-01 |
| CAT | 2024-08-07, 2025-08-06 |
| TSLA | 2025-01-30, 2025-04-30 |

Use `python -m apps.model_desk filing-packet --dataset-kind archived` with
each pair and the cutoff in the published packets. Data file hashes and
official complete submission URLs appear in the ledger and receipts. Receipt
hashes are for this specific capture. Reacquisition timestamps produce new
receipt hashes in a new archive. Raw SEC files were captured locally. The
published evidence contains hashes, routes and derived packets.

[Artifact ledger](artifact-ledger.jsonl) · [Exact receipts](receipts/) ·
[Apple packet](AAPL-cutoff.json) · [Caterpillar packet](CAT-cutoff.json) ·
[Factory contract](../../../../tools/software-factory/qualification/original-sec-primary.md)

## Rejected candidate

Independent review found that the initial implementation accepted a later
same-body receipt in place of the first capture. Two independently resealed
cases reproduced the failure. The repair pins the first parent and primary
receipts to the immutable artifact row and keeps the pins across recapture.
The rejected patch SHA-256 is
`ccb381dec0f69403b4e7eaaef2bd1a7c5dfe7ee1d0cc71915326708bf67ec8b7`.
[Rejected bytes](C29-rejected.patch.gz)

The re-review verified all six relocated primary ranges and full original
and derived receipt hashes. It confirmed the expected Apple and Caterpillar
cutoffs and source anchors and Tesla's amendment eligibility. On the real
Apple retry archive, removing either pinned first receipt blocked verification
even though the later valid receipt of that kind remained. Twenty-two scoped
checks passed, including thirteen sealed acceptance cases.
[Independent review](C29-review.json)
