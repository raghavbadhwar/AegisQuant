# OpenCode free model probes

The live OpenCode model catalog identified `deepseek-v4.1-flash-free` as a chat
model and `jev-1.13-free` as a System One decision model. Both listed zero text input
and output prices. Free chat is available inside OpenCode's client. System One uses a
separate documented API.
[OpenCode model descriptions](https://opencode.ai/docs/console/models/) · [Inference API](https://opencode.ai/docs/console/api/inference/)

The official OpenCode 1.19.6 CLI reached the free DeepSeek service with no
credentials and a synthetic JSON prompt. It was rejected at the anonymous free
usage limit. It produced no final answer or completed usage or cost record.
[Sanitized native probe](deepseek-native-quota.json)

Two anonymous Jev requests completed through OpenCode's fixed System One endpoint.
The first returned a support probability of 0.94 for a simple synthetic inventory
claim. The second returned 0.32 for answer support and 0.06 for the absence of a
decisive omission when the candidate cherry-picked between conflicting figures.
Both responses identified the requested free variant and reported cost and list
cost of zero with billing source `free`. They exercise the native decision shape.
[Supported synthetic result](jev-supported.json) · [Conflicting synthetic result](jev-conflict.json)

The filing desk's Jev adapter also completed one live anonymous review of a
synthetic analyst proposal with conflicting evidence. It converted the native
typed decisions into a withholding response and preserved the free billing source,
reported zero cost, 456 input tokens and 40 output tokens. This run tested the
reviewer adapter independently. [Adapter result](jev-desk-adapter-conflict.json)
