# Build backlog

The spreadsheet is the original planning snapshot. Update task status and link evidence in this Markdown file as pull requests land. The owner column identifies work that needs a person, including customer observation, rights clearance and investment decisions. [Spreadsheet](backlog.xlsx)

## Build priorities

P0 funds the filing desk. P1 validates paper results. Independent items can run in parallel. Record the receipt or decision in the last column.

| ID | Priority | Owner | Deliverable | Depends on | Acceptance evidence | Status | Evidence / decision |
|---|---|---|---|---|---|---|---|
| B01 | P0 | Founder | Observe the filing-review workflow | — | Five US industrials research teams show how they verify a new filing and share their decision. | Ready | — |
| B02 | P0 | Data engineer | Capture as-filed evidence | — | A retried accession creates one record; an amendment retains the original bytes and source link. | Verified on fixtures | Immutable accession archive and amendment tests. |
| B03 | P0 | Engineer + reviewer | Verify the quarterly comparison candidate | B02 | A real filing pair reproduces gross margin, inventory and trade receivables or explains why a comparison is unavailable. | Fixture verified, real pair blocked | Compare captured filings with verified source anchors. Cloud SEC access returned 403. |
| B04 | P0 | Product engineer | Connect the company-review entry point | B02, B03 | A fresh filing opens a source-linked comparison that reopens offline without editing a fixture. | Partial | Archive comparison and citations are wired. Full company dossiers still need complete sourced assumptions and annual mappings. |
| B05 | P0 | Product engineer | Ship watchlist, review comparison and export | B01, B04 | Save each approved revision once. Compare two revisions after reopening. An unchanged status with a new filing shows both source links. | Verified on fixtures | CLI, API, browser replay, watchlist and CSV export. |
| B06 | P0 | Engineer | Protect and recover pilot records | B05 | An authorized offline restore recovers the source and corrected note; another workspace cannot read or export them. | Partial | Local review backup and restore verify note and IDs. Hosted identity isolation and full source restore remain pending. |
| B07 | P0 | Founder + reviewer | Measure accuracy and analyst time saved | B05 | On blinded cases achieve ≥95% exact answerable results and ≥25% faster median verified review in paired tasks. | Planned | — |
| B08 | P0 | Founder | Decide whether to fund the desk | B06, B07 | Target 3 of 5 teams returning for a second eligible filing and 2 paid extensions. Record eligible teams and actual support cost. | Planned | — |
| B09 | P1 | Quant engineer | Review the accounting patch | — | An opening fee produces a net loss, a blocked order adds zero turnover, and prior receipts remain readable. | Verified on fixtures | Compatible accounting checks implemented in the shared engine. |
| B10 | P1 | Quant engineer | Fix next-eligible simulated fills | B09 | A new buy after a 100 close filled at 110 earns no overnight gain; reconcile cash, existing holdings and fees. | Verified on fixtures | Next-eligible opens, opening risk recheck, replay and reconciled attribution. |
| B11 | P1 | Founder + data lead | Clear market-data coverage and rights | — | Document permitted uses, dated listings, delistings, corporate actions and eligible execution prices before scoring portfolios. | Ready | — |
| B12 | P1 | Quant reviewer | Freeze and score paper forecasts | B10, B11 | Freeze evidence, benchmark and costs before outcomes; score mature forecasts and show missing cases, turnover and uncertainty. | Fixture verified, empirical study blocked | Purged baseline comparison and recomputed base/doubled cost receipts. |

## Conditional investments

Start a P2 item only when the referenced evidence supports it. Keep the simpler implementation when a challenger adds little value.

| ID | Priority | Owner | Deliverable | Depends on | Acceptance evidence | Status | Evidence / decision |
|---|---|---|---|---|---|---|---|
| E01 | P2 | Engineer | Improve filing search | B07 | If source lookup misses material facts, trial BGE against BM25. Keep it for ≥10 points higher recall@5 and ≤1 s cached p95. | Conditional | — |
| E02 | P2 | Engineer + reviewer | Add a cited research writer | B06, B07 | Compare Qwen with the template. Each material figure resolves to original cells; a missing operand or self-citation withholds the claim. Keep only if verified reviews are faster. | Conditional | — |
| E03 | P2 | Quant reviewer | Compare a ranking challenger | B12 | Try ridge before LightGBM. Rerun identical frozen inputs at base and doubled costs; compare net excess return and risk limits using recomputed fills. | Conditional | — |
| E04 | P2 | Product engineer | Add a team workflow or integration | B08 | Two paying teams use the same reviewer handoff or export and the change reduces verified handoff effort. | Conditional | — |
| E05 | P2 | Platform lead | Offer a private institutional deployment | B08 | A paying sponsor requires it and an independent administrator can install, restore and update the signed offline bundle. | Conditional | — |
| E06 | P2 | Founder + data lead | Expand sector or geography | B08 | A sponsor supplies demand and data rights, and the first new cohort meets the filing desk’s accuracy and repeat-use gates. | Conditional | — |

See the [current build state](../factory/STATE.md) and [remaining dependencies](../factory/BLOCKERS.md).
