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

Review state can be backed up and restored independently of the filing archive.

```bash
.venv/bin/python -m apps.review_backup backup run_data/terminal/reviews.sqlite /path/new-backup.sqlite
.venv/bin/python -m apps.review_backup verify /path/new-backup.sqlite --sha256 DIGEST
.venv/bin/python -m apps.review_backup restore /path/new-backup.sqlite /path/new-state/reviews.sqlite
```

The backend publishes typed route contracts at `/openapi.json`. The React client uses the
same local origin and the Python engine supplies all authoritative financial figures. See the
[build state](../../docs/factory/STATE.md) for qualification and pending external work.

## Browser verification

```bash
npm ci
npm run build
npx playwright install --with-deps chromium
npm run test
```

The Playwright suite creates isolated local review state. To use an installed Chromium binary,
set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to its path.
