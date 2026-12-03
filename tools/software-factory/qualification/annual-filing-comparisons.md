# Follow-up annual filing comparison

The live Tesla FY2023 and FY2024 original 10-K pair was eligible at the
FY2024 cutoff. The comparison returned `fiscal_quarter_unavailable`
because EDGAR correctly labels both documents `FY`. Keep that result as an
observable limitation of the published same-quarter comparison.

A subsequent ticket should support annual-to-annual comparisons using the
exact fiscal year window, normalized unit and consolidated scope. Keep annual
duration and single-quarter duration distinct, including for Q4 and non-calendar
issuers. Preserve point-in-time eligibility, exact source cells, existing
quarterly outputs and explicit reasons for missing or incomparable values.
Before broader form/sector credit, independently audit values and omissions
across annual and quarterly originals, keeping these development issuers out
of the primary blinded model holdout.

Version new deterministic filing projections. Reopen C30 source-tool
receipts with their original quarterly-only projection so that an existing
annual request's archived abstention and journal remain valid. A fresh
operation can run the new annual comparison on the same source pair.
