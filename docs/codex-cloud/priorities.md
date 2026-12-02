# AegisQuant build priorities

## Product
- **Ship one filing-to-decision workflow.** An analyst sets a company-specific threshold, opens a new filing, checks both source cells and records whether the evidence changes the thesis.
- **Start with three measures.** For US-listed industrials, compare gross margin across comparable fiscal quarters and compare inventory and net trade receivables at comparable reporting dates. Show the period, units, source and reason for any abstention.
- **Connect real filings to the desk.** Extend the existing SEC capture, quarterly comparator and thesis ledger. A new filing should open once, survive a retry, and reproduce the review from its saved evidence. Save each approved thesis revision once. Compare any two saved revisions to see new evidence even when the thesis status stays the same.
- **Keep paper performance honest.** Use the next eligible executable price, include fees and reconcile cash and holdings. A position entered at 110 after a 100 close earns none of the overnight gain. Require suitable historical market-data rights before using returns to rank models.

## Development
- **Build one user-visible change per ticket.** Give it an owner and a short acceptance example. Run independent tickets in parallel. Integrate dependent changes on a reviewed base.
- **Reuse evidence and tests.** Ask a researcher when there is an unresolved factual question. Reuse a named regression when it already covers the behavior. Add a focused case for a new behavior or a costly failure mode.
- **Keep feedback short.** Exercise the affected path during development. At Python release, run static checks and one full regression suite for the candidate. Send failures back to the owner with the diagnostic. Review the exact version that passed.
- **Protect the mistakes that matter.** Give priority to wrong units, future evidence, duplicate writes, cash mismatches and unauthorized data access. Expand testing when a change crosses these boundaries.

## Investment decisions
- **Keep the stack small.** Python 3.12 owns calculations and the FastAPI service. React and TypeScript own the analyst desk. Use SQLite and immutable source files for the pilot. Add shared infrastructure when a paying team needs it.
- **Make models earn their place.** Start with keyword search, deterministic explanations and the existing numerical forecast. Test BGE for retrieval, Qwen for cited writing, and ridge regression before LightGBM for ranking. Bind material figures to original source cells or calculations. Keep sizing and risk deterministic. Before promoting a signal, rerun the same frozen inputs at base and stressed costs.
- **Judge success by analyst behavior.** Target 25% faster verified reviews, three of five teams returning for a second filing, and two paid continuations. If the desk succeeds and signals disappoint, invest in the desk and stop expanding trading models.
