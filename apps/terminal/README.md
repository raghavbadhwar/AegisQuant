# AegisQuant Research Terminal

Run from a repository checkout with Node.js 22.12+ or 24 and the locked Python 3.12 environment.

```bash
bash scripts/codex-cloud-setup.sh
(cd apps/terminal && npm ci && npm run build)
.venv/bin/python -m apps.terminal_api
```

Open `http://127.0.0.1:8765`. The terminal serves a single-user local workspace. It stores
the review and watchlist databases in `run_data/terminal`, or in the directory configured
by `AEGIS_TERMINAL_STATE`. Reviewer names are recorded as self-reported text.
Authenticated multi-user access requires an identity and authorization layer.

- Open **Company research**, choose **CMPD**, and approve an illustrative filing vintage.
  Choose the second vintage and run research, approve it, and compare revisions.
  Statement values link to source IDs. Export the Markdown dossier from the header.
- Open **Filing review** to compare two captured SEC accessions at an explicit cutoff, inspect
  exact source cells and export CSV. The terminal reads `data/pit` by default. Set
  `AEGIS_PIT_ARCHIVE` to an existing local PIT archive. See the [PIT dataset guide](../../docs/PIT_DATASET.md)
  for SEC access and acquisition.
- Open **Strategy lab**, **Paper portfolio**, and **Experiments** to run the frozen study,
  backtest and forecast workflows. Input fixtures are illustrative. The terminal runs without
  model or broker credentials. Run the shared research replay to inspect the audit, and compare
  paper execution at base and doubled costs from Experiments.

## Research workspace

The workspace adapts the prompt, plan, run detail, and strategy comparison workflow from
[Vibe-Trading v0.1.20](https://github.com/HKUDS/Vibe-Trading/tree/7ee39fc034287a390dc6e5da4b6095f779660f2b).
Choose symbols, dates, cadence, and costs in **Backtest settings**, then prepare the plan
and confirm the paper run. **Use a prompt** opens the original workflow for a backtest or a
dated company dossier. Both paths use the same deterministic planner and saved receipts.

```text
Research CMPD as of 2025-07-01
Backtest AAPL, MSFT from 2024-01-01 to 2024-03-31 weekly
Backtest AAPL, MSFT from 2024-01-01 to 2024-03-31 weekly with doubled costs
```

The backtest command accepts AAPL, AMZN, GOOGL, MSFT, and NVDA, with daily, weekly, or
monthly rebalancing. Dates must fall inside the synthetic fixture period and cover at most
93 calendar days for daily runs or 366 for weekly and monthly runs. The strategy and risk
limits come from AegisQuant's demo fund. The optional cost suffix doubles both simulated
commission and slippage.

Runs persist in `paper-runs.sqlite` under the terminal state directory. Search saved runs
by symbol, date, or run ID. Open one to inspect portfolio and benchmark equity and drawdown,
execution timestamps, and data and code hashes. **Use run settings** loads the saved
parameters into the form so you can prepare a follow-up run.
The run's permalink restores its detail view. Export the complete receipt as JSON or the
fill log as CSV. A comparison shows metric differences and an equity overlay when the
frozen dataset, benchmark, decision dates, and engine settings are aligned. If the
settings differ beyond the tested costs, the comparison shows the separate results and
explains why it withheld the differences.

Review state can be backed up and restored independently of the filing archive.

```bash
.venv/bin/python -m apps.review_backup backup run_data/terminal/reviews.sqlite /path/new-backup.sqlite
.venv/bin/python -m apps.review_backup verify /path/new-backup.sqlite --sha256 DIGEST
.venv/bin/python -m apps.review_backup restore /path/new-backup.sqlite /path/new-state/reviews.sqlite
```

The backend publishes typed route contracts at `/openapi.json`. The React client uses the
same local origin and the Python engine supplies all authoritative financial figures. See the
[build state](../../docs/factory/STATE.md) for qualification and pending external work.

## Recover a filing desk operation

API clients starting a review can send `resumable: true` and a unique
`operation_id` with `POST /v1/filings/desk`. After an interruption, resend
the same command and ID. The terminal returns a completed receipt or resumes
at the next stage with the frozen evidence and matching model configuration.
If it cannot determine the outcome of a previous call, it returns HTTP 409.
This option is available through the API.

Stop the terminal and archive writers before creating a workspace backup. The
bundle includes local filing data, state and resumable desk journals. Use the
manifest digest printed by the backup in both verification and restore, then
point `AEGIS_TERMINAL_STATE` and `AEGIS_PIT_ARCHIVE` at the restored
`state` and `archive` directories.

```bash
.venv/bin/python -m apps.terminal_backup backup /path/new-bundle \
  --state run_data/terminal --archive data/pit --archive-kind archived --quiesced
.venv/bin/python -m apps.terminal_backup verify /path/new-bundle --sha256 DIGEST
.venv/bin/python -m apps.terminal_backup restore /path/new-bundle /path/new-workspace --sha256 DIGEST
```

## Browser verification

```bash
npm ci
npm run build
npx playwright install --with-deps chromium
npm run test
```

The Playwright suite creates isolated local review state. To use an installed Chromium binary,
set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to its path.
