# C21 — OpenCode free analyst and Jev decision reviewer

Add one operator-invoked filing desk command for the exact pair:
`opencode/deepseek-v4.1-flash-free` for evidence selection and
`jev-1.13-free` for the typed review decision. OpenCode restricts free chat to
its own client. Run the analyst through the installed official OpenCode CLI with
no plugins or tools, in an isolated temporary workspace and short deadline.
Do not issue a direct free chat request or mimic client identity. Use the
documented OpenCode Console System One endpoint for the reviewer. The live
free Jev variant responded without authorization. The default pair uses
anonymous paths. An explicit `--use-console-key` can use the operator's
`OPENCODE_API_KEY` for both official OpenCode paths. AegisQuant makes one
invocation per role. The native client may retry the same free model within
that invocation and its enforced wall-clock deadline. No paid route or model
substitution.

## Runtime and provenance

- CLI `python -m apps.opencode_desk run --opencode /path/to/opencode --packet PACKET --out RECEIPT`.
  The operator explicitly selects the command, the trusted executable and the evidence packet.
  Use `run_desk` and the selection-v1 catalog and source verification path, including
  cutoff filtering, exact retained quotes and separate reviewer authority. Verify and
  exclusively write a durable desk receipt with the existing format. Report unconfigured
  prerequisites before any model action. Research only. Preserve existing CLI/API defaults.
- Analyst invocation uses official `opencode --pure run --format json` with the exact free
  model, native permissions denying all tools, no external plugin/project config injection,
  independent XDG paths, no ambient credential inheritance and a finite subprocess time/output
  envelope. Use no shell for invocation. Capture only the final answer and native safe
  model/usage/zero-cost information when documented and observed. Reject tool events,
  unsafe or unrecognized outputs, missing or paid completion evidence, model substitution
  and malformed selection JSON. Never save model working text or a secret. In either authentication mode, bind the exact free model, keep the
  official provider restriction, and prevent ancillary paid calls including title generation.
- Jev gets the same eligible packet context and proposed aliases through a fixed HTTPS
  System One request. Pin the documented free model slug. Ask typed support and decisive
  counterevidence questions. Combine returned probabilities with an explicit documented
  decision rule and withhold on missing, ambiguous or malformed decisions. Validate agreed
  model identity, finite usage and numeric zero cost or fail. For free variant response name,
  permit only the advertised canonical Jev 1.13 model and exact request slug. Use no
  authorization header on the default path. The explicit key mode forwards only the
  operator's OpenCode key to the official OpenCode client and Jev endpoint. Keep fixed
  host, no redirects, no tool access, finite
  request, response and time budgets. Surface key, permission and quota errors safely.
- Record the real requested/returned identities, timing and reported token fields without
  inferring missing usage. Preserve historical receipt bytes and prove model abstention,
  review rejection and technical failure as separate outcomes.

Independent acceptance checks native event fixture parsing, strict free routes, separate
roles, cutoff, unchanged exact receipts, mixed billing/token rejection, absence of local
tool effects, and Jev accept/withhold. Any actual provider inference during development
uses only a public or synthetic packet and the official client/API. Developer and cloud
credentials are never created or exposed by tests.
