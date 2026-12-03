# Browser recovery and December 3 qualification evidence

C28 preserves the question, operation ID and request mode before submission.
Reopen the same accession pair and cutoff in the original browser tab after
reload. Resume a pending review explicitly. A known receipt opens by hash.
Choosing **Start another review** prepares a fresh operation for a separate
submission. Preexisting drafts retain their legacy mode. Independent acceptance
reproduced three regressions on the base and all eight browser journeys passed
on the reviewed candidate. [Factory receipt](C28-receipt.json)

## First-party SEC capture

Official SEC hosts returned HTTP 200. The terminal acquisition recorded three
accessions with SHA-256, filed and accepted timestamps and content-addressed
bytes. The Apple rendered HTML responses included a delivery script. Both
complete submissions yielded the exact original primary document bytes inside
the `<DOCUMENT>` block with type `10-Q`. Take the bytes between `<XBRL>\n` and
`</XBRL>` within that block, preserving the final newline. These independently
fetched bytes match both prior mirror hashes.

| Apple accession | Complete-submission SHA-256 | Primary document bytes | Primary document SHA-256 | Accepted (UTC) |
|---|---|---:|---|---|
| 0000320193-24-000081 | `3108532de6f2bc3afe18dcc0825ce226a9aea9d0b6d40a89be10e6a0687f2aff` | 889136 | `85113c39b6f1cbeea1cde2848d3c8e3beb5e0b86de06ac593011a7780c880026` | 2024-08-01 22:03:34 |
| 0000320193-25-000073 | `83a65bbe8d3ab67e4f35769cbb56c46eb0b557c2b0890b940b2d76e59548ad87` | 888048 | `ec86034c4029ea892d587f95cf5c9c2e3a08228929fbabf269dec3c1cb26d768` | 2025-08-01 10:00:42 |

With a contact-bearing SEC user agent, use the complete submission links below
and run `sha256sum` before extracting. The current CLI compilation packet cites
the rendered response hashes `7147a0ec9b28b728d2ab8ddd18ddce4eedaedce6d43c0a78330ae7ebf0dcdcf4`
and `5d1b565dbacbb8ac0568707429f6f0408f603f9ca994449f93076caadd9c15cc`. Its
comparison reports margin up approximately 0.233551 percentage points and
inventory down $240 million at the conservative August 2, 2025 UTC cutoff.
The Caterpillar rendered response for accession `0000018230-25-000040` had
SHA-256 `320b03bb6e1e1ddb4a465eb916ff9bf91a83b0cf4c95191f5ae1acc6af2f6465`.
An independent XML audit verified consolidated USD cell IDs for sales, gross
profit and inventory respectively. The 2024 IDs are `f-62`, `f-78`, and
`f-178`. The 2025 IDs are `f-59`, `f-75`, and `f-175`. The audit matched
XBRL context dates, units and scale to the packet and independently recalculated
both changes. The next data ticket should attach the original primary document to the
operational packet and preserve the complete submission and delivered response
as distinct artifacts. This is development evidence on excluded issuers.

[2024 SEC complete submission](https://www.sec.gov/Archives/edgar/data/320193/000032019324000081/0000320193-24-000081.txt) · [2025 SEC complete submission](https://www.sec.gov/Archives/edgar/data/320193/000032019325000073/0000320193-25-000073.txt) · [Rendered-response packet](apple-official.json)

## Free provider probes

The task had both OpenCode and both OpenRouter bindings. Verified the published
free model names before calling. OpenRouter catalog listed the named Nemotron and
Gemma variants at zero prompt and completion price. OpenCode documented Jev's
free System One route and the pinned CLI catalog reported zero DeepSeek pricing.
The OpenCode 1.19.6 executable SHA-256 was
`aab0a58cd7fc5a1f17495b76c08e79989d331653d8b63156aca2f6e9e36d1173`.

On the same two synthetic packets, the full DeepSeek/Jev route had two DeepSeek
timeouts and the full Nemotron/Gemma route had two analyst budget failures.
Neither reached its reviewer. The separate decision probes supply identical
scripted analyst proposals to each reviewer. See the archived receipt for each
attempt's elapsed time, tokens, status, failure and resolved identity as
available. Operating failures receive no accuracy or abstention credit. The
two cases exercise transport and typed output only. The real holdout, native
comparator run and prospective evaluation remain open.

[OpenCode catalog](https://opencode.ai/docs/console/models/) · [OpenRouter catalog](https://openrouter.ai/api/v1/models)

### Follow-up under the existing release

An independent audit recovered Caterpillar's two original primaries from
the official complete submissions by accession. Both rendered responses
again add one 106-byte delivery script. Inventory increased from $17.082B
to $18.595B, a $1.513B change, with consolidated source cells `f-170` and
`f-166`. Gross margin and net trade receivables reported `missing_input`.
Caterpillar does not expose a matching consolidated gross-profit cell for
these periods. The comparison does not infer it from a cost-of-revenue cell.
The packet one microsecond before the cutoff had zero source cells.

| CAT accession | Complete submission SHA-256 | Original primary SHA-256 | SEC acceptance UTC |
|---|---|---|---|
| 0000018230-24-000045 | `d54fa9feab97e9dd206048946244d9b953469968896a8cbcb5c1ac157c206bbf` | `5a8babfd741e48d9054ee68ededa40afafddf1b719ac63037d682a7b3263e8e1` | 2024-08-07 14:40:25 |
| 0000018230-25-000040 | `690b54e751d8b7dcfc468d3eff61f063db64504b8222a5b0c73ff2122b6a7bc7` | `f71781dd1b7ab75e3efed279076774f1b4a5d787a81cdf2b63ff983570e858b6` | 2025-08-06 13:35:30 |

[2024 complete submission](https://www.sec.gov/Archives/edgar/data/18230/000001823024000045/0000018230-24-000045.txt) · [2025 complete submission](https://www.sec.gov/Archives/edgar/data/18230/000001823025000040/0000018230-25-000040.txt)

The deterministic baseline matched both synthetic reference answers. The
end-to-end free routes received zero matches. With the existing full-quote
budget, Nemotron returned a verified free-model response for the inventory
case, using 280 input and 494 output tokens. Gemma then returned an HTTP
error. Nemotron timed out on the other case. This isolated a route failure
after a successful analyst completion without producing a publishable
reviewed answer. The small fixture probes are descriptive and supply no
holdout qualification or accuracy interval.
[Paired scores](synthetic-matched-scores.json) · [Inventory full-quote receipt](reported-inventory.openrouter-full.json) · [Capex full-quote receipt](corroborated-target.openrouter-full.json)

A later decision-role diagnostic confirmed the same named Gemma free variant
and its zero prompt and completion pricing in the live catalog. Both
authorized bindings returned HTTP 429 on the same synthetic inventory
proposal. The attempts never produced a resolved model completion. No
paid fallback route was used.
[First attempt](gemma-http-1.json) · [Second attempt](gemma-http-2.json)
