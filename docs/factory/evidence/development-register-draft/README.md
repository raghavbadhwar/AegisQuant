# Draft development filing register

This draft inventories development accessions across six issuers recorded in
the published archive. It pairs observed reporting windows with exact
source-file hashes and cell or excerpt locators. The identities include the
NVIDIA forecast and 10-Q and the captured Tesla amendment even where the
shipped records do not establish all reporting windows.

The cohort intake check requires a complete register approved by the study
custodian. This draft is for that review. Its open-coverage list names the
published scope gaps, including Caterpillar's quarter and year-to-date
operands, the two NVIDIA filings and the scope of the Tesla amendment.
The custodian also needs to reconcile operands and releases outside the
eight selected archive artifacts.

No holdout selection, data-rights decision, labels or qualification award
resulted from this projection. The draft includes only development metadata.
[Study protocol](../../STUDY_PROTOCOL.md) · [C41 intake check](../filing-cohort-intake/)

## Reproduce the projection

From the repository root:

```bash
set -euo pipefail
bundle=docs/factory/evidence/development-register-draft
(cd "$bundle" && sha256sum -c SHA256SUMS)
scratch=$(mktemp -d)
trap 'rm -r "$scratch"' EXIT
.venv/bin/python -m aegis.harness.desk_development_register --source-root "$PWD" > "$scratch/draft.json"
.venv/bin/python - "$scratch/draft.json" "$bundle" <<'PY'
import json
from pathlib import Path
import sys

draft = json.loads(Path(sys.argv[1]).read_bytes())
archive = Path(sys.argv[2])
for key, name in (
    ("development_accessions", "development-accessions.draft.json"),
    ("development_windows", "development-windows.draft.json"),
):
    data = (json.dumps(draft[key], sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
    assert data == (archive / name).read_bytes(), name
PY
```
