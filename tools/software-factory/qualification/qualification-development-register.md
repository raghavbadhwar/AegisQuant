# C42 published development register draft

Base: a93da55625083dbd3a52790751be2bc250e9b670. This offline tooling ticket
projects publicly archived development metadata. Do not collect primary
holdout cases, claim completeness or rights, contact outside parties, or
change runtime/scoring behavior. The custodian will establish complete
operands and future study boundaries before approving any register.

Implement `python -m aegis.harness.desk_development_register --source-root PATH`
with PATH pointing to the checkout root that contains the published evidence.
It reads exactly the eight repo-relative paths below and prints one deterministic
JSON object whose only keys are `development_windows` and `development_accessions`
containing the two projections. It does not write files or make remote calls.
The generated review artifacts are stored beside the frozen protocol.
Reject missing or internally inconsistent input with exit status 2 and no
partial output. Print one concise error explanation.
Sort rows consistently by numeric issuer CIK, accession, period start and period end
as applicable. Normalize CIK to decimal string without padding. Preserve
dashed accessions without assuming the first 10 digits identify the issuer.

- development-windows.draft.json. Use the existing C41 intake row shape:
  issuer_cik, accession, period_start, period_end. Build the unique known
  windows from these five exact inputs under docs/factory/evidence:
  original-sec-primary/AAPL-cutoff.json, material-omission-audit/caterpillar-corrected-comparison.json,
  annual-filing-comparisons/KO-cutoff.json, annual-filing-comparisons/TSLA-cutoff.json,
  material-omission-audit/solesence-correction.json. Use source_cells when
  present. For the AAPL packet derive duration dates from "from … through …"
  and instant dates from "at …" before the XBRL concept marker, on source
  excerpts carrying exact SEC accession and source URL. Instant contexts
  use the same date twice. Do not derive windows from the filed_at, accepted_at
  or available_at timestamps, filename alone, or inferred dates from durations.
- development-accessions.draft.json. Use root keys status="draft_unapproved",
  source_sha256 (map of repo-relative paths to exact raw SHA-256 for all 8
  inputs), accessions (array), window_provenance (array), and open_coverage
  (array). Derive the identity inventory from
  original-sec-primary/artifact-ledger.jsonl,
  annual-filing-comparisons/annual-ledger.jsonl,
  reviewer-scope-probe/filing-map.json, and the five window sources just
  listed. Use CIK from the ledger metadata or SEC source URL. Include both
  NVIDIA filings, Tesla's captured amendment and both Solésence vintages.
  Each accession entry has issuer_cik, accession and form and at least one
  locator (source path and JSON pointer; for a JSONL line use 1-based line
  before the JSON pointer). Form for the Solésence vintages comes from the
  correction receipt. Each unique window gets at least one locator with source
  path and JSON pointer to a supporting archived cell/excerpt. The window
  provenance entry includes the four row fields plus locators. Require
  all window identities in the identity inventory. Reject any identity with
  contradictory form or CIK instead of silently picking one.
- open_coverage records the accession(s) and known gaps for the CAT H1/Q2
  scope diagnostic, both NVIDIA filings' forecast/realized quarters, Tesla
  amendment scope, and any further gaps meriting notice. Keep gaps separate
  from observed window rows. The study still needs all of the development
  archive, rights attestations, and independent custodian review. There is
  no candidate cohort or point award in this ticket.
