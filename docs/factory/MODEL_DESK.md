# Model-assisted filing research

AegisQuant's filing desk turns verified archived cells and their calculated comparisons into
a point-in-time evidence packet. The analyst selects verbatim observations. A second model
call reviews their relevance against the same eligible evidence. The desk verifies the
source IDs and quotes locally before publishing findings. A separate reviewer model can be
configured. The historical and simulated portfolio paths continue to use their sealed inputs.

The receipt records the dataset classification, cutoff, evidence and request hashes,
selected model identities, reported tokens, observed latency, and the result of each stage.
It distinguishes reviewed findings, abstention and failure. An unavailable or rejected
stage produces an explicit outcome. The filing API reserves each operation before a model
request and returns its original receipt on a completed retry. An interrupted operation
with an uncertain outcome requires a new explicit request before the model can run again.

## Configure a provider

For an OpenAI-compatible model already running on loopback, configure the terminal or CLI
process. Replace `your-model-id` with the model identifier the server actually reports.

```bash
export AEGIS_DESK_PROVIDER=local
export AEGIS_DESK_BASE_URL=http://127.0.0.1:11434/v1
export AEGIS_DESK_MODEL=your-model-id
```

The NVIDIA option uses `AEGIS_DESK_PROVIDER=nvidia`, an explicit `AEGIS_DESK_MODEL`, and
`NVIDIA_API_KEY` from the environment. Its only remote endpoint is NVIDIA Integrate.
The environment must allow that destination, and the operator must authorize sending the
packet there. The desk sends the question, eligible evidence text and its timestamps, and
the candidate findings for review. It enforces request size, time, output and reported
usage bounds. Credentials stay out of receipts.

If the server reports a canonical model identifier different from its request name, set
`AEGIS_DESK_EXPECTED_MODEL` explicitly. By default the reviewer uses the selected analyst
model in a separate call. Set `AEGIS_DESK_REVIEWER_MODEL` for a distinct model on the same
provider and `AEGIS_DESK_REVIEWER_EXPECTED_MODEL` if a canonical identifier is required.

## Run a review

In the terminal, open **Filing review**, compare two captured accessions, and select
**Run model review** under the comparison. The receipt link opens the saved audit record.
Use `AEGIS_DESK_ARCHIVE_KIND=synthetic` when the terminal archive is a fixture.

The same path is available through the CLI:

```bash
.venv/bin/python -m apps.model_desk filing-packet \
  --root data/pit --previous EARLIER_ACCESSION --current LATER_ACCESSION \
  --as-of ISO_TIMESTAMP_WITH_TIMEZONE --dataset-kind archived \
  --question 'What changed in gross margin?' --out packet.json

.venv/bin/python -m apps.model_desk run --packet packet.json --out receipt.json
.venv/bin/python -m apps.model_desk verify receipt.json --packet packet.json
```

A failed model run exits with status 1 after writing its receipt. The verify command can
check receipt integrity offline. Supply the original packet to verify its exact citation
bindings as well.

## Score the workflow

```bash
.venv/bin/python -m aegis.harness.desk_evaluation --scores-only
.venv/bin/python -m aegis.harness.desk_evaluation --configured-provider
```

The first command compares a deterministic extraction baseline with a scripted
negative-control route on six synthetic cases. It requires no model credentials.
The second opts into real requests against the same frozen cases and records observed
model identities, response timings and reported token counts. Neither command promotes a
candidate. The synthetic suite is a regression check. It includes a deliberately
cherry-picked exact quote to show why citation integrity needs separate evaluation for
relevance and conflicting evidence.

See the [upstream capability comparison](HARNESS_GAPS.md) for source-pinned gaps, and
[remaining qualification](BLOCKERS.md) for real filing and independent model evidence.

Use the receipt and evidence packet to feed [the policy learning loop](DESK_LEARNING.md)
with an independently reviewed reference answer.

## Offline workspace recovery

On a local Linux host, stop the terminal and its archive writers before exporting.
Keep both stopped through capture. Supply the configured filing-only archive root.

```bash
.venv/bin/python -m apps.terminal_backup backup \
  --state run_data/terminal --archive data/pit --archive-kind archived \
  --quiesced /path/to/new-backup
.venv/bin/python -m apps.terminal_backup verify /path/to/new-backup --sha256 MANIFEST_DIGEST
.venv/bin/python -m apps.terminal_backup restore \
  /path/to/new-backup /path/to/new-workspace --sha256 MANIFEST_DIGEST
```

Use the emitted manifest digest for verification. Restore requires a fresh destination.
Point `AEGIS_TERMINAL_STATE` at the restored `state` directory and `AEGIS_PIT_ARCHIVE`
at the restored `archive` directory. Set `AEGIS_DESK_ARCHIVE_KIND` to the archive kind
used in the export. Credentials and runtime configuration are provisioned separately.

