# Learning from filing research runs

The filing desk adapts the Propose–Probe–Compose pattern from Harness². It learns changes
to the research policy from labeled runs and carries an approved release into the next
cycle. The model weights stay fixed. The current controls can flag conflicting monetary
amounts and attach sources containing the same exact sentence. [Harness² reference](https://github.com/google-research/harness2/blob/6868817518876de8fd170c6a8354daca273b6191/README.md)

1. **Observe.** Save the receipt, its original evidence packet and an analyst's reference.
   The evidence verifier checks both the run and the reference. The reference records the
   expected answer or abstention and any required citations.
2. **Propose and probe.** Replay the same verified model proposal with candidate controls.
   The evaluator compares each candidate with the current release. It tests general and
   context-specific rules, retaining the outcomes of losing candidates.
3. **Compose and evaluate.** Select a composition on discovery data. Holdout is then used
   once in that evaluation to score the selected policy. The gate requires an improvement
   and zero case-level regressions in both splits, with both answered and abstained cases.
   The splits use different reviewers and share no packet or eligible excerpt hashes.
4. **Approve and reuse.** An independent local operator can approve a passing report.
   For archived evidence, approval and activation replay each generation from its original
   observations. The next cycle starts from the verified policy and blocks holdouts that
   share evidence with the approved lineage.

The runner executes these comparisons offline using existing model receipts. No labels go
to the model provider. The active policy can only append exact eligible quotes to a reviewed
answer or turn it into an abstention. It cannot invent findings, revive a model rejection,
change authorization, or touch the execution path. The receipt keeps the original accepted
proposal alongside the applied policy and its release hash so later probes can replay it.
Amounts are compared for exact matching sentence contexts with a single monetary amount.
Source wording, accounting periods, units and qualifiers can limit coverage.

## Run the offline demonstration

```bash
.venv/bin/python -m aegis.harness.desk_learning_demo
```

The first generation learns a scoped warranty-provision abstention from synthetic cases.
The broad guard loses a discovery case with a clearly authoritative source. The second
generation retains the scoped rule and learns to cite a matching source omitted by the
scripted analyst. Each generation moves its own three-case holdout from two correct cases
to three. These runs establish the behavior of the loop on scripted model outputs.

## Record your runs

In **Filing review**, save the linked model receipt and evidence packet. A reference uses
the same answer schema as the receipt. For example, an analyst can label a conflict with
`{"status":"abstained","reason":"The signed filings disagree on the amount."}`. An
answered reference lists the expected verbatim finding text and its required exact
source-ID and quote pairs.

```bash
.venv/bin/python -m apps.model_desk observe \
  --packet packet.json --receipt receipt.json --reference reference.json \
  --reviewer analyst-id --out observation.json

.venv/bin/python -m apps.model_desk evolve \
  --discovery discovery/*.json --holdout holdout/*.json --out report.json
```

For archived evidence, approve against the same observations and preserve their order.

```bash
.venv/bin/python -m apps.model_desk approve \
  --report report.json --discovery discovery/*.json --holdout holdout/*.json \
  --approver independent-operator-id --out release.json
```

The synthetic demo keeps its original approval command.

```bash
.venv/bin/python -m apps.model_desk approve \
  --report report.json --approver independent-operator-id --out release.json
```

Pass `--parent /path/to/current-release.json` to evolve from the active policy. For
archived approval pass that same parent again. The release includes the observations,
approvals and parent digests for the complete lineage. Verification bounds the release
to 4 MiB and eight generations, with up to 32 observations per split. Preserve all
reports, including rejected proposals, and set aside new holdouts for subsequent work.
Group related filings and separate their dates when building splits. The CLI checks
reuse of exact packet and eligible excerpt hashes. The operator supplies reviewer IDs
and dataset classification. Authentication of the operator and verification of the
filing origin depend on the surrounding access and acquisition controls.

Set `AEGIS_DESK_POLICY_RELEASE=/absolute/path/to/release.json` in the filing desk process
to use an approved release. A synthetic release applies only to synthetic packets. To roll
back, point at the prior release or clear the variable to restore the baseline. The selected
release stays outside historical replay. An unreadable, invalid or mismatched release
returns an explicit configuration failure before model inference.

To migrate an older archived report, approve it with the original observations.
For a child report, migrate the parent first and re-run `evolve` against the verified
parent proof, then approve from that same parent and the original child observations.
Older receipt files retain their original hashes and still verify offline.

Real qualification still requires independent archived filing examples, reviewer agreement,
an explicitly configured model, and a prospective comparison with the same baseline.
