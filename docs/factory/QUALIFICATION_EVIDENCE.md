# Qualification evidence

## Reviewed point awards

Independent review substantiates **15 of 100 points** through release
`23903f818e4c5321206e4c5228f1e39324e0856c`. Each award covers one existing rubric row.

| Frozen rubric row | Points | Supporting evidence |
|---|---:|---|
| Independently exercised research and paper-workflow scenarios | 5 | Browser and application receipts cover research, comparisons, review, persistence, exact reconciliation and simulated fills. [Release verification](VERIFICATION.md) |
| Genuine candidate inference with pinned artifacts and usage | 5 | The local Qwen runs preserved model and runtime digests, candidate receipts, time, token counts and operational failures. [Inference evidence](#genuine-local-inference) |
| Reproducible local operations and workspace recovery | 5 | The exact reviewed release passed locked setup, branch and pull request CI, a full local restore, receipt checks and restart recovery. [Operations verification](VERIFICATION.md#archived-promotion-release) |

The remaining rows await independent release evidence. The exploratory filing
and model probes guide development. The held-out quality, real-data coverage,
analyst pilot and hosted release gates remain open. [Frozen rubric](QUALIFICATION.md)

## Genuine local inference

The first real inference run used the application at
`21cb1301e50f88d1496e14f817f486fd768414f3`. Qwen3-4B-Instruct-2507 Q4_K_M ran through
the loopback provider and llama.cpp b12774 on four CPU threads. The Docker Model Runner
manifest declared Apache-2.0. The exact model manifest was
`sha256:8cd2927dc3a33531aa57f2479e2dcfb16e3bf53e31de561a612fcbc3cf6a6893`.
The GGUF digest was
`sha256:3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597`.
The runtime archive digest was
`sha256:ab5837cca2317cfb7ecb5f85b550934e7355cd9df74cdde6e106581457034dbb`.
[Model registry](https://hub.docker.com/r/ai/qwen3) · [Runtime release](https://github.com/ggml-org/llama.cpp/releases/tag/b12774)

| Run on the six synthetic regression cases | Correct | Required source recall | Failures | Median case time |
|---|---:|---:|---:|---:|
| Deterministic literal extraction | 6/6 | 100% | 0 | — |
| Qwen3-4B, pinned prompts, 15 s per call | 5/6 | 75% | 1 invalid answer | 13.190 s |
| Qwen3-4B, grouping-prompt experiment, 15 s per call | 4/6 | 50% | 2 timeouts | 15.041 s |

All published findings retained exact quotes. The original model returned the same exact
observation twice with one citation each. The contract rejected the duplicate. In a
targeted warm run with a 30-second call budget, the grouping prompt returned one finding
with both citations and passed review. The six-case rerun experienced heavier CPU
contention and two timeouts. The prompt remains an experiment.
[Original run receipt](evidence/qwen3-4b-synthetic.json) · [Grouping experiment receipt](evidence/qwen3-4b-grouping-synthetic.json)

## Real filing discovery

The Apple Q3 FY2024 and Q3 FY2025 public mirror bodies contain 889,136 and 888,048 bytes
respectively, matching the sizes on the public EDGAR index. Their digests are
`85113c39b6f1cbeea1cde2848d3c8e3beb5e0b86de06ac593011a7780c880026` and
`ec86034c4029ea892d587f95cf5c9c2e3a08228929fbabf269dec3c1cb26d768`. These
are pinned mirror hashes. Official byte equality remains unverified. Two local capture
attempts produced two immutable ledger records and retained the actual acquisition URLs.
[Prior SEC index](https://www.sec.gov/Archives/edgar/data/320193/000032019324000081/0000320193-24-000081-index.htm) · [Current SEC index](https://www.sec.gov/Archives/edgar/data/320193/000032019325000073/0000320193-25-000073-index.htm)
[Prior mirror](https://github.com/yunethiri/Stocks-MultiAgent/tree/f736630812eb9be3c58ad9bb81e4a6ff415e5ba4) · [Current mirror](https://github.com/xbradmx/CFA_Institute/tree/046ca2356d679721e3299753974f8c00b26e07ef)

The parser primitives identified consolidated net sales of $85.777B and $94.036B, gross
profit of $39.678B and $43.718B, and inventory of $6.165B and $5.925B. The independent
calculations found gross margin up 0.233551 percentage points and inventory down $240M.
The receivables line required additional trade-scope corroboration. A separate reviewer
verified these results without seeing model outputs or the draft labels. This is an
exploratory packet-only review by agents of one issuer and two filings. Human labeling
and a source-disjoint holdout remain open.

EDGAR lists the FY2024 acceptance as 2024-08-01 at 18:03:34 Eastern and the assigned
filing date as 2024-08-02. The original application rejected this ordering. The
availability calculation stayed conservative. Direct SEC access returned proxy HTTP 403
for both EDGAR hosts. The request for an instance-level grant did not complete, and
the mirror experiment used `user_provided` evidence packets.

### Paired exploratory results on the Apple packets

| Route | Correct out of four | Operational failures |
|---|---:|---:|
| Deterministic literal extraction | 2 | 0 |
| Qwen3-4B, up to 15 seconds per call | 1 | 3 |
| Qwen3-4B, up to 30 seconds per call | 1 | 3 |

Both model runs correctly abstained on the pre-cutoff packet and timed out on the two
comparisons and the ambiguous receivables question. The failure receipts retained their
packet and attempt bindings. The deterministic method correctly abstained on the cutoff
and ambiguous cases and missed both answerable comparisons. The deadline experiment ran
on shared CPU, so it does not isolate model throughput. The first three questions share
one issuer and period. The pre-cutoff question reused the margin evidence and is scored
in a separate suite of one case. [Frozen packets, labels, route receipts, and paired scores](evidence/apple-q3-exploration/)

To reproduce the score byte for byte on the paired evaluator, run this from the project root.

```bash
study=docs/factory/evidence/apple-q3-exploration
.venv/bin/python -m aegis.harness.desk_qualification score \
  --suite "$study/current.suite.json" --left deterministic \
  --right "$study/current.qwen3-4b-15s.manifest.json" \
  | cmp - "$study/current.qwen3-4b-15s.scores.json"
```

### First factory wave

The factory reviewed and independently tested both patches on base
`dc6cdbf378a64e2bfc423235017e82e24702a153`.

- C15 preserves an earlier EDGAR acceptance with a later assigned filing date, while
  maintaining the availability cutoff. It passed three focused cases, 362 isolated
  application tests, Ruff and mypy. Patch SHA-256
  `01b047dfa7c68bea1ac04abf5d780c0e18f62eb1c704402f99a3b31771c1a5a8`.
- C16 adds paired frozen scoring, preserves operating failures, rejects future and
  mismatched evidence, and exports label-free packets for separate runner processes.
  It passed five focused cases, 364 isolated application tests, Ruff and mypy.
  Patch SHA-256 `b1b5a873c5450702883e93c3807a79af42444848c647025b61c52bc5aa615630`.

Two socket-based integration tests passed in the separate real-loopback lane. This keeps
the factory's isolated verifier network-denied while still exercising actual transport.

### Compact selection prototype

The next experiment used short numbered evidence excerpts. The model selected aliases
and the application expanded them to exact original quotes and source IDs. A separate
reviewer still checked accepted findings. At the same 15-second per-call limit this
prototype answered both inventory and margin correctly, abstained before the cutoff,
and withheld the receivables claim after review. The result was **4/4** versus **1/4**
for the original route, with zero operating failures versus three. Across seven calls it
used 1,928 prompt tokens and 43 completion tokens. These are reused development cases.
The prototype requires separate qualification on unseen filings before any promotion.
[Current-period comparison](evidence/apple-q3-exploration/current.original-v-compact-15s.scores.json) · [Cutoff comparison](evidence/apple-q3-exploration/cutoff.original-v-compact-15s.scores.json)

### Failure scoring correction

C17 stops a failed model attempt from earning credit as a deliberate abstention.
On the frozen scripted benchmark, observed abstentions decreased from three to one
and precision rose from one-third to one. Correct cases, abstention recall and the
two operational failures stayed fixed. An all-outage test now scores zero correct
cases. C17 passed two focused checks and 369 offline application tests at its
reviewed release. Patch SHA-256
`8b12c8e1a70ef15ec7e0edca7088523d64e06efc86daa2976f853f8537b7c0ae`.

### Offline workspace recovery

C18 captures the local filing workspace in a hash-bound directory and validates it
before publishing to a new destination. The independent release review rejected the
first implementation after identifying budget, path traversal and database-schema
gaps. The repaired bytes passed all six original acceptance cases, four additional
independent probes, Ruff, mypy and 373 isolated application tests. Patch SHA-256
`d79b04dde370f8c140029e82dce9fce41c7885a656bbe8e89bd188d02d3c536a`.

The fresh terminal reopened the restored watchlist, thesis approval history, paper run,
filing comparison, and model receipts without contacting a provider. A pending model
operation retained its previous status and made no duplicate call. The restore tests
used labeled synthetic filings. [Recovery instructions](MODEL_DESK.md#offline-workspace-recovery)

### Native comparator reconnaissance

TradingAgents v1.0.1 ran a packet-only integration against its unmodified native
engine, filing tool and evidence recorder. Both scripted checks preserved the exact
eligible excerpts and withheld a future fact. One authorized loopback Qwen run on the
Apple margin question timed out after 15.04 seconds before a completed tool call or
answer. The native failure trace retains the model and packet hashes. It is a single
adapted route probe with final usage unavailable. [Comparator and reproduction](evidence/tradingagents-comparator/README.md)

### Human holdout availability

The public FinanceBench and FinRank data use noncommercial terms. FinanceBench's
extraction cases and FinRank's harder distractor packets did not yield suitable,
directly scoreable cases under the selector's exact quote and packet limits in the
screened set. The product qualification needs independent references authored against
appropriately scoped EDGAR materials or a separately qualified retrieval and computation
track. No benchmark labels from those datasets were redistributed.
[FinanceBench](https://github.com/patronus-ai/financebench) · [FinRank](https://github.com/datanxt/FinRank/tree/916dc27e77b90e294ea1b3a2cc5b0abcf07392d1)

### Compact selector implementation

C19 integrated the opt-in selection protocol and preserved byte-identical legacy
receipts and their outer manifests. The independent review required retaining the
per-excerpt availability context and rejecting impossible reviewer outcomes. The
repaired candidate passed 11 original acceptance cases, three independent repair
probes, Ruff, mypy and 380 isolated application tests. Patch SHA-256
`c1174eb2a25308c846e16dcaf1a7ec829d170c0eef8f03a5ceb5e31bd6096017`.

The earlier 4/4 Apple result used the short prototype prompts described above.
The reviewed implementation adds UTC availability metadata. Production inference
quality on independently authored, unseen evidence remains unmeasured.

### Named free hosted provider

C20 verified the fixed OpenRouter endpoint, exact named free model, zero-price
request controls and no fallback. Its repair rejects nonzero upstream charges
even when the top-level OpenRouter cost is zero. The tested dual role uses two
explicitly named free variants with the same key binding, preserves eligible
source filtering, and records provider failures without credential details.
C20 passed 29 focused tests, 25 additional independent cost probes, and 415
isolated application tests. Patch SHA-256
`3676ff4cc2fc3e0eb40c4260e8439331249bb7b027b8fd516bc91feb76276530`.

The OpenRouter catalog is reachable from this Cloud environment. The catalog
reported `google/gemma-4-31b-it:free` at zero input and output price with JSON
support. Authenticated model quality and account billing have yet to be tested.

### OpenCode free analyst and decision reviewer

OpenCode's live catalog confirmed zero input and output pricing for
`deepseek-v4.1-flash-free` and `jev-1.13-free`. The official CLI reached
DeepSeek, and OpenCode reported that the anonymous free limit had been reached.
The request did not produce an answer or completed billing record. The Jev
System One endpoint completed two anonymous synthetic decisions. The application
adapter independently withheld a conflicting synthetic proposal and verified
the exact free model, zero reported cost and native usage. These probes did
not complete a paired live DeepSeek/Jev run. [Recorded probes](evidence/opencode-free-probes/)

The OpenRouter fallback screen checked named `:free` variants ordered by the
catalog's finance and accounting benchmark, checked zero input and output
price, and required JSON mode and output token controls. NVIDIA Nemotron 3.5
Super VL was first of seven matching variants. It is the initial fallback
candidate pending a same-packet live quality comparison.
[OpenRouter catalog sorting and filters](https://openrouter.ai/docs/api/api-reference/models/get-models)

C21 passed 29 sealed acceptance cases, ten independent repair probes, Ruff,
mypy and 444 isolated application tests. C21 validates native free usage and
requires stored transport provenance to match role, exact model identity and
reported token counts. It preserves the legacy receipt format. Patch SHA-256
`4252d8b837935c6a4c481409a2a63dafc146b67c43de7f5fda49afb795ea8817`.

### Shipped compact prompts and native comparator

At `8517bfffc071c8ce973617f73413597ddafd0257`, the compact route matched three
of the four frozen Apple references. It completed every case. Full quote matched
one reference and timed out on the other three. Deterministic extraction matched
two. An independent reviewer reproduced all eight application receipt bindings
and all four TradingAgents native request hashes. Native TradingAgents timed out
on its first request in all four cases, with no committed filing tool call,
terminal answer or final usage event. The native receipt is operational evidence
from one adapted route on a shared local server.
[Frozen route and scoring receipts](evidence/apple-q3-deployed-comparison/)

The compact reviewer accepted general net receivables excerpts on a question
about trade receivables. An experimental reviewer prompt retained the same
analyst outputs and corrected two other scope failures in four development
packets from Caterpillar and NVIDIA. It still accepted the Apple trade finding.
The two new issuers use agent-normalized indexed SEC text with independent
agent finance review. Official archive bytes, human labels, and a prospective
holdout remain open. The experimental prompt remains unpromoted.
[Probe and finance review](evidence/reviewer-scope-probe/)

### Archived policy approval replay

C22 binds the original observations and approval history in an archived desk
release. Approval and activation replay the reports across the lineage without
model access. The first candidate applied its archived size limit to legacy
synthetic releases and failed independent review. The repair restored the legacy
activation, approval and parent paths. Independent recheck accepted the archived
limit at 4 MiB and rejected files one byte over the limit. It also rejected
altered trial outcomes and reordered or substituted ancestors under recalculated
hashes. Two generations and rollback were verified with scripted observations.

The final patch passed four sealed acceptance tests, nine additional independent
checks, Ruff, mypy and 448 isolated application tests. Patch SHA-256
`2546da89017d1148d92f764ddb2bab24a38d67690a3196db34c38da8895fdbbf`.
[Factory receipt](evidence/policy-replay/C22-factory-receipt.json) · [Approval workflow](DESK_LEARNING.md)

### Filing caption scope

C23 withholds mixed trade and finance receivables from the current trade-only
observation, source cells and derived filing-desk claim. It retains other metrics,
the eligible prior trade-only cell and captions with a complete affirmative finance
exclusion. Independent review found that the first revision misread modified
negations such as “not currently excluding.” The repaired parser passed those
cases, partial and reversed exclusions, and affirmative controls.

The exact factory candidate passed seven sealed acceptance tests, 13 independent
caption probes, Ruff, mypy and 455 isolated application tests. Patch SHA-256
`9bb7a4546acb638f8f599a5757e98387010f1acd080b3d132f2ff3d604f72c4c`.
[Factory receipt](evidence/receivables-scope/C23-factory-receipt.json) · [Caterpillar filing context](evidence/reviewer-scope-probe/FINANCE_REVIEW.md)

### Recoverable filing desk role results

C24 adds an optional journal to the local CLI. It binds the review to the exact
packet, prompts, provider and policy, claims each call before requesting it, and
commits the validated outcome before the next role. A live Qwen run resumed one
committed analyst result, called the reviewer once and reproduced the final
receipt without a model server. [Live recovery and exact factory receipt](evidence/desk-stage-recovery/)

The first independent fault injection stopped before the analyst result had
committed and correctly produced an uncertainty error. QA resealed the recovery
check at the committed boundary while retaining the uncertain-call regression.
The approved patch passed 12 acceptance and 82 adjacent independent checks,
Ruff, formatting, mypy and 467 isolated application tests. Patch SHA-256
`aee8ca2b708b4b88ba81e0133b0be21c39416f9d5e2e646ba31b743d34f2e460`.

### First-party macro forecast vintages

C25 captured three official CBO CSVs with zero-cost keyless HTTPS, verified the
original blob digests and retained the raw retrieval receipts. The offline
capture exercises the published CSV cutoff, distinct from the three earlier
report dates. The actual query returned zero rows one microsecond before the
cutoff and nine rows at the cutoff. A separate parser matched all nine exact
decimals and CSV line references. [Capture and forecast rows](evidence/cbo-vintages/)

Independent review found that a named pipe in a malformed local archive could
stall an early candidate. The approved repair rejects nonregular, linked and
oversized archive files, retains original receipts on retry and reproduces the
result after relocation. Seven acceptance cases and 462 isolated application
tests passed with Ruff, formatting and mypy. Patch SHA-256
`ad66ff26bbcb12dfe00543bc11fe774e2a0545cc942222cf7f72371a0dce6882`.
[Factory receipt](evidence/cbo-vintages/C25-factory-receipt.json)

A separate retrospective comparison used later CBO releases to score the
January 2025 forecast against persistence on two completed quarters. The
forecast had lower absolute error for GDP growth and the Treasury rate, and
higher error for unemployment. The six observations share two quarters.
The exact CSVs were published after those quarters and the result supplies
no prospective or execution evidence. [Data and reproduction](evidence/cbo-vintages/#retrospective-forecast-errors)

### Required passages in paired evaluations

C27 fixes a false positive where the right document ID earned credit for an
irrelevant quote. Each required passage must now appear in full in one grounded
citation on the corresponding finding. Seven sealed regressions reproduced on
the base. All nine sealed cases and 22 scoped independent checks passed on the
approved candidate. Six published Apple scores replayed byte for byte, and
archived policy promotion retained its original scoring.

The handoff passed Ruff, formatting, mypy and 483 isolated application tests.
Patch SHA-256
`38994490a5bc6e135f96c167f45980fcee9b67020229796649d2d76dd0d6499d`.
[Factory receipt](evidence/qualification-passages/C27-factory-receipt.json)

### Terminal filing review recovery

C26 freezes the filing packet and durable model stages for an opt-in terminal
API operation. It validates saved replies and final decisions offline, and
preserves the journals through quiesced workspace backup and restore.
Independent review rejected two semantic inconsistencies in the initial patch.
The repaired candidate refused both, passed 52 scoped independent checks and
replayed an existing C24 CLI receipt byte for byte. The factory passed 483
isolated application tests with Ruff, formatting and mypy.

A live local Qwen trial restored the completed analyst stage and issued only
the next reviewer request. The reviewer timed out and the terminal later
returned the same explicit failed receipt with the model server stopped. The
trial used synthetic source filings and earns no additional rubric points.
[Rejected and approved reviews, trial and exact receipts](evidence/terminal-desk-recovery/)


### Browser recovery and first-party filing verification

C28 connects new browser operations to durable API recovery and retains legacy
draft identity. An independent reviewer approved the exact source patch and all
eight Chromium journeys passed. An independent byte and cell audit confirmed
both original Apple documents from the official complete submissions. The two
issuer captures and matched synthetic free-route probes advance qualification
without satisfying another full rubric row. The score remains **15/100**.
[Recovery, SEC evidence and route receipts](evidence/dec-03-recovery/)


### Original SEC primaries

Independent review approved an additional 5 points for accession provenance,
retries, cutoff checks, amendment handling and integrity failure, and 5 points
for first-party filing acquisition and updates across issuers. These awards
apply after exact C29 verification and publication, raising the substantiated
total to **25/100**. The draft PR records release checks. The reviewed cases
include two audited 10-Q pairs and a separate 10-K/10-K/A amendment capture.
The wider form and sector comparison row and the sealed historical replay row
remain open. [Pinned original evidence and review](evidence/original-sec-primary/)


### Original source-tool recovery

C30 adds the original comparison request and source receipt to the terminal
operation association. The audited workspace restore preserved all original
source captures and reproduced the same frozen packet and tool receipt.
Combined with the existing controlled candidate-edit and rollback workflow,
independent review approved five more points for recoverable stage and tool
receipts and auditable restoration after exact C30 release verification.
The draft PR records the release checks for the **30/100** checkpoint.
[Recovery evidence](evidence/original-sec-workspace/)


### Representative original filing comparisons

C31 extends the audit to original annual filings for Tesla and Coca-Cola.
Together with the Apple and Caterpillar quarters, the cases cover two
SEC forms, four sectors, and six fiscal period ends. Independent review
confirmed exact operands, ambiguous and missing field treatment, and
eligibility at the pinned cutoffs. It approved five points for representative
comparisons once exact C31 release verification passes. The draft PR records
the corresponding **35/100** checkpoint.
[Annual and quarterly audit](evidence/annual-filing-comparisons/)


### Sealed historical filing replay

On the exact C31 application commit, two independently executed,
network-denied replays produced the same bytes before and after archive
relocation. The independent reviewer verified all 22 cited source cells
across four annual and quarterly cases, including their exact cutoff
behavior and financial arithmetic. This supports five points after
publication and exact release checks, bringing the total to **40/100**.
[Replay suite and proof](evidence/sealed-historical-filing-replay/)


### Independent material-omissions audit

The bounded original-filing audit found missing Caterpillar trade
receivables and an undisplayed Solésence same-period restatement.
C35 and C36 close the findings. Independent review confirmed all exact
source anchors, signed reconciliation, cutoff withholding, and legacy
projection preservation. The reviewed audit supports five more points
after exact release verification, raising the total to **45/100**.
The primary blinded benchmark still needs its separate labels and run.
[Independent review and correction receipts](evidence/material-omission-audit/)


### Matched free-route and native completion diagnostics

The two existing synthetic cases were replayed with the same frozen
packets and analyst/reviewer budgets. Deterministic extraction matched
both, Nemotron/Gemma matched inventory, and DeepSeek timed out on both.
The pinned TradingAgents v1.0.1 engine completed both canonical synthetic
turns over the verified free Nemotron route. Both answers failed the
shared citation schema, and a native usage total excluded two capped
retries that are preserved in the wire records.

C39 adds approved native completion intake to the offline paired scorer.
The rejected candidate patches and independent technical reviews are
preserved alongside the factory receipt. See draft PR #2 for exact
release checks. The synthetic diagnostics and tooling add no points.
[Matched free routes](evidence/matched-free-selection-v2/) ·
[Native diagnostic captures](evidence/native-free-synthetic/) ·
[C39 factory evidence](evidence/native-completion-scoring/)


### Wire retries in the native comparator

C40 reconciles accepted native responses separately from all wire attempts.
The independently approved corroboration capture retains four responses,
including two length-limited attempts with 2,406 input and 768 output
tokens in total. Both original native answers remain operating failures.
The two-case paired report records all six attempts on the unchanged
packets. The preexisting C38 and C39 reports replayed byte for byte.
This synthetic comparison adds no qualification points.
[Paired comparison and capture records](evidence/native-retry-accounting/)


### Offline disjointness check for filing intake

C41 pins exact development and candidate metadata before screening for
shared issuer CIKs, shared accessions and overlapping reporting windows.
Its aggregate report demonstrated a closed-date conflict against the
published Solésence development receipt without exposing any candidate
identifiers. The candidate windows are fabricated. Custodian approvals,
independent labels and prospective outcomes are still pending, and the
score stays 45/100.
[Reproducible intake evidence](evidence/filing-cohort-intake/)

### Draft development filing register

C42 projects development identities and observed reporting windows from
eight pinned archive artifacts. The identity inventory contains all 13
distinct issuer and accession pairs represented by SEC URLs in the
published evidence directory at this checkpoint. The separate window
projection keeps unsupported dates out of the screening input and records
known scope gaps for custodian review. The draft adds no qualification
points.
[Draft records, source locators and reproduction](evidence/development-register-draft/)
