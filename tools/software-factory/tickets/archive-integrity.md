# C03 · Preserve each SEC artifact once

The pilot source writer in `aegis/pit_data/builder.py` reads a JSONL ledger, skips previously seen IDs and appends new rows. Preserve its public CLI and artifact format. Route the existing ingestion entry points through a safe append implementation. Normal readers must never see half a JSON line.

On the local POSIX filesystem, serialize concurrent updates, reject a reused artifact ID with conflicting immutable content, coalesce equal entries within a batch and across retries, and retain every distinct artifact. Use an atomic, durable replacement or documented equivalent. The lock must survive replacement of the data file. Preserve previous data on rejection or mid-operation failure. Do not make the current ticker map eligible as a historical universe. Limit this ticket to the artifact ledger and explicitly document the boundary of the guarantee across other files.

QA owns new tests. Cover two competing writers with a barrier, duplicate IDs in one batch, mismatched payload, malformed historical line and process termination before publication. Run existing point-in-time tests and full checks. The reviewer should challenge both the conflict policy and durability claims. Any unresolved cross-file atomicity must appear in the handoff.
