# Verification

Application checks ran from a separate checkout of `4378c9f9cc63304831e8e44556e837d894844c8b`. The data in the
public browser and strategy scenarios are labeled synthetic or illustrative.

| Check | Command | Result |
|---|---|---|
| Locked setup | `bash scripts/codex-cloud-setup.sh` | Fresh Python 3.12 installation and both smoke cases passed. |
| Standalone and offline setup | `bash scripts/codex-cloud-smoke.sh` and `bash scripts/codex-cloud-setup.sh --offline` | Both smoke cases passed on each run. |
| Application and boundary tests | `source .venv/bin/activate && python -m pytest -q` | 299 passed, with one Python fork deprecation warning in an archive interruption test. |
| Style and format | `.venv/bin/ruff check aegis apps tests scripts/generate_demo_data.py` and `.venv/bin/ruff format --check aegis apps tests scripts/generate_demo_data.py` | Passed. |
| Types | `.venv/bin/mypy aegis apps` | Passed. |
| Terminal | In `apps/terminal`, `npm ci && npm run build && npm audit` | Type check and production build passed. npm reported zero advisories. |
| Browser journeys | In `apps/terminal`, `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium npm run test` | Three passed. Exercised approval retry, source cutoff and cited export, and mobile navigation through research, paper and experiment views. |
| Deterministic replay | Two `.venv/bin/aegis replay data/fixtures/cases/nvda_earnings_case.json --ledger <fresh SQLite path>` runs and `cmp` | Byte-identical JSON. SHA-256 `efc22bbf3ef27b889bf61d768ab8c552d3dae67940ade61c50a97e08b1993dc1`. |
| Forecast evaluation | `.venv/bin/python -m apps.forecast_evaluation --demo` | 72 aligned held-out rows across three purged folds. Receipt SHA-256 `dd5beb324568d5286d2ccaafe6e88afdc6d5e397ad57cd167fa2656ec33c699a`. |
| Execution cost evaluation | `.venv/bin/python -m apps.execution_cost_study --out <new directory>` | Base costs $236.71 on 58 fills. Doubled costs $472.62 on 59 fills, with separate SQLite fill ledgers. |
| Software factory | In `tools/software-factory`, `../../.venv/bin/python -m pytest -q` | 29 passed and six subtests passed. All four example plans validated. |

## Historical qualification

The recorded C05 filing comparison replay passed all six verification lanes under bubblewrap
on its original base `0613dbcc12676264b3ea39e27762f6cf3543be7b`. The replay tested a
recorded candidate and did not run new model inference.

## Evidence boundary

Fixture checks establish source binding, point-in-time behavior, approval idempotency, and
economic reconciliation on known inputs. SEC acquisition in this Cloud workspace and
investment performance on licensed, prospective data remain open. See [remaining work](BLOCKERS.md).

## Research workspace integration

The Vibe-Trading-inspired workspace was verified at application commit
`27b6c905dd091bf5b0bf07425270d9be86b0f614`.

- `source .venv/bin/activate && python -m pytest -q` passed 311 tests.
  The existing archive interruption test emitted one fork deprecation warning.
- `cd apps/terminal && npm run build && PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium npm run test`
  passed the production build and all four browser journeys. The workspace test submits a
  plan, runs both cost variants, inspects fills and provenance, reopens the permalink,
  exports the receipt, compares the results, and opens a dated company dossier.
- Ruff, mypy and the Cloud smoke tests passed. Two fresh CLI replay ledgers produced
  byte-identical JSON with SHA-256
  `776c1e15eab4acdaa5fa520160b16ac6d3ed998b64199bbb0bc012a6481225f8`.

The workspace acceptance cases use synthetic fixture data.

## Research workspace review and refinement

The Python integration at `c0b3ca641b6bce9d46ece0158e6776af8067151a` passed all
313 application tests, Ruff, mypy, and the Cloud smoke checks. The archive
interruption test emitted the existing Python fork deprecation warning.