## Compact model output

Set `AEGIS_DESK_RESPONSE_MODE=selection-v1` to evaluate the compact selection
protocol with a configured analyst and reviewer. It supplies exact eligible
excerpts with short numbered aliases and grouped UTC availability times. The
application turns selected aliases into the original verified citations. The
full-quote mode remains the default. Receipts for both modes validate against
their original packets.

## OpenRouter free models

Use the Cloud secret settings to bind your OpenRouter key as `OPENROUTER_API_KEY`.
Allow `openrouter.ai` on the host and choose a named `:free` variant that supports
JSON responses. The finance-and-accounting-sorted catalog returned NVIDIA
Nemotron 3.5 Super VL first among seven verified named free text variants with
JSON and output token controls. This is the initial fallback candidate. Live
AegisQuant comparison requires a bound OpenRouter key.
[OpenRouter model catalog API](https://openrouter.ai/docs/api/api-reference/models/get-models)

```bash
unset AEGIS_DESK_BASE_URL AEGIS_DESK_EXPECTED_MODEL
export AEGIS_DESK_PROVIDER=openrouter
export AEGIS_DESK_MODEL=nvidia/nemotron-3.5-super-vl:free
export AEGIS_DESK_RESPONSE_MODE=selection-v1
```

The model endpoint receives the research question and eligible filing excerpts.
Enable it only for packets authorized for that provider. AegisQuant pins the exact
model and sends zero-price routing limits. A missing key, exhausted quota or
unavailable free route produces an explicit failure. Keep the key in the host's
secret store. [OpenRouter routing controls](https://openrouter.ai/blog/insights/model-routing/)

For a free-only run, use a workspace without separately billed provider keys.
AegisQuant checks the reported upstream cost when available and requires
verifiable zero upstream cost for explicitly reported BYOK requests.

## OpenCode free research and decision models

The operator-run Free OpenCode pair pins **DeepSeek V4.1 Flash Free** for evidence
selection and **Jev 1.13 Free** for the typed review decision. Install the official
OpenCode 1.19.6 CLI and point the runner at that executable. The DeepSeek
request uses OpenCode's own noninteractive client. Jev runs through OpenCode's
System One endpoint. Both stages receive the original research cutoff and
eligible evidence. Citation verification still runs locally.
[OpenCode model catalog](https://opencode.ai/docs/console/models/)

```bash
.venv/bin/python -m apps.opencode_desk run \
  --opencode "$(command -v opencode)" --packet packet.json --out receipt.json
.venv/bin/python -m apps.model_desk verify receipt.json --packet packet.json
```

The command starts one official DeepSeek invocation and withholds publication
unless Jev accepts and the citations verify. The OpenCode client may retry
within its bounded invocation. If OpenCode requires account authentication, bind
the existing Console key as `OPENCODE_API_KEY` in Cloud secrets and add
`--use-console-key`. Each mode pins the same free variants.

Both provider calls require evidence authorized for OpenCode. The Cloud probe
verified native Jev decisions at zero reported cost. The anonymous DeepSeek
request reached the official service and exhausted its free quota before it
produced a response. Signed-in completion and the paired live run remain to be
verified. [Native probes](evidence/opencode-free-probes/)

## OpenCode free research and decision models

The operator-run Free OpenCode pair pins **DeepSeek V4.1 Flash Free** for evidence
selection and **Jev 1.13 Free** for the typed review decision. Install the official
OpenCode 1.19.6 CLI and point the runner at that executable. The DeepSeek
request uses OpenCode's own noninteractive client. Jev runs through OpenCode's
System One endpoint. Both stages receive the original research cutoff and
eligible evidence. Citation verification still runs locally.
[OpenCode model catalog](https://opencode.ai/docs/console/models/)

```bash
.venv/bin/python -m apps.opencode_desk run \
  --opencode "$(command -v opencode)" --packet packet.json --out receipt.json
.venv/bin/python -m apps.model_desk verify receipt.json --packet packet.json
```

The command starts one official DeepSeek invocation and withholds publication
unless Jev accepts and the citations verify. The OpenCode client may retry
within its bounded invocation. If OpenCode requires account authentication, bind
the existing Console key as `OPENCODE_API_KEY` in Cloud secrets and add
`--use-console-key`. Each mode pins the same free variants.

Both provider calls require evidence authorized for OpenCode. The Cloud probe
verified native Jev decisions at zero reported cost. The anonymous DeepSeek
request reached the official service and exhausted its free quota before it
produced a response. Signed-in completion and the paired live run remain to be
verified. [Native probes](evidence/opencode-free-probes/)
