# First-cycle contract · As-filed quarterly changes

This proposal adds a pure-Python comparison function and tests to AegisQuant. It consumes selected, validated facts. Acquisition, taxonomy interpretation, revision selection and UI integration remain separate tasks. The existing annual normalizer and public CLI retain their behavior. Test values are synthetic.

## File ownership

| Lane | Proposed output in the target repository |
|---|---|
| Build | `aegis/fundamentals/filing_change.py` |
| Test | `tests/fundamentals/test_filing_change.py` |
| Independent QA | `tests/fundamentals/test_factory_independent.py` |

## Public contract

`compare_filing_metric(metric, previous, current, *, as_of) -> MetricChange`

Each side is a sequence of `ContextFact(fact, issuer_id, dimensions)`. The existing `aegis.contracts.FilingFact` carries accession, source coordinate, raw hash, fact ID, value, unit, fiscal period, revision and timestamps. The parser or snapshot resolver supplies a stable issuer ID and the resolved dimensions. An empty dimensions tuple affirms consolidated scope. `None` means unknown. The caller passes one reviewed accession vintage per side and must maintain a lookup from the fact ID to the captured source coordinate. When a filing supplies both a current and comparative period, that single accession can supply both sides.

| Metric | Selected cells per side | Returned unit |
|---|---|---|
| `gross_margin_pct` | `GrossProfit` and one reviewed net sales concept from `Revenues`, `SalesRevenueNet`, or `RevenueFromContractWithCustomerExcludingAssessedTax`. Compute 100 × gross profit / net sales for each period. | Prior/current in percent. New minus old in `percentage_points`. |
| `inventory_balance` | One period-end `InventoryNet` observation. | New minus old in USD. |
| `net_trade_receivables` | One period-end `AccountsReceivableNetCurrent` observation. The source mapping must establish the net trade receivables scope. | New minus old in USD. |

Tagged names may use the `us-gaap:` prefix. A bare alias requires the caller to establish the canonical US-GAAP mapping. Values must already be unscaled USD obtained from the cited cells. Each fact must be accepted and available at or before the timezone-aware cutoff. The two sides must represent consecutive fiscal years, the same fiscal quarter, calendar ends 350–380 days apart, and the same stable issuer. Both observations must be consolidated, continuing operations, and as-reported. No FX conversion, restatement selection or quarter reconstruction is performed.

Flows need a standalone 84–98-day quarter. Prior and current quarter lengths may differ by at most three days. Balances require an instant with no period start. Margin operands must share the filing, source digest, issuer, ticker, fiscal period and dates, and reference distinct fact IDs. Used IDs must also be distinct across the before/after comparison.

The frozen result has fields `metric, as_of, status, reason, previous, current, delta, delta_unit`. A successful observation retains issuer, fiscal year and quarter, period start/end, value, value unit, denomination and ordered source IDs. Calculations use a local 34-digit decimal context with half-even rounding. A completed comparison returns `status="compared"`. An unsupported input returns `status="abstained"` and a machine-readable reason; numeric fields and both observations remain empty. An unknown metric or timezone-naive cutoff raises `ValueError`.

## Review and acceptance

1. A margin of 32% followed one year later by 29% gives –3 percentage points. Swapping numerator and denominator input order preserves the result and source ordering.
2. A new receivables balance of $104.77 versus $102.03 gives $2.74. Shares, currency mismatches, duration-based balances, segment observations and unknown dimensions are ineligible.
3. Reject year-to-date income in a quarterly comparison. A 14-week quarter against a 13-week quarter must produce an explicit unsupported reason.
4. An amendment first available after the evidence cutoff cannot alter an earlier result. Re-evaluating against the later vintage uses its own source ID.
5. The independent reviewer should verify a real issuer's mapping, taxonomy, source locator resolution and filing-time semantics before promoting this function into the analyst workflow. Passing synthetic tests qualifies the boundary behavior only.
