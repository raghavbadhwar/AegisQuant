# AegisQuant software factory

The factory turns a scoped ticket into a local patch, an independent review and a test receipt. A maintainer decides whether to apply it. Run the commands below from `tools/software-factory` with Python 3.12. The factory reads the target commit from Git. Put run state and worker exchanges in fresh directories outside the checkout.

## Build in this order

1. **Capture the filing.** C03 saves the exact source by accession and hash. Duplicate notices must resolve to the same filing. An amendment must remain distinguishable from the original.
2. **Show what changed.** C05 compares gross margin, inventory and net trade receivables. Connect it to the company-research entry point. Clicking a change should open both original source cells with the correct units and periods.
3. **Correct paper fills in parallel.** C11 separates a decision from the first eligible execution price. A new order decided after a $100 close and filled at $110 earns none of the overnight rise.
4. **Give the analyst a decision screen.** C13 shows the prior assumption, filing evidence and review action. Save once, restore on restart and preserve the original forecast. Observe analysts using their existing spreadsheets as the comparison.
5. **Introduce one model at a time.** Compare retrieval with keyword search, writing with a factual template, and portfolio forecasts with the existing numerical model. Invest further when verified accuracy, analyst effort or eligible after-cost performance improves.

## Keep the feedback loop short

- **Assign one observable outcome per ticket.** Pin the source commit, evidence, editable paths and acceptance condition. Dispatch independent build, QA and public research work together. Reuse frozen research by setting the research task’s `reuse_source_ids` and `reuse_reason`. Dispatch a researcher when a decision needs fresh evidence.
- **Write the smallest useful test.** For unchanged Python behavior, set the QA task’s `existing_tests`, `owns: []` and `reuse_reason` to run named coverage and skip the authoring handoff. For new behavior, aim for a representative success and the failure most likely to hurt a user. Add a regression when it exposes a distinct bug. Protect source identity, as-of eligibility, financial arithmetic and cash reconciliation where the change touches them.
- **Verify in layers.** During Python iteration, run the ticket’s focused tests. At handoff, run static checks and the full project suite once for the candidate. For the web profile, use type and unit checks for quick feedback, then build the bundle and verify the browser journey at release.
- **Verify real loopback separately.** The isolated Python lane excludes tests marked `requires_loopback` because the verifier denies socket creation. Run `.venv/bin/python -m pytest -q -m requires_loopback` from the reviewed candidate before release. The regular GitHub suite runs those tests with the rest of the application suite.
- **Keep repairs narrow.** A failed check goes to the builder with diagnostics. QA controls its tests. A change after review requires fresh verification and approval of the revised candidate. Exhausted repairs leave evidence for a maintainer.
- **Cap concurrent work.** Start with two independent tickets. The campaign controller rejects declared path conflicts. After incorporating a prerequisite, pin the dependent ticket to the new base. Verify combined behavior before promotion.

## Run the factory

From the repository root, after the Python environment setup, run the factory tests and validate the sample ticket manifests. The controller and factory tests can be used without a model provider.

```bash
repo=$(git rev-parse --show-toplevel)
cd "$repo/tools/software-factory"
"$repo/.venv/bin/python" -m pytest -q
"$repo/.venv/bin/python" -c 'from pathlib import Path; from campaign import validate_plans; print([t.name for t in validate_plans([Path("starter.plan.json"), *sorted(Path("tickets").glob("*.plan.json"))])])'
```

The example plans target the exact application commit `0613dbcc12676264b3ea39e27762f6cf3543be7b`. A shallow checkout must include that commit before a historical replay. Give new development tickets their own reviewed base and disjoint write paths. The following commands use Bash or Zsh. A full candidate replay needs one of the two isolated verifiers below.

**Linux.** Use the project’s locked Python environment with bubblewrap, libseccomp and util-linux installed.

```bash
verify=(--backend bwrap --python "$repo/.venv/bin/python")
```

**macOS with Docker Desktop, or Linux with Docker.** Build the verifier from the pinned dependency files.

```bash
base=0613dbcc12676264b3ea39e27762f6cf3543be7b
ctx=$(mktemp -d)
git -C "$repo" show "$base:pyproject.toml" > "$ctx/pyproject.toml"
git -C "$repo" show "$base:uv.lock" > "$ctx/uv.lock"
docker build -f Dockerfile.python -t aegis-verify:pilot "$ctx"
verify=(--backend docker --image "$(docker image inspect --format='{{.Id}}' aegis-verify:pilot)")
```

- **Replay a known ticket.** This uses recorded worker submissions and real verification commands. Use a fresh state directory.

```bash
python3.12 replay_cycle.py --repo "$repo" --state /tmp/aq-replay "${verify[@]}"
```

- **Delegate fresh work.** The default exchange writes requests under `STATE/exchange/TASK/`. Workers return the request ID and a response matching that request’s schema. Rerun the same command to consume replies.

```bash
python3.12 factory.py --repo "$repo" --state /tmp/aq-work --plan starter.plan.json "${verify[@]}"
```

- **Use local AI workers.** Start `OLLAMA_NO_CLOUD=1 ollama serve` with a trusted installed coding model. Add `--provider ollama --model YOUR_LOCAL_TAG --jobs 2` to the fresh-work command. Public research receives the approved public question and evidence packet. Keep private product details out of external research.
- **Run independent tickets together.** Use `campaign.py` with `--plans starter.plan.json tickets/C03-archive.plan.json --max-tickets 2 --jobs 3 --watch`, the repo, verifier flags and a fresh state directory.
- **Resume or inspect.** Missing replies preserve the attempt. Touch `STATE/STOP` to pause. Remove it and rerun the same manifest to resume. For the starter, find the patch and receipt under `STATE/artifacts/handoff/<attempt>/`. Local model inference, Docker and Chromium need qualification on the target host. The web verifier has its own [setup instructions](web-image/README.md).

## Thesis comparison candidate

See [the acceptance record](evidence/thesis-comparison.md) and [the proposed patch](evidence/thesis-comparison.patch). The updated desk ticket incorporates the revision comparison into its existing reviewer journey.
