# Matched free-route synthetic probes

The application was pinned at
`bb3d62a5b166b219b0b6ad47288d4c957e95fc1f`. Both routes used the two
unchanged C28 packets, a 384-token analyst limit, a 32-token reviewer
limit, and the released 15-second timeouts. The paired scorer verified
all four receipts offline. The review protocols differ by provider.
The labels match the repository's original synthetic fixture annotations.

| Case | Deterministic | OpenRouter Nemotron and Gemma | OpenCode DeepSeek and Jev |
|---|---|---|---|
| Reported inventory | Exact | Exact | Analyst timeout, reviewer uncalled |
| Corroborated target | Exact | Reviewer HTTP error, answer withheld | Analyst timeout, reviewer uncalled |

On inventory, the resolved Nemotron and Gemma routes reported 207/159
and 181/5 input/output tokens, respectively, in 2.21 and 1.08 seconds.
On the corroboration case, Nemotron resolved and reported 171/222
tokens in 3.00 seconds. The Gemma stage failed after 0.36 seconds
without returning a resolved model or usage. The DeepSeek invocations
timed out after about 15.04 seconds without a resolved completion or
usage. These are the observed stage durations, including transport
work. Failed attempts earn zero accuracy and abstention credit.

The live OpenRouter catalog listed the exact named models with zero
prompt and completion prices. The released adapter uses zero-price
routing limits and verifies successful completions and reported costs.
The pinned OpenCode 1.19.6 executable SHA-256 is
`aab0a58cd7fc5a1f17495b76c08e79989d331653d8b63156aca2f6e9e36d1173`.
Its catalog identified DeepSeek V4.1 Flash Free at zero request, output
and cache pricing before inference. Prior authenticated Jev receipts
established the model identity and zero reported billing. This replay
sent no Jev request. The running Cloud task had both OpenCode bindings
and three OpenRouter bindings. No secret values are in this archive.

These fixture observations measure transport and scoring behavior.
The two cases supply no real-data quality or adoption evidence.

From the repository root, reproduce the paired reports offline.

```bash
evidence=docs/factory/evidence/matched-free-selection-v2
for provider in opencode openrouter; do
  .venv/bin/python -m aegis.harness.desk_qualification score \
    --suite "$evidence/suite.json" --left deterministic \
    --right "$evidence/$provider.manifest.json" |
    cmp - "$evidence/$provider.paired.json"
done
(cd "$evidence" && sha256sum -c SHA256SUMS)
```

[Original packets](../dec-03-recovery/) · [OpenCode reports](opencode.paired.json) ·
[OpenRouter reports](openrouter.paired.json) · [OpenRouter model catalog](https://openrouter.ai/api/v1/models)
