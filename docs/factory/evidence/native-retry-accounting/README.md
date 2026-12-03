# TradingAgents retry accounting evidence

The frozen synthetic comparison uses the existing two C39 filing packets
and the original, unmodified native answers. The corroboration trace binds
each call to the archived relay observation in request order. The two
responses marked `length` reached the 384-token output cap. The relay
rejected both before TradingAgents accepted the successful retry. All six
wire responses across the two cases resolved to the recorded free model
and reported zero cost.

| Case | Wire attempts | All wire input / output | Native-accepted input / output | Scorer outcome |
|---|---:|---:|---:|---|
| Reported inventory | 2 | 2,083 / 485 | 2,083 / 485 | Operating failure |
| Corroborated target | 4 | 4,492 / 1,177 | 2,086 / 409 | Operating failure |

The scorer keeps the native terminal accounting as captured, reconciles
it with the calls the relay accepted, and reports the cost of all wire
attempts in token and latency terms. Both archived answers failed the
shared citation schema. The deterministic baseline answered both cases
with the required evidence. This diagnostic adds no qualification points.

[Original wire observations and native output](../native-free-synthetic/canonical/) ·
[Frozen suite](../matched-free-selection-v2/suite.json) ·
[Capture approval](capture-approval.json) · [Paired score](paired.json)

From the repository root:

```bash
set -o pipefail
c40=docs/factory/evidence/native-retry-accounting
.venv/bin/python -m aegis.harness.desk_qualification native-completions \
  --approval "$c40/capture-approval.json" \
  --trace docs/factory/evidence/native-free-synthetic/canonical/reported-inventory.bound-trace.json \
  --trace "$c40/corroborated-target.bound-trace.json" |
  cmp - "$c40/manifest.json"
digest=$(awk '$2 == "manifest.json" {print $1}' "$c40/SHA256SUMS")
.venv/bin/python -m aegis.harness.desk_qualification score \
  --suite docs/factory/evidence/matched-free-selection-v2/suite.json \
  --left deterministic --right "$c40/manifest.json" --right-sha256 "$digest" |
  cmp - "$c40/paired.json"
(cd "$c40" && sha256sum -c SHA256SUMS)
```
