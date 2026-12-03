# AegisQuant qualification handoff

The goal is **at least 95 independently substantiated points out of 100** for
an AI investment research product. The current substantiated score is
**45/100** based on the reviewed awards below. The existing work is on branch
`codex/institutional-platform`, in draft PR #2 of `raghavbadhwar/AegisQuant`.
Keep the goal active while
release evidence or authorized access is outstanding.
[Draft PR](https://github.com/raghavbadhwar/AegisQuant/pull/2) · [Frozen rubric](QUALIFICATION.md)

## Measured position

| Area | Verified | Available | Evidence or remaining gap |
|---|---:|---:|---|
| Evidence and reproducibility | 20 | 20 | Exact originals, audited comparisons, sealed offline replay, and independently reviewed closure of the bounded development omissions audit. |
| Research and paper workflow | 5 | 15 | Independent browser and application scenarios passed. Observe five analyst teams completing matched tasks and measure repeat use. |
| AI research quality | 5 | 20 | Pinned local Qwen inference retained model identity, usage and failures. Run blinded real cases, matched baselines and a prospective challenger. |
| Bounded self-improvement | 5 | 20 | Reviewed recovery binds original source-tool receipts through restored operations. Independent real holdouts, successive improvements and prospective outcomes remain. |
| Real-world data coverage | 5 | 15 | SEC original filing acquisition and amendment handling passed. CBO captures preserve exact vintages. Rights-cleared market, corporate actions and execution validation remain. |
| Deployment and operations | 5 | 10 | Locked setup, CI, workspace restore and receipt checks passed. Verify authenticated hosted access, tenant isolation, TLS and operational ownership. |
| **Total** | **45** | **100** | **At least 95 points and all critical gates are required.** |

Exact provenance, point-in-time eligibility, deterministic paper-only
execution, human approval of promotion and exact release verification are
critical gates. Synthetic scenarios and exploratory runs establish the
specific mechanisms they exercise. The rubric reserves real holdout, analyst,
market and production awards for corresponding evidence.
[Point awards and study receipts](QUALIFICATION_EVIDENCE.md) · [Release verification](VERIFICATION.md)

## Published checkpoint

The campaign resumed at `bb3d62a5b166b219b0b6ad47288d4c957e95fc1f`.
Both its [push CI](https://github.com/raghavbadhwar/AegisQuant/actions/runs/47106268704)
and [pull request CI](https://github.com/raghavbadhwar/AegisQuant/actions/runs/47106279456)
passed. The incoming handoff's earlier `2940698` checkpoint had 15
substantiated points. C28–C38 added the independently audited source,
comparison, replay and recovery awards documented in the evidence log.
For the current exact release and GitHub checks, see draft PR #2.
[Point awards and study receipts](QUALIFICATION_EVIDENCE.md)

### Earlier checkpoints

Commit `46b95f7d575fd0eab07d543d6854299df8f98aa7` fixes paired evaluation
credit for required corroboration. A candidate now has to quote the complete
reference passage from the correct source on the matching finding. Independent
acceptance reproduced seven failures on the base. All nine sealed tests
passed on the patch, and six archived Apple scores replayed byte for byte.
The exact release passed 485 application tests, five browser journeys,
Ruff, mypy, offline smoke and deterministic replay.
[Factory receipt](evidence/qualification-passages/C27-factory-receipt.json) · [Branch CI](https://github.com/raghavbadhwar/AegisQuant/actions/runs/47069609052) · [PR CI](https://github.com/raghavbadhwar/AegisQuant/actions/runs/47069619215)

C26 adds terminal API recovery for durable model stages and quiesced
workspace restore. Independent re-review verified that the repaired journal
rejects both ineligible saved evidence and a final approval that contradicts
the recorded reviewer. A pinned local Qwen trial resumed at the reviewer.
The reviewer timed out, and a later offline retry reproduced the failed
receipt byte for byte. [Review, exact factory receipt and live trial](evidence/terminal-desk-recovery/) · [API and restore commands](../../apps/terminal/README.md#recover-a-filing-desk-operation)

The terminal adapts Vibe-Trading's prompt, plan, saved review and cost
comparison workflows. The harness applies Harness²'s replay and evaluation
approach through reproducible candidate trials and human-controlled policy
promotion. The adapted TradingAgents comparison timed out on all four
exploratory Apple cases. Its receipts measure that operational failure.
[Upstream design and gap analysis](HARNESS_GAPS.md) · [Comparator evidence](evidence/apple-q3-deployed-comparison/)

Three first-party CBO forecast vintages are pinned with raw-file hashes and
offline cutoff checks. Across two historical quarters, the January forecast
beat persistence on GDP growth and the 10-year Treasury rate and trailed on
unemployment. The six observations share two quarters, and the exact CSVs
became eligible after those quarters.
[CBO archive and reproducible comparison](evidence/cbo-vintages/)

## C29 and C30 original filing checkpoints

C29 captures original SEC sources, pins both first receipt hashes, and verifies
the extraction offline. C30 binds the source-tool receipt to the frozen model
packet and recovery journal. The original submission, primary and both
receipts survive verified workspace backup and restore. Independent review
also verified corruption and downgrade rejection. Check the PR's exact
release receipts for the release gate and award publication.
[Source evidence](evidence/original-sec-primary/) ·
[Restore evidence](evidence/original-sec-workspace/)

## C31 audited comparison checkpoint

Annual comparisons now distinguish full-year windows from quarter and
year-to-date values. An independent reviewer audited two annual and two
quarterly pairs across four sectors. C31 preserves existing tool receipts by
replaying their original projection, and new receipts identify the updated
projection. This supports five more points after the exact release verifies.
[Comparison evidence](evidence/annual-filing-comparisons/)

## C34 to C36 material-omissions audit

Independent review identified two blocking development findings. C35
restored Caterpillar's exact current trade receivables and the issuer's
financing qualifier. C36 reproduces the Solésence original and restated
values with signed Note 3 sources through a separate comparison, eligible
only after the amendment cutoff. Both repairs preserve earlier
projections. The bounded audit supports five points after exact release
verification. The blinded model-quality study remains separate.
[Audit and corrected outputs](evidence/material-omission-audit/)

## C37 matched compact analyst budget

The opt-in `selection-v2` profile pins a 384-token analyst budget and
keeps the reviewer budget at 32 tokens. Existing defaults and archived
receipts retain their original profiles. Use `--response-mode selection-v2`
for the OpenCode CLI and `AEGIS_DESK_RESPONSE_MODE=selection-v2` for the
configured OpenRouter route. Treat this as a synthetic follow-up profile.
Freeze the budget and both routes before any real-data comparison.

The first candidate, SHA-256
`5e735aafd5372732a8198f25a24356e03012405f2150e42c41be5c41cb584d66`,
was rejected because offline receipts and cached outcomes could accept
rehashed over-budget telemetry. Independent acceptance passed all ten
tests on repaired candidate SHA-256
`9eee0f9e9ff193601cf5da2913926df20ec9d658a4ca24174dd1e14a116cc5f4`.
An independent reviewer approved those exact bytes after 30 focused
checks. The work used fixture transports and earned no rubric points.

## C38 archived TradingAgents failure scoring

The qualification CLI accepts a native failure manifest built with
`native-failures --trace FILE` and scores it against the same frozen
suite as the deterministic baseline. The five approved archived trace
digests bind the original bytes, packet, cutoff and evidence set. One
request was recorded per failed turn. Token usage and attempt latency
remain unavailable. The native elapsed time stays in the original trace.

Independent acceptance passed 21 cases and independent review approved
candidate SHA-256
`cdbc7272a4c755e5b5f53c194ce6c72c2ddb918bd9d7071a51d1a447910651c5`.
Three current Apple runs and one cutoff run entered the existing scorer
as operating failures. Future native completions require recorded served
model identity, validated evidence and a completed answer. The archived
failure bridge adds no points to the frozen rubric.

## C39 comparator completion intake and matched free models

C39 adds offline intake for independently approved TradingAgents completion
captures with pinned trace, tool adapter, packet, cutoff, model and usage.
It preserves the older failure bridge. Independent acceptance and re-review
records include the rejected bytes and the repaired candidate.
[Factory review](evidence/native-completion-scoring/)

On two existing synthetic packets with matched AegisQuant budgets, the
deterministic comparator scored 2/2, OpenRouter Nemotron/Gemma scored 1/2
and OpenCode DeepSeek/Jev scored 0/2. DeepSeek timed out twice before
Jev could run. The TradingAgents diagnostic received six zero-cost wire
responses on those same packets. Neither final answer satisfied the
shared answer format. Two capped retries were missing from native usage
and are retained in the wire receipts. These probes add no rubric points.
[Free-route receipts](evidence/matched-free-selection-v2/) ·
[Native comparator diagnostics](evidence/native-free-synthetic/)

## C40 native retry accounting

C40 reconciles the native terminal usage with the responses accepted by
the adapter. The matching comparison also reports tokens and time for the
two replies that reached the output cap and were rejected before retry.
Both synthetic answers remain operating failures under the shared citation
contract. The paired report now includes all six wire attempts from the
same two packets, while C38 and C39 reports reproduce byte for byte.
The frozen score remains 45/100.
[Paired reports and independent capture approval](evidence/native-retry-accounting/)

## C41 offline cohort intake

The custodian can now compare two approved, exact metadata manifests for
shared issuer CIKs, accessions and any overlap of complete reporting windows.
The aggregate report records both file digests. A fabricated September 30
window reproduces the boundary conflict against the published Solésence
development receipt. No new holdout was frozen or scored. The next study
step needs the complete approved development register and a custodian
authorized to screen candidate metadata.
[Intake evidence](evidence/filing-cohort-intake/)

## C42 draft development register

The offline projection maps six known development issuers and 13 SEC
accessions to their pinned archive artifacts. It preserves explicitly
observed reporting windows and lists gaps where the published sources
provide only a period label or partial scope. The study custodian must
complete and approve the exclusion manifest before C41 screens a real
candidate cohort. This draft adds no points.
[Draft register and replay](evidence/development-register-draft/)

## Continue the campaign

1. Start from the draft PR branch. Read `AGENTS.md`, the frozen rubric and
   the evidence log. Confirm the exact remote commit before editing.
2. Reselect a reporting-window- and issuer-disjoint primary cohort.
   The September 2025 provisional bank overlaps the latest Solésence
   development case. Cloud intake disposition hash
   `964b805c2362d783da9a0658b16f018cd259dab5f1809c14de5d415a66350a08`.
   Independent reviewers and an adjudicator seal the new labels after
   rights and cohort criteria are approved.
   [Study protocol](STUDY_PROTOCOL.md)
3. Use C29 original captures and record rights for acquisition, retention and model disclosure. Freeze issuer-disjoint
   packets and independent labels before tuning or evaluation. Run the
   deterministic baseline, incumbent, challenger and native comparator on
   identical packet and cutoff hashes. Archive accuracy, critical omissions,
   abstention, latency, usage, failures, uncertainty and case-level regressions.
4. Run preregistered prospective outcomes and independently approved
   candidate releases on fresh real holdouts. Preserve rollback and the C30
   original-source tool proof in each restored run.
5. Qualify rights-cleared execution and market history. Run the five-team pilot
   and hosted authorization and isolation checks. Store the verified evidence
   with exact release records and score against the existing rubric.

Use the software factory for all new tickets. Keep builder, test author and
reviewer independent, pin the base and approved patch digests, and run at
most two disjoint tickets. Record any rejected candidate and reverify repaired
bytes. Push reviewed work to draft PR #2.
[Factory workflow](../../tools/software-factory/README.md) · [Real filing and analyst protocol](STUDY_PROTOCOL.md)

## External access and evidence

| Dependency | Current status | Evidence needed |
|---|---|---|
| Free inference | Both OpenCode and all three configured OpenRouter bindings were present. The named OpenRouter pair returned a verifiable inventory answer, followed by a reviewer HTTP failure on the corroboration case. DeepSeek timed out on both. | Repeat the same synthetic health check if the route changes. Before a real run, resolve the independent disclosure and holdout gates. Freeze native answer mapping before real evaluation. Preserve both all-attempt wire usage and native-accepted usage using C40. |
| Original SEC filings | C29–C36 verified original bytes and receipts, cutoffs, correction scope, and audited comparisons on development issuers. | The study custodian needs the EDGAR operator contact and signed retention, publication and named-provider disclosure permissions. Screen complete reporting windows and archive overlap checks before any primary labels or model calls. |
| Market, corporate actions and execution | The requested markets are the U.S. and India. Frozen fixtures cover paper mechanics. IEX historical access was denied in the earlier Cloud task. | Provide an approved price, delisting, halt, corporate actions and historical membership source plus eligible fills or quotes for out-of-sample cost and stress qualification. |
| Independent labels and analyst pilot | The protocol and acquisition checklist are drafted. No study staff or analyst teams are designated. | Name the custodian, two finance labelers and adjudicator. Provide an authorized route to recruit five teams. Freeze the primary cohort and two fresh improvement holdouts. |
| Hosted pilot | Local verification and workspace restore are available. This Cloud instance exposes SSH only. | Supply the authorized host, identity provider, operator and two test tenants for TLS, tenant-isolation, restore and ownership checks. |

Use OpenCode DeepSeek V4.1 Flash Free for the analyst and Jev 1.13 Free
for typed review. The OpenRouter free candidates are NVIDIA Nemotron 3.5
Super VL for reasoning and Gemma 4 31B for decision review. Confirm current
zero pricing, resolved model and usage before comparing routes. Anonymous
Jev evidence includes a correct rejection and a false rejection. The
authenticated free comparison remains outstanding.
[Provider commands and configuration](MODEL_DESK.md) · [Recorded probes](evidence/opencode-free-probes/) · [Remaining dependencies](BLOCKERS.md)

## Verify the checkout

From the branch checkout root:

```bash
git rev-parse HEAD
bash scripts/codex-cloud-setup.sh
bash scripts/codex-cloud-smoke.sh
uv run pytest
uv run ruff check aegis apps tests scripts/generate_demo_data.py
uv run ruff format --check aegis apps tests scripts/generate_demo_data.py
uv run mypy aegis apps
(cd apps/terminal && npm ci && npm run build && npm test)
```

Run the terminal browser suite with Chromium installed according to the
terminal README. Verify real TCP loopback separately when using the
network-denied factory. Reconcile receipts and compare two clean replays
byte for byte. Check both GitHub CI events against the exact committed
head and preserve the review artifacts.
[Terminal verification](../../apps/terminal/README.md#browser-verification) · [Verification and release receipts](VERIFICATION.md)
