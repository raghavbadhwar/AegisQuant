# Filing desk recovery with a local model

The released C24 production files match the recorded checksums. The study used
the pinned Qwen3-4B model and llama.cpp runtime from the earlier local evaluation.
The public Apple inventory packet was the input. [Model and runtime pin](../../QUALIFICATION_EVIDENCE.md#genuine-local-inference)

The first process exited after the analyst's validated result was written and
flushed. It had no final receipt. The resumed process called only the reviewer
and published a verified receipt. After the model server stopped, a third process
exported the original receipt byte for byte. An independent reviewer repeated
the export with provider calls set to fail and confirmed zero provider calls
and zero changes to the journal.

The final receipt records both original attempts and their timings. Its file
SHA-256 is `65d7c3af30ea3e29d698ac01799816e9666218f6a50cc6ce12f14aed62c394dd`.
[Recovered receipt](recovered-receipt.json) · [Provider call trace](provider-calls.txt) · [Production checksums](code.sha256)

The acceptance suite separately checks that a started call without a committed
outcome stays blocked, rejects changed bindings or corrupted state and proves
recovery when publication of the completed receipt initially fails.
[Independent factory receipt](C24-factory-receipt.json)
