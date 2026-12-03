# TradingAgents native packet comparator

TradingAgents v1.0.1 was cloned at `121265d18d467ac717f7af99cb0d669c15d2e73c` and built from its npm lockfile with Node 24.22.3. The upstream source is Apache-2.0. The tag ships a TypeScript agent engine. The adapter imports the native engine, data router, filing tool, evidence recorder and OpenAI-compatible streaming transport without editing upstream.

`packet-runner.mjs` consumes the label-free JSON rows from C16 `packets`. Each row contains `case_id` and a `packet` with `question`, `as_of`, `dataset_kind`, and `evidence` entries (`source_id`, `available_at`, `text`, `content_hash` and optional `source_url`). It injects the eligible excerpts through a virtual `filing_section` carrier. The carrier has no SEC identity and cannot access other filings or providers. The prompt identifies the virtual transport. Excerpt eligibility uses microsecond comparison before input reaches the model. Each turn records the native clock, eligible source identities, packet hash, streaming request hashes, native events, tool records, outcome and reported token usage.

## Reproduce the offline qualification

```bash
git clone --branch v1.0.1 --single-branch --depth 1 https://github.com/TauricResearch/TradingAgents.git TradingAgents
test "$(git -C TradingAgents rev-parse HEAD)" = 121265d18d467ac717f7af99cb0d669c15d2e73c
cd TradingAgents
npm ci --ignore-scripts --no-audit --no-fund --cache ../npm-cache
npm run build
cd ..
node packet-runner.mjs scripted-smoke.packets.json smoke-stock-new.json --stock-scripted
node packet-runner.mjs scripted-smoke.packets.json smoke-narrow-new.json --scripted
node verify-scripted.mjs scripted-smoke.packets.json smoke-stock-new.json smoke-narrow-new.json
```

Both scripted native turns completed with two intercepted, in-memory streaming requests. Native evidence `e1` contained the original receivables and payables excerpts and withheld the future amended receivables. The native turn clock matched the packet cutoff. Python C16 and the adapter agreed on the canonical packet digest. Scripted responses and token measurements are fixture values.

The full stock composition exceeded its initial 16,384-token estimate before calling the model because it advertised the complete built-in tool schema catalog. The scripted stock check used 65,536 tokens. The packet-only composition uses the unchanged native `Engine`, native filing tool and native transport with a restricted tool list and prompt at 4,096 tokens. The live probe uses this restricted native composition.

## Exploratory local model run

One authorized loopback run used case `apple-q3-margin` from the same AegisQuant `user_provided` packet. AegisQuant packet digest `96f37314c4fe02275478e79a1984ad79a8970650e16b74f99a0eafa1ac2fc3ce`. The adapter received only the unlabeled packet. No API key was passed and the transport sent only JSON to the explicit local endpoint. It imposed a 15-second ceiling per streaming request and a 60-second ceiling per turn.

```bash
AEGIS_DESK_PROVIDER=local \
  AEGIS_DESK_BASE_URL=http://127.0.0.1:8992/v1 \
  AEGIS_DESK_MODEL='qwen3-4b-instruct-2507-q4_k_m@sha256:3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597' \
  node packet-runner.mjs apple-q3-margin.packets.json apple-q3-margin-new.native.json --loopback
```

The run timed out at 15,040.7 ms in the first model request. It emitted 25 text deltas, produced zero committed tool calls and no completed answer, and received no final usage event. The native engine displays zero finished usage under this condition. The preserved receipt is `apple-q3-margin.qwen.native.json`, SHA-256 `4998769269ddedccc98ae311b31d2fa6f3cbac5e9c767477b5f9aa5fe575bd64`.

The comparator keeps native outcomes and provenance artifacts. C16 currently accepts AegisQuant `DeskReceipt` transports with their own analyst and reviewer attempts, so this native receipt requires a separate external-outcome schema to enter its paired scoring. It supplies no comparative-quality conclusion or competitive ranking.

`SHA256SUMS` binds the adapters, label-free inputs and preserved native traces. Verify the files with `sha256sum -c SHA256SUMS`.