The terminal checkpoint `8cc4207688beafb65d6400bbf54d1aff02073be1` passed the
production build and all five Chromium journeys. The tests included typed and prompt
run planning, saved-run settings reuse, keyboard and pointer chart interaction,
drawdown inspection, and comparison at 320 px without horizontal overflow. A run
saved before the changes reopened with its original digest.

With the same weekly fixture run, the portfolio equity canvas began at 924 px on
the old desktop view and 379 px in the revised view at 1440 × 920. On a 390 × 844
viewport, it moved from 1,410 px to 647 px and ended at 827 px.

Two fresh CLI replays at the terminal checkpoint produced byte-identical JSON with
SHA-256 `80bc8c10d7a9668e1dbab77f5341c0aef19f0a8d4d3b3ab004acdce9e248a53f`.

The expanded parallel browser workload exposed a process-wide socket guard in the
research replay endpoint. The terminal now runs the sealed replay through the existing
CLI in a child process. A regression test fails if the replay socket guard runs in the
HTTP process. The 20 focused application and boundary checks and all five Chromium
journeys passed with the isolated replay.

## Evidence desk and policy learning

Application commit `a7bfaf4605f15d55fac12490352c4adc23367834` passed 361 application
tests, all five Chromium journeys, the offline locked setup and Cloud smoke checks,
Ruff, mypy, and the production terminal build. The archive interruption test emitted
one Python fork deprecation warning. Two replays with fresh ledgers produced
byte-identical JSON with SHA-256
`68ba144428340f42d6c2e20c59d80ea80157e5b6f9c394a4ebc4b3883ecbebcc`.

- `.venv/bin/python -m aegis.harness.desk_evaluation --scores-only` tested six synthetic
  cases. The deterministic extraction baseline matched all six reference answers. The
  deliberately flawed scripted route matched three, and the quote verifier caught two
  invalid proposals. This score receipt has SHA-256
  `285eaca5e2680547cb1207e35b0ce0543b7aff6aae8495a286bb1da56f2ea938`.
- `.venv/bin/python -m aegis.harness.desk_learning_demo` ran two generations. Each went
  from two to three correct cases on its distinct three-case synthetic holdout. The second
  retained the first generation's scoped conflict control and added missing exact citations.
- A loopback HTTP test exercised both model roles through the provider adapter. It used
  scripted responses. Real model performance on independently reviewed archived filings
  remains unmeasured.

## Archived promotion release

Release `8bb97b40e4112aace88e6399d510af4aa353d210` contains the independently
reviewed C18 workspace restoration and C22 archived policy replay candidates.
The release reviewer matched the committed source and acceptance-test bytes to
their approved candidate digests. [Archived promotion factory receipt](evidence/policy-replay/C22-factory-receipt.json)

| Check | Result for the exact release |
|---|---|
| Locked setup from a fresh detached checkout using `bash scripts/codex-cloud-setup.sh --offline` | Installed from the local package cache and passed both Cloud smoke cases. |
| Isolated application verification | 448 passed under the factory's network-denied verifier. Ruff, formatting and mypy passed. |
| Real TCP loopback | Both tests passed in the separate loopback lane. |
| Workspace restoration, ledger reconciliation and archived promotion | 15 focused tests passed. Checks cover four restored state stores, a reopened terminal, model-operation retry behavior, and paper and evidence receipt reconciliation. |
| Deterministic replay | Two fresh ledgers produced byte-identical output, SHA-256 `b81192599b876136b8695233940f647a7676f1086ead4522eca83434bc726d45`. |
| Terminal | Fresh locked npm install, production build and all five Chromium journeys passed. |
| Software factory | 29 tests and six subtests passed. The C22 plan validated. |
| GitHub CI | [Branch checks](https://github.com/raghavbadhwar/AegisQuant/actions/runs/47058389721) · [Pull request checks](https://github.com/raghavbadhwar/AegisQuant/actions/runs/47058397161) |

The restoration exercise covers a quiesced single-user Linux workspace. The
promotion observations and paper scenarios use fixtures. Hosted identity,
tenant isolation and a real filing promotion remain open qualification gates.
