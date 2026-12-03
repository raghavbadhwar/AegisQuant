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
