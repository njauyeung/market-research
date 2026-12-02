# market-research: notes for Claude sessions

Nathan Auyeung's research pipeline. GitHub Actions runs it nightly, the data lives in MotherDuck, and the results are published at https://njauyeung.github.io/market-research/. `README.md` explains the architecture.

## Scheduled tasks (each runs in a fresh session with this repo)

| Task | Instructions | Writes |
|---|---|---|
| Code_etl_analysis | `.claude/skills/code_etl_analysis.md` | fixes in `cloud/` (and `CHANGELOG.md`) |
| Research_dashboard | `.claude/commands/research_dashboard.md` | `research/commentary/YYYY-MM-DD.md` |
| Research_screeners | `.claude/commands/research_screeners.md` | `research/screeners/YYYY-MM-DD.md` |

Their inputs are what the nightly run commits to `reports/YYYY-MM-DD/` (the dashboard, screener CSVs, and `data/*.json`). This session can't reach MotherDuck, so never try to pull data yourself; if the inputs are missing, report it.

## Rules

- Never fabricate a figure, catalyst or source. Every external claim in a write-up is cited.
- Write-ups are public: they end with "This is research, not investment advice."
- Never print or commit secrets (`.env` is gitignored; the keys live in the `SECRETS` repo secret).
- `03. Automation/` holds the original scripts, run unchanged through `cloud/runtime.py`. Change them only for a real bug, and say so.
- Commit as the user; pull with `--rebase` before pushing, since the nightly job also pushes to `main`.
