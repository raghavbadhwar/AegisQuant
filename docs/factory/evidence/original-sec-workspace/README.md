# Original SEC source receipts through workspace restore

C30 binds the normalized filing comparison request, the two archived source
identities and the frozen model packet to the recoverable terminal journal.
The source tool runs offline. The complete submissions, derived primaries and
the exact already pinned receipts travel with the workspace. Verification
replays the deterministic filing projection and reopens only the model stage
that the saved journal requires. Existing legacy receipts remain readable.

An initial independent review rejected receipt and packet GETs that accepted
an original-backed published result after the restored source had been
damaged. The independently resealed acceptance reproduced five bypasses
covering the parent submission, primary filing, source and derivation receipts,
and packet. The first repair validated the publication marker and linked
original journal. A second review found that canonical downgrade of both
database envelopes could still bypass GET, although POST rejected the changed
association. The second repair validates the journal of every linked
operation and checks the publication's original-operation set. Recoverable
legacy journals validate against their existing associations.

| Rejected patch | Uncompressed SHA-256 |
|---|---|
| [Initial candidate](C30-rejected-initial.patch.gz) | `2f627f917c9ffdbd23f75b59696f4b7a93cffcfb66d5431cd9b9abda1caaf5e2` |
| [First repair](C30-rejected-intermediate.patch.gz) | `685555d98a73ffc87a55f13820272cb4cdcdad5da27ccc7fbf9e7ea93b059b6f` |

The existing controlled policy edit and approval workflow remains the
source of candidate promotion and rollback evidence.
[Policy workflow](../../DESK_LEARNING.md) · [Factory contract](../../../../tools/software-factory/qualification/original-sec-workspace.md)

The exact reviewed patch passed a real Chromium workflow backed by the original
Apple filing pair and the 29-file workspace. The review used a local scripted
analyst and reviewer. The restored operation reused the original source-tool
receipt, filing packet, CSV and reviewed result byte for byte. It made zero
additional model calls. A fresh paper run matched the restored run and all
17 fills followed their decisions. No filing data was sent to a hosted
model during this exercise.
[Browser restore](browser-restore.json) · [Deterministic tool receipt](source-tool-receipt.json) · [Independent review](C30-review.json)
