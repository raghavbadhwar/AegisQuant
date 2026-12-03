# Development audit of material omissions

Independent review checked the same consolidated periods and duplicate
operands in the published Apple, Caterpillar, Tesla, and Coca-Cola filing
pairs. It found no numerical contradiction in the supported comparisons.
It found one material omission in Caterpillar's originally published desk
packet. Its revenue notes report separately scoped current receivables
of $8.024B and $8.354B. Those balances include the issuer-described
inventory-financing arrangements with certain dealers and differ from
long-term balances, broader trade-and-other captions, and Finance segment
receivables.

[2024 source cell](https://www.sec.gov/Archives/edgar/data/18230/000001823024000045/cat-20240630.htm#f-488) ·
[2025 source cell](https://www.sec.gov/Archives/edgar/data/18230/000001823025000040/cat-20250630.htm#f-482)

## Separate real restatement diagnostic

| Solésence 2025-09-30 fact | Original 10-Q | Amended 10-Q/A | Difference |
|---|---|---|---|
| Net inventory | $18.869M, Fact000057 | $15.127M, Fact000059 | −$3.742M |
| Q3 gross profit | $3.370M, Fact000204 | $3.474M, Fact000206 | +$104K |
| Q3 sales | $14.597M, Fact000189 | $14.597M, Fact000191 | $0 |

The independent audit also tied net inventory to the amendment's Note 3
reconciliation facts 605–607 and gross profit to facts 657–659. The
amendment's SEC acceptance was 2026-11-10 at 21:39:55 UTC and its
conservative availability was 2026-11-11 at 00:00:00 UTC. The original
and amended primary SHA-256 values are
`9c7d29f75db0b1fbf3f7ea968d1e34b5dce5a88380f18196dd1cb7c5813ec0f9`
and `3bede9dfca3403da1df5583b72f34fffb86fe339cb1c9477a28d7aabda442d2f`.

The exact previous release withheld the amendment before its cutoff. After
eligibility it returned `missing_input` for every metric. An independent
isolated check found that its parser omits the 2015 iXBRL numeric
transformation namespace used by both files. With the relevant numeric
transformation recognized, the comparative engine correctly rejected the
same-period pair from its year-over-year comparison. A dedicated
correction view should bind the original, amendment, reconciliation
anchors and their separate eligibility dates.

[Original filing](https://www.sec.gov/Archives/edgar/data/883107/000199937125017415/sol-10q_093025.htm) ·
[Amendment and reconciliation](https://www.sec.gov/Archives/edgar/data/883107/000199937126025094/slsn-10qa_093025.htm) ·
[Current-release comparison](solesence-current-release.json)

These are development diagnostics outside the provisional holdout. The
material-omissions award awaits closure of the blocking findings.

## Caterpillar correction

The repaired comparison recognizes both currently eligible original note
cells and reports +$330M. The cited summary and model evidence retain
the original financing qualification. Before the later source is
eligible, neither amount reaches the comparative packet. The prior
source-tool receipt versions replay their earlier verdict, and new
receipts bind the updated projection. The other audited issuer-pair
comparisons retain their sealed output.

[Caterpillar corrected comparison](caterpillar-corrected-comparison.json) ·
[Scoped implementation contract](../../../../tools/software-factory/qualification/trade-receivables-notes.md)

The full software-factory check detected that two C32 sandbox transcripts
were named with a Python source extension. They now use `.py.txt` without
any changes to their original bytes. The isolated replay invocation with
the attachment filenames reproduced the historical result SHA-256
`d6c83718bd8ff29d312610c8f48857e67f9520004053a24849acf7051b25ced4`.
The revised factory base contains only that archival layout change.
[Independent C35 review](C35-review.json)

## Solésence correction view

C36 compares original and amended facts through a separate operation. It
verifies the same issuer and fiscal period, the issuer's explicit original
filing date and form, exact accepted source vintages, and availability.
It parses the 2015 numeric transform only for this dedicated workflow.
An adjusted value requires the corresponding signed Note 3 reconciliation
in a verified tagged note, with matching fiscal context and caption.
Ambiguous or unsupported corrections are withheld.

The exact official SEC pair now reproduces the three audited results
above. The signed adjustment anchors are `#Fact000606` and
`#Fact000658`. The browser was exercised with the original archives.
It showed zero cells before the amendment cutoff, displayed source
and adjustment links at eligibility, exported the submitted JSON
bytes even after unsubmitted field edits, and preserved the original
quarterly workflow. It made zero desk or model requests.

[Before-cutoff receipt](solesence-withheld.json) ·
[Eligible correction receipt](solesence-correction.json) ·
[Independent browser receipt](solesence-browser.json) ·
[Archived implementation contract](../../../../tools/software-factory/qualification/same-period-restatements.md)
