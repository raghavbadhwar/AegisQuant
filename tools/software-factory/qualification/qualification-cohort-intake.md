# C41 offline filing cohort intake check

Base: 3a6f2d78dfc10bc26ba4cd5f0f9d3a5a0d46c0f9.

The study protocol excludes development issuer CIKs, SEC accessions and any
overlap of complete reporting windows before labels or model calls. Implement one
offline intake check for a custodian. The check does not select a cohort, establish
dataset rights, authenticate the people who approved it, or adjudicate content.

CLI: python -m aegis.harness.desk_cohort_intake --development FILE
--development-sha256 DIGEST --candidate FILE --candidate-sha256 DIGEST

Both files must be exact, independently pinned UTF-8 JSON bytes up to 1 MiB. The
only input format is a nonempty JSON array of rows with four fields
issuer_cik, accession, period_start, period_end. A CIK is nonzero ASCII decimal
string of 1–10 digits. Normalize leading zero padding before comparison.
An accession is a dashed SEC accession AAA...-YY-NNNNNN with exactly 10, 2 and 6
ASCII digits respectively. Do not infer issuer CIK from accession prefix. All dates
must be exact ISO YYYY-MM-DD strings. Windows are closed, so equal boundary dates
and single-day windows can overlap. Reject reversed windows. Each row represents
one comparison operand window. Allow one accession to have multiple distinct
windows for the same issuer within a file. Reject duplicate normalized rows and
intra-file accession assignments to different CIKs. Reject nonstring values,
extra fields, invalid structure and duplicate JSON members without echoing input.
Check both supplied SHA-256 strings as lowercase hex and validate file bytes
against their pins before interpreting metadata. Inputs may retain any order.

Print one canonical JSON report with exactly the following keys: development_sha256,
candidate_sha256 (exact file digests), development_windows, candidate_windows (row
counts), shared_issuers, shared_accessions (counts of distinct shared normalized
identities), candidate_windows_overlapping_development (count of candidate rows
whose closed windows intersect one or more development windows, across all issuers),
status (eligible or overlap). Preserve the distinction between counts of identities
and counts of candidate rows. No issuer, accession, date, private path or any
filing content may appear in stdout or error diagnostics. Status eligible means
only that the supplied files passed this comparison. Return 0 for eligible,
1 for overlap with the report, and 2 for invalid input, no report, generic error.
Use offline standard library or existing contract tooling, no model/host calls.
Do not add runtime dependencies or change the rubric. Efficiently handle valid
inputs near the byte limit (avoid a quadratic comparison of all window pairs).
