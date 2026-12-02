# AegisQuant on Codex Cloud

Start from the checkout containing this file. This branch includes the Python thesis comparison, the product plan, and the software factory. The immediate product goal is to let an analyst approve a filing review, reopen it and see which evidence changed.

## Prepare the environment

1. Select this repository and the branch containing this handoff. In a reusable Cloud environment, set the install command below. It installs Python 3.12 project dependencies from `uv.lock`, including the research lab, dashboard and terminal extras, then runs two existing fixture tests.
2. During installation, allow access to package sources and the public Git dependency pinned in the lockfile. The setup needs no model, market-data subscription, or broker credentials.
3. For a prepared checkout, use the smoke command to check readiness. After a change to the lockfile or Python requirements, run setup again. An offline sync works when the environment already has the required artifacts.

```bash
bash scripts/codex-cloud-setup.sh
# On a prepared checkout
bash scripts/codex-cloud-smoke.sh
```

The root [engineering rules](../../AGENTS.md) govern implementation. The existing [CI workflow](../../.github/workflows/ci.yml) defines application release checks. [Cloud environment configuration](https://learn.chatgpt.com/docs/environments/cloud-environments)

## First implementation task

**Connect analyst approval to a durable thesis revision.** The company-research CLI generates a dossier. The existing ledger can append versions, and this branch adds a read-only comparison for two versions in a closed, standalone SQLite backup. A researcher still needs an explicit save action before those capabilities form one workflow.

- Trace `research company`, the thesis it produces, and `ThesisLedger.append`. Keep research that only renders a dossier read-only.
- Extend the existing entry point or its review service with an explicit approval action. Persist the approved thesis, reviewer context and stable operation ID. A repeated submission after a lost response returns the original revision. Conflicting content under the same operation ID must be distinguishable.
- Use the existing ledger and source IDs. Preserve the forecast and as-of cutoff. Keep the immutable-snapshot comparison on closed backups. An active server needs an authorized and transactionally consistent read.
- The acceptance example uses two filings for one issuer. Approve the first, then approve the second with the same thesis status and a changed filing. Simulate a lost save response and retry. Reopen the history and verify exactly two revisions, the added and removed evidence, and rejection of a comparison before the second filing became eligible. Surface source IDs until the filing service can resolve them to real cells.
- Deliver the change as a reviewable PR with the exact revision and verification commands. Leave the next ticket ready if an external prerequisite, such as licensed data or observed pilot demand, needs an owner.

## How to delegate

Use a builder for the save path and a verifier for the retry and cutoff scenario. Give them disjoint files. Start a research task only for an unresolved question. Return a failed check to the responsible worker with the observed failure. After two unsuccessful repairs, preserve the evidence and report the blocker. Run focused checks during iteration and the existing release checks once on the integrated version. Human review controls merges and strategy promotion.

The [software factory](../../tools/software-factory/README.md) supplies runnable campaign and replay entry points, sample tickets and verification receipts. Its historical packets are pinned to the original commit. Use a newly pinned ticket for new work on this branch. A full factory replay needs its documented isolation backend. Codex can build and test the application directly on a Cloud host without nested Docker or bubblewrap. Report which verification path actually ran.

## Planning documents

- [Product priorities](priorities.md)
- [Build backlog, dependencies and acceptance checks](backlog.md)
- [Component architecture, languages and model decisions](components.md)
- [Open-source research and reuse decisions](research.md)
- [Source and test record for the thesis comparison](../../tools/software-factory/evidence/thesis-comparison.md)

The starter comparison and factory qualification receipts describe completed local checks on their recorded revisions. Pilot demand, live data rights, and the optional model and cost experiments require their own evidence.
