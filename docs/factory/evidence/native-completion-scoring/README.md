# C39 independent completion scoring review

The factory pinned the base to
`bb3d62a5b166b219b0b6ad47288d4c957e95fc1f`. The builder, acceptance
author and reviewer worked independently. The test author reproduced
the missing CLI and library behavior on the base. The first candidate
passed 42 acceptance cases and failed the direct library import of a
JSON-style array. The second passed all 43 acceptance cases. Independent
review then reproduced credit for a native trace with contradictory
terminal failure evidence and another trace with ambiguous fields.

The repaired candidate rejects ambiguous JSON members, explicit errors and
conflicting terminal evidence. When a native event stream is present, the
terminal completion must agree with its stored answer and usage. The
reviewer reproduced both earlier failures on the rejected bytes and
verified the repaired bytes with 78 focused checks. The two archived C38
score digests reproduced byte for byte.

Approval of a new native trace remains an external trust input. The
offline scorer checks exact trace and packet bytes, cutoff, source binding,
served identity and reconciled call telemetry. Supply the manifest digest
independently to the scoring CLI. Include malformed answers as operating
failures and retain their measurements. The capture bridge adds no
qualification points by itself.

[Factory plan](../../../../tools/software-factory/qualification/C39-native-completions.plan.json) ·
[Acceptance rejection](acceptance-rejected.json) · [First rejected bytes](acceptance-rejected.patch.gz) ·
[Review rejection](review-rejected.json) · [Second rejected bytes](review-rejected.patch.gz) ·
[Independent re-review](independent-rereview.json) · [Factory receipt](C39-factory-receipt.json) ·
[Real inference on synthetic packets](../native-free-synthetic/)
