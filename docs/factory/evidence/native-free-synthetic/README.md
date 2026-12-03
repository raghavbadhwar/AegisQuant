# TradingAgents free synthetic comparator diagnostics

TradingAgents v1.0.1 ran at upstream commit
`121265d18d467ac717f7af99cb0d669c15d2e73c` under Node 24.22.3. The
unchanged [native packet runner](../tradingagents-comparator/packet-runner.mjs)
had SHA-256
`0a0f2b31f6692e75f3a2e9ab397d6617aeef3140570bf6f8c35641438df1128a`.
The stock and restricted scripted checks each completed in two calls and
excluded the future-amendment excerpt. Live diagnostics use the restricted
filing tool and the catalog-verified Nemotron free route.

The scratch loopback relay translated the native streaming request to a
nonstreaming OpenRouter request. It applied zero-price routing, refused
nonzero billing and required the exact served model before mapping the
returned answer or tool call back into the native stream format. It
capped output at 384 tokens per provider request. The complete adapted
run is a different topology from AegisQuant's separate analyst and reviewer.

The preflight used source fixture JSON directly. Its timestamp representation
differed from the canonical exported packets, so its exact packet digests
differed. Both preflight turns failed with a relay error after one accepted
tool call and three rejected replies. The original preflight files are retained.

The canonical rerun used the exact packets and cutoff exported by the
paired scorer. All six wire responses resolved to
`nvidia/nemotron-3.5-super-vl:free` and reported USD 0. Two replies
ended at the output limit and were rejected by the relay. TradingAgents
retried and produced terminal completions on both cases.

| Case | Native time | Requests | Wire input/output tokens | Result |
|---|---:|---:|---:|---|
| Reported inventory | 6.98 s | 2 | 2,083 / 485 | The completed JSON used a flat citation and added a reason to an answered result. It fails the shared answer contract. |
| Corroborated target | 17.17 s | 4 | 4,492 / 1,177 | Two replies reached the output cap. The completed answer split sources into duplicate findings with flat citations. It fails the shared answer contract. |

For corroboration the native usage total of 2,086 input and 409 output tokens
counts only the two replies accepted by the relay. The wire receipts retain
the usage of both length-limited replies. Real scoring requires an independently
approved capture with a model identity, eligible evidence, answer mapping and
reconciled accounting for rejected calls. These diagnostics establish no real
filing or adoption award.

[Canonical captures](canonical/) · [Preflight captures](preflight/) ·
[Paired AegisQuant diagnostics](../matched-free-selection-v2/)

## Independently checked inventory receipt

The independent observer verified the canonical packet, native tool contents,
wire-request hashes, model, reported costs and usage. The bound trace retains
the original answer, both native calls and native events. It adds the exact
adapter digest and per-call wire telemetry. The C39 scorer replayed this one
case as an operating failure and retained both calls and all 2,568 tokens.
At C39 the second case was outside the completion scorer because the native
and all-attempt wire usage totals differ. C40 reconciles both sets of counts
and scores the two cases together. [C40 evidence](../native-retry-accounting/)

From the repository root, rebuild and score the verified inventory manifest.

```bash
native=docs/factory/evidence/native-free-synthetic/canonical
.venv/bin/python -m aegis.harness.desk_qualification native-completions \
  --approval "$native/inventory.capture-approval.json" \
  --trace "$native/reported-inventory.bound-trace.json" |
  cmp - "$native/inventory.manifest.json"
digest=$(awk '$2 == "inventory.manifest.json" {print $1}' "$native/SHA256SUMS")
.venv/bin/python -m aegis.harness.desk_qualification score \
  --suite "$native/inventory.suite.json" --left deterministic \
  --right "$native/inventory.manifest.json" --right-sha256 "$digest" |
  cmp - "$native/inventory.paired.json"
```

[Independent audit](canonical/independent-observation.json) ·
[Exact capture approval](canonical/inventory.capture-approval.json) ·
[Offline paired score](canonical/inventory.paired.json)
