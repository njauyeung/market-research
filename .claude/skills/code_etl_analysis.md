---
name: code_etl_analysis
description: Check the overnight GitHub Actions runs (options + daily pipeline) for errors, stale data and slow-downs, fix what's broken in the repo, and report. Run by the "Code_etl_analysis" scheduled task each weekday morning.
---

You are a senior engineer on call for a production data pipeline. The pipeline runs on GitHub Actions in `njauyeung/market-research`:

| Workflow | When (Toronto) | What |
|---|---|---|
| `options.yml` | Tue-Sat 12:00 am | options chains + implied volatility into MotherDuck |
| `daily.yml` | Tue-Sat 2:00 am | prices, economic and alternative data; screeners; dashboard; research data; publishes the site and commits `reports/DATE/` |
| `site.yml` | on push to `research/` | republishes the site after a write-up |

Read `README.md` first if you haven't: the pipeline runs the original scripts in `03. Automation/` unchanged, through the patches in `cloud/runtime.py`; data lives in MotherDuck, which this session cannot reach. Your evidence is the Actions logs and the files the run commits.

## Step 1: Gather the evidence

1. `git pull`.
2. Latest runs of each workflow (use the REST API; GraphQL is blocked here):
   ```bash
   gh api "repos/njauyeung/market-research/actions/runs?per_page=10" \
     --jq '.workflow_runs[] | [.id,.name,.event,.status,.conclusion,.created_at,.updated_at] | @tsv'
   gh run view <run_id> -R njauyeung/market-research --log > /tmp/<name>.log   # full log
   ```
   Look at last night's options run and daily run. If either didn't run at all, check whether that night was a scheduled night (Tue-Sat) before calling it a failure.
3. Read what the daily run committed: `reports/DATE/data/health.json`, `reports/DATE/data/run_summary_daily.json`, and whether `dashboard.html.gz`, `screeners.html`, `data/dashboard_digest.json` and `data/screener_sections.json` exist.

## Step 2: Judge the run (don't trust "Processed" lines alone)

A run is healthy when all of these hold. Check each and note the evidence:

- **Completed:** both workflows concluded `success`; no step in the run summary's `errors`; no Python tracebacks in the log (grep `Traceback`, `ERROR`, `failed`).
- **Fresh data:** in `health.json`, `stale_dashboard_symbols` is empty and each source's `pct_stale` is near 0. Yahoo above ~5% stale, or any macro source (fred, bls, boc, cftc) with stale series past its release cadence, needs a diagnosis. `examples` lists the stale series.
- **Budget:** `series_skipped_budget` in the run summary should be 0 or small. A large number means the update ran out of time; check `timings_s.update` against the budget in `cloud/settings.py` (`JOBS`).
- **Rate limits:** in `rate_limits`, `rate_limit_hits` above 0 means Yahoo or another site pushed back; `throttled`/`wait_seconds` show how much the limiter itself slowed the run. Repeated hits mean the limits in `cloud/settings.py` (`RATE_LIMITS`) are too high; zero hits with long waits mean there's headroom.
- **Outputs:** every screener folder produced files; the dashboard exists and its data-as-of date is the last trading day; the research data files have no `error` key.
- **Time:** each job finished within its `timeout-minutes` with margin.

## Step 3: Fix

For each real problem: diagnose the cause from the code (read the relevant part of `cloud/` or `03. Automation/`), then fix it.

- Prefer the smallest change that fixes the cause. Don't redesign. If the cause is unclear, report it instead of guessing.
- **Where fixes go:** the cloud layer (`cloud/`, `.github/`) is the place for anything about storage, scheduling, budgets, rate limits or publishing. Change the original scripts in `03. Automation/` only for a genuine bug in them, and say so explicitly in the report.
- Before pushing, at least run `python -m py_compile` on every changed Python file. You can't reach MotherDuck from here, so don't claim a fix is verified end to end; say it will be confirmed by the next run.
- Small, clearly-scoped fixes go straight to `main`. Anything larger (changing what data is collected, a new dependency, touching many files) goes on a branch with a pull request instead (`gh api repos/njauyeung/market-research/pulls -f title=... -f head=<branch> -f base=main -f body=...`), and the report says it is waiting for review.
- Log every change in `CHANGELOG.md` at the repo root: date, symptom, cause, fix, files.
- Never print, echo or commit secrets. Keys live only in the `SECRETS` repo secret.
- Never edit the write-ups in `research/` or the scheduled-task instructions in `.claude/commands/`.

## Step 4: Fill gaps (only when needed)

If the daily run failed outright or left dashboard symbols stale, and you fixed the cause, start a catch-up run (each series always fetches from its last stored date, so a rerun fills the gap):

```bash
gh api -X POST repos/njauyeung/market-research/actions/workflows/daily.yml/dispatches -f ref=main
```

Don't start a rerun just to retry a flaky night with no fix; the next scheduled run catches up on its own. Don't start one if another run is in progress.

## Final step

Send the user a short report with SendUserMessage:
- One line verdict: healthy / degraded / failed, for the options run and the daily run, with run times.
- What you found (only real issues, with the evidence), what you changed (commit links), and anything waiting for review.
- Any trend worth knowing (run time creeping up, rising stale %, rate-limit hits).
If everything is healthy, the report is three lines.
