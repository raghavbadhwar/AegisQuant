# Terminal filing review recovery

The initial C26 candidate passed its sealed restart tests and failed independent
semantic integrity checks. A rehashed journal could preserve an analyst quote
absent from the frozen packet. A separately rehashed completed journal could
also publish an approval contrary to its saved reviewer response. The repair
reconstructs request hashes and replays the saved reply protocol offline before
verifying the workspace or publishing a final receipt.
[Initial independent finding](C26-initial-review.json) · [Acceptance contract](../../../../tools/software-factory/qualification/terminal-desk-recovery.md)

Independent re-review passed 52 scoped tests. The repair refused both original
inconsistencies, preserved compact and full-quote outcomes, and reproduced an
existing C24 CLI receipt without a provider call or journal write. The factory
approved exact candidate `5a9afe19b53a36e027e66c81861bab88d4f120a16aa7a049390d8fdd1558ed00`.
It passed 483 isolated application tests, Ruff, formatting and mypy.
[Exact factory receipt](C26-factory-receipt.json)

## Live local recovery trial

The repaired candidate ran with pinned Qwen3-4B-Instruct-2507 through a local
llama.cpp server and a synthetic filing archive. The first process exited
immediately after writing a real completed analyst outcome. Offline backup,
verification and restore returned the same nine-file manifest receipt. The
restored terminal called the reviewer once. That call timed out at the
configured 15-second deadline and produced an explicit failed receipt. After
the model server stopped and the model configuration was removed, the same
terminal request returned the original failed receipt byte for byte.
[Pinned candidate, model, manifest and call trace](live-recovery-study.json)

This trial verifies recovery of a committed analyst output and durable
reporting of a reviewer timeout. The input is synthetic. The separately
sealed scripted tests cover successful reviewer publication.
[Frozen packet](live-synthetic-packet.json) · [Exact model receipt](live-failed-receipt.json)

Verify the published receipt from the repository root:

```bash
evidence=docs/factory/evidence/terminal-desk-recovery
.venv/bin/python -m apps.model_desk verify "$evidence/live-failed-receipt.json" \
  --packet "$evidence/live-synthetic-packet.json"
```
