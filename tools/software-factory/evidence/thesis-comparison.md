# Thesis revision comparison

Candidate for review against AegisQuant main commit `0613dbcc12676264b3ea39e27762f6cf3543be7b`. The original Python implementation adds no runtime dependency. Compare two saved versions of a ticker as of an explicit cutoff.

```sh
aegis research compare-thesis CMPD --ledger /path/to/sealed.sqlite --old-version 1 --new-version 2 --as-of 2025-01-02T14:00:00Z
```

Supply a consistent, closed, standalone SQLite backup. The command opens it in immutable read-only mode, rejects adjacent journal and WAL files, validates the requested ledger prefix, and returns both versioned records with their evidence IDs. It also detects a change in how evidence is attached to claims or checkpoints. The example requires the patch to be applied to a local checkout and a snapshot populated for the selected ticker.

The existing research CLI returns a dossier. Connect the analyst’s approved save action to the ledger before shipping this in the desk. The server will need an authorized read on a consistent snapshot. Only the original filing/evidence service can resolve these identifiers to a particular source cell. Saved status does not identify a human approver. The proposed report and cost-study changes remain design work.

## Verification

The two added CLI tests and the complete local AegisQuant suite passed (255 total). Ruff, strict mypy and patch application checks passed. The installed console entry successfully compared a synthetic two-version snapshot. GitHub and deployments remained read-only. This receipt applies to the stand-alone patch against the listed base. Test a combined candidate again if other patches are applied.

Upstream comparison, numeric evidence and cost replay were checked separately at Vibe-Trading release v0.1.20, commit `7ee39fc034287a390dc6e5da4b6095f779660f2b`. The simulator cost test used 35 synthetic bars and an offline provider. The product-level numeric check in AegisQuant is a proposal. Upstream runs that diagnostic offline.
