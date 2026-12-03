# C18 — Offline terminal workspace recovery

## Outcome

Export, verify, and restore the current single-user terminal workspace and its referenced filing archive on a local Linux filesystem. A fresh terminal must reopen prior results without network or provider access. Preserve the original source and create a fresh destination. Hosted identity, tenant isolation, TLS, provider credentials, restart of intermediate model stages, and backup of unrelated PIT research datasets are outside this ticket.

Pin the campaign plan to the latest reviewed integration commit after the current C15/C16 candidates finish. The contract has no implementation dependency on their behavior and does not start another active ticket.

## Builder and independent QA

- Builder owns new `apps/terminal_backup.py` (public CLI) and `apps/workspace_backup.py` (bundle operations and typed receipt). These are the two builder-owned paths. Reuse the existing paper-run row decoder and desk receipt verifier from these files. Existing HTTP behavior and modules are part of the baseline. The existing `aegis/fundamentals/review_backup.py` shows how to snapshot and verify reviews, and the filing source resolver at `aegis/pit_data/filing_review.py` establishes the archive hash/name/retrieval receipt linkage.
- Independent QA owns only new `tests/acceptance/test_terminal_backup.py`. Tests exercise the CLI or the defined functions, SQLite and public `create_app`, and the existing synthetic filing capture helper. Use app and source bytes from the pinned candidate. Do not move or rewrite baseline tests.
- Public CLI is `python -m apps.terminal_backup backup --state STATE --archive PIT --archive-kind {archived,synthetic} --quiesced DEST`, `python -m apps.terminal_backup verify BUNDLE [--sha256 DIGEST]`, and `python -m apps.terminal_backup restore BUNDLE DEST [--sha256 DIGEST]`. A successful command emits one UTF-8 JSON receipt containing `schema_version`, `manifest_sha256`, `file_count`, and `total_bytes`. Contract failures return nonzero without printing stored filing excerpts, questions, notes, or credential values. No command starts the terminal or calls a provider.

## Consistency and content

`backup` is a quiesced operation. The caller stops terminal and upstream archive writers before capture and keeps them stopped until it finishes. The affirmative `--quiesced` flag records this precondition; separate SQLite snapshots do not constitute a coordinated online checkpoint. Use each present database’s SQLite online backup API from a read-only source connection, preserving committed WAL frames if a source uses WAL. Produce closed, standalone database files in DELETE journal mode. Do not copy `-wal`, `-shm` or `-journal` files into the bundle or checkpoint the source. Missing databases are valid uninitialized state and must be recorded as absent, not created or silently treated as a successful snapshot.

Bundle and restored workspace roots have this layout:

```text
manifest.json
state/reviews.sqlite
state/watchlist.sqlite
state/paper-runs.sqlite
state/filing-desk.sqlite
archive/normalized/artifact_ledger.jsonl
archive/raw/<first-two-digest-chars>/<digest>.<html|txt>
archive/raw/<first-two-digest-chars>/<digest>.filing-<accession>.<retrieval-hash-prefix>.json
```

Include the `state` and `archive` roots even if empty. State files and the filing ledger may be absent. Do not recurse through the source state directory or whole raw store. For an existing filing ledger, retain its original bytes and every indexed SEC filing. For each row, derive the body and relevant retrieval receipt paths under the configured archive from its SHA-256, verified filename and SEC accession. Use the same SEC issuer/accession, official source URL, body bytes/hash/size and matching receipt checks as the filing source reader. Preserve all matching valid retrieval receipts for the filing. A missing body, missing matching receipt, inconsistent identity or non-filing entry in this terminal-only archive format fails export or verification. Date-only or otherwise unsupported filing comparisons may still be archived if the source capture itself validates. Retain original `raw_path`, `raw_uri`, dates, hashes and IDs in source records. Their absolute path strings are provenance, not filesystem access instructions. Ignore unindexed raw responses, runtime lock files and unrelated source files. Never include environment configuration, provider credentials, other arbitrary state files, or records with unexpected credential-bearing response headers.

## Inventory and verification

