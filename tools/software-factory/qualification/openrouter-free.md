# C20 — OpenRouter free research provider

Add an explicitly selected OpenRouter option to the existing live-research-only model
transport. Use the official OpenRouter chat completion endpoint and configurable signed-in
operator credential. The mode is for named free models. The user's preferred setup does
not authorize paid fallback or automatic model substitution.

- Select with `AEGIS_DESK_PROVIDER=openrouter`, `AEGIS_DESK_MODEL=owner/model:free`,
  and `OPENROUTER_API_KEY` from the environment. An explicitly named free variant is
  required. Reject automatic routers, paid slugs, unknown expected variants, arbitrary
  base URLs and unconfigured credentials before connecting. Fix the origin to
  `https://openrouter.ai/api/v1/chat/completions`. Network egress stays operator-managed.
- Use OpenRouter's provider preferences to set a zero prompt, completion and per-request
  price ceiling, disable fallback, and require the parameters used by the desk. Keep a
  single model and request, no tools, no redirects, and existing output and timeout limits.
  Preserve exact returned model identity. Reject a response with a nonzero provider cost
  or a missing/invalid cost field. Parse the trusted usage summary without logging reason
  traces, prompts, or credentials.
- Keep missing credentials, unsupported JSON modes, rate limits, denied egress and bad
  provider reports explicit in the existing failure receipt path. Maintain existing local
  and NVIDIA behavior. Both analyst and separately configured reviewer must resolve from
  the operator's OpenRouter configuration. No fallback to another configuration.

Independent tests must capture the exact request and price constraints via the injected
mock transport, confirm explicit authentication and unchanged source eligibility, and
exercise paid/auto model rejection, missing credential, wrong model, nonzero/absent cost,
HTTP failure, and historical or replay socket denial. Live verification requires an
approved host grant and an operator-supplied key. Never create credentials in CI.
