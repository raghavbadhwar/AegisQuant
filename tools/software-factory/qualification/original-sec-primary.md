# C29 original SEC primary documents

Pin the base to the independently verified C28 release. Add an explicit
`pit ingest-sec --original-primary` path for inline XBRL filings. The SEC
complete submission response is retained alongside its retrieval receipt.
Identity binds the accession, primary filename, form and New York acceptance
timestamp to the EDGAR submissions row. Extract the unique primary document
without changing its bytes. Preserve the full response separately, including
unrelated documents. Compare filing cells against the derived primary bytes
and verify the derivation offline after relocation.

Retain default ingestion and legacy archive reads. Reject an incompatible
capture for a previously recorded accession. A duplicate or ambiguous
primary document, mismatched SEC identity or corrupt source must fail closed.
Use a distinct bounded response budget for complete submissions large enough
to cover the observed 25,409,315-byte Caterpillar case.

The acceptance author owns a new Python acceptance file. Freeze it before
examining candidate code and run it on the base. Review the exact combined
patch and retain any rejected findings and repair evidence. Verify a real
Apple and Caterpillar comparison, duplicate ingestion and cutoff eligibility,
run the full release checks, and match push and pull request CI to the
published commit. Record publication and inference disclosure rights
separately for any real-data study.
