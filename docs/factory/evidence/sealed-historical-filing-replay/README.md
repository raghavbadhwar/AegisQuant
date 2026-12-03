# Sealed historical filing replay

The frozen four-case suite ran against application commit
`38163b8597ff8a4235b4af9def750d5c9f0ec1a4`. It validated original Apple,
Caterpillar, Tesla and Coca-Cola financial results and absence reasons.
An independent reviewer reread all 22 cited cells from the original byte
ranges. The check included each exact source URL anchor, accession, raw
hash, consolidated context, unit, signed scale and period dates.

Each of the four cases exposed zero source cells one microsecond before
the current filing cutoff. The original archive and a relocated copy
produced identical output. Both independent runs observed a denied socket
creation under the software factory's Bubblewrap and seccomp isolation.

| Artifact | SHA-256 |
|---|---|
| Frozen suite | `672dd3f7161f9d2fa5cb165795e039e5f34a1b62606314a11a99d19a2aef8896` |
| Archive ledger | `f7d0a5faa7006c6d30f704ed7af43827e9573beca51aca6f35c5014f4de67e5d` |
| Original and relocated result | `d6c83718bd8ff29d312610c8f48857e67f9520004053a24849acf7051b25ced4` |

Run from the locked virtual environment. Supply an exact checkout of the
application commit and the corresponding captured filing archive. The
runner reads the repository revision, checks for local code changes and
isolates the comparison process. Its JSON is written to standard output.

```bash
python run_isolated.py.txt /path/to/AegisQuant /path/to/captured/pit cases.json replay.py.txt
```

To reconstruct the archive, use the exact included ledger. Retrieve
complete submissions by the official URLs in the published source receipts
using authorized SEC access. Verify each retrieval against its recorded
SHA-256. Select the original primary byte range from
`original_primary_start` through the exclusive `original_primary_end`
and verify it against the corresponding ledger row. Copy the unchanged
source and derivation receipts to the content-addressed archive paths.
The published canonical receipts and ledger identify those paths by
accession and hash. The Cloud qualification archive retains the raw bodies.

[Replay input](cases.json) · [Ledger](artifact-ledger.jsonl) ·
[Result](original.json) · [Independent review](C32-review.json) ·
[Original SEC receipts](../original-sec-primary/receipts/) ·
[Annual receipts](../annual-filing-comparisons/receipts/)

This receipt measures deterministic financial statements and source
eligibility. The separate release test verifies simulated paper replay.
Prospective outcome and model accuracy studies require their own evidence.