`manifest.json` has exactly `schema_version: "aegis-terminal-workspace-v1"`, `archive_kind: "archived" | "synthetic"`, `absent: [...]`, and `files: [{path, size, sha256}, ...]`. `absent` contains the allowed state or ledger paths not initialized. Sort `absent` and `files` by POSIX path, with unique paths. Use the repository’s canonical JSON encoding with one trailing newline, no current time or absolute source path in the manifest. `manifest_sha256` is SHA-256 of the exact manifest bytes, including that newline. `file_count` and `total_bytes` cover the payload files only. Use streaming binary hashes. A supplied expected digest must match the raw manifest before processing its entries. The manifest hash identifies the captured bytes; two independently generated SQLite snapshots need not have identical physical bytes.

- Validate both manifest structure and an independent directory walk. Reject unexpected entries, missing or duplicate files, absolute or parent-traversing names, symlinks in payload components, special files, body hash/name mismatches, and inconsistent absence markers. Resolve only the known manifest-relative layout. Do not follow a stored absolute path or interpret archive names as shell arguments. Copy and hash in chunks. Use explicit bounds of 2 MiB manifest size, 4,096 payload files, 256 MiB per file and 2 GiB total payload; reject over-budget declared data before copying and enforce the same bounds on actual bytes.
- Validate standalone SQLite snapshots without initializing schemas or writing to the bundle. Check SQLite integrity, foreign keys and known schema objects. Reuse `verify_review_backup` for review chains and approvals. Validate watchlist ticker uniqueness and shape. Decode and verify every saved paper run ID and result binding. Revalidate each desk receipt together with its stored evidence packet, and match database keys to verified receipt hashes. Verify desk operation IDs and command hashes. Every completed operation must reference a verified receipt; pending `NULL` references are valid and must remain unchanged. Where a snapshot claims a receipt but no matching state exists, fail closed.
- Archive detection and byte/receipt verification happen in the staged copy during backup and restore. A verified archived packet may refer to evidence retained in its own desk receipt even if the current filing archive has been extended; no model rerun or recomputation of historical desk receipts is required. The backup binds the actual archived payload, the existing SQLite receipts and their original hashes.

## Atomic publication

Stage in a fresh private sibling directory under the existing destination parent, on the destination filesystem. Directories are owner-only and database/output files are private. Require a fresh final path, including rejection of existing empty directories and symlinks. Fully copy, hash, and verify the stage, then synchronize files and the relevant directory entries. Publish the whole directory with a no-replace atomic rename on Linux and synchronize the parent. If the filesystem cannot provide no-replace publication, fail without replacing the target. A failed pre-publication operation must leave the source and any existing destination intact, and must not leave a usable partially restored destination. Restore verifies the bytes in its private copy, rather than trusting a pre-copy check of the input bundle. Restore publishes `DEST/state` and `DEST/archive`; pass these to `create_app` with the recorded `archive_kind`.

## Required acceptance

1. Create one local workspace with two synthetic SEC captures, a watchlist row, a corrected or second thesis approval, a saved deterministic paper run, and a verified model review using a stub provider. Also add a legitimately reserved pending model operation without a receipt. Export, verify against the reported manifest digest, and move the original roots aside. Restore to a different directory. The original roots are unavailable during verification of the restored application.
2. Against a fresh restored ASGI app with provider access made observable and forbidden, check the exact watchlist, corrected approval and original receipt hash, filing cutoff behavior and source-cell export, paper receipt hash, desk receipt/evidence hash and status, and the completed operation retry returning the same receipt. The same pending operation must return its existing 409 and make no provider call. The restored data retain the synthetic archive classification.
3. Independently exercise absence and safety. A committed review written while the source database uses WAL must survive its SQLite snapshot. Missing optional stores remain absent. A modified bundle file or manifest, a missing referenced source blob or receipt, a path/symlink outside the permitted layout, and an existing restore destination must each fail without publishing incomplete data or overwriting anything. Exercise at least one tamper case whose filesystem manifest was rehashed, proving semantic lineage or receipt validation does more than trust the inventory hashes.
