# C25 — Capture first-party CBO quarterly forecast vintages

Add `python -m apps.cbo_vintages capture --lake PATH` to capture a fixed authorized
source and `python -m apps.cbo_vintages query --lake PATH --as-of ISO_TIMESTAMP
--quarter YYYYqN` to query the archive offline. Reuse the existing HTTPS source,
raw receipt and point-in-time ledger boundaries. This ticket supplies research
inputs for US macro forecasts.

- Pin the original US-CBO/cbo-data commit `4b38d1b60ed63dc937d62613dd442278690a2ca1`,
  three exact quarterly CSV paths and their SHA-256 digests. Use the official
  `raw.githubusercontent.com/US-CBO/cbo-data` URLs, keyless fixed HTTPS without
  redirects. Retain original bytes and raw retrieval receipts as PIT artifacts.
  Reject hash mismatches before publishing a complete batch. Preserve immutable
  retry identity and check archive bytes before trusting an existing capture.
- Record the source dates of the January 2025, September 2025 and February 2026
  report vintages separately. The three pinned CSV files appeared in the CBO
  repository at its published May 27, 2026 launch. Use May 28 at 04:00 UTC as
  the conservative earliest full-file availability, separate from retrieval time.
  A vintage month, report date or observation quarter cannot backdate this file.
- Return only eligible projected rows for the requested quarter, with the exact
  decimal value, series ID, unit, vintage, availability, raw digest and CSV line
  reference. Limit the projection to `real_gdp_pct_change` (annualized quarter
  change), `unemployment_rate`, and `treasury_note_rate_10yr`. Preserve all
  eligible vintages so their different forecasts can be compared. Reject invalid
  clocks, mismatched source receipts, duplicate selected cells and corrupt raw bytes.
- Leave portfolio execution and forecast labels alone. Independently exercise
  retry, cutoff at the exact boundary, projected versus actual rows, raw lineage,
  corruption and bad inputs. Use synthetic bodies only inside the isolated tests.
