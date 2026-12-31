# Changelog

## 2026-12-31

**Symptom.** The `energy` step took 1,787 s in daily run 52909170162. On Dec 19-29 it took 53-94 s, and on Dec 30 it took 1,006 s. The timing split added yesterday shows where the time went: `{'eia': 1785.8, 'jodi': 0.0, 'sync': 0.9}`, so all of it was the EIA pull. The `eia` limiter counted 70 requests, where every earlier night (Dec 23-30) counted 53, one per series. So 17 requests were retried. All 53 series still loaded (93,949 rows, 0 errors), and the run finished in 80.8 min.

**Cause.** EIA's API (`api.eia.gov/v2/seriesid/`) has been slow since Dec 30: slow responses on Dec 30, then timeouts or 5xx errors with retries tonight. No code touching the EIA pull has changed since Dec 16. `_eia_get` retries silently, so the log can't show which error it was. It allows up to 4 attempts per series with a 60 s timeout and a back-off between attempts, and the pull had no time cap. If the API went fully unresponsive, the step could run for about 4 hours, which would push the daily job past its 300-min `timeout-minutes` before the screeners, dashboard and publish.

**Fix.** In `cloud/energy.py`:
- Every failed EIA attempt is now logged with its series and error (`[energy] eia <route>: attempt N failed: Timeout` or `HTTP 5xx: ...`, with keys scrubbed and flushed). The summary line and `energy.eia` in `run_summary_daily.json` now carry a `retries` count.
- The EIA pull has a 45-min budget (`EIA_BUDGET_MIN`). Series it doesn't reach keep their stored data and registry entries, are counted in `energy.eia.skipped_budget`, and are tried again the next run.

Checked offline with a simulation (fake EIA responses, 2 timeouts: 53/53 series, 2 retries logged; budget 0: all 53 skipped, none marked as errors). To be confirmed by the next run.

Files: `cloud/energy.py`.

## 2026-12-30

**Symptom.** In daily run 52687417934 the `energy` step took 1,006.5 s, against 53-94 s on every night from Dec 19 to Dec 29. There were no errors, and the run still finished in 77.9 min (well within budget). The step covers three things: EIA, JODI (refreshed tonight by the 6-day gate) and `store.sync()`, which also pushes the update step's changes to MotherDuck (`economic: replaced 4,240 series (1,291,652 rows)`). The Actions log is buffered, so every one of those lines is stamped 08:10:45 and the log can't show which part was slow. On Dec 23, the last JODI refresh, the step took 72 s.

**Cause.** Unknown. It was either a slow JODI download (4-6 requests, each with a 180 s timeout) or a slow MotherDuck sync. I haven't guessed at a fix.

**Change (observability only).** `cloud/energy.py` `run()` now times EIA, JODI and the sync separately. It stores the times as `energy.seconds` in `run_summary_daily.json` and prints them with `flush=True`. If the next run is slow too, this shows where the time goes.

**Also seen, not fixed:** all 12 `usas_awards_*` series fail every night with `422 Client Error: Unprocessable Entity` from `api.usaspending.gov/api/v2/search/spending_by_award/` (`USASpendingData.get_awards`, `03. Automation/a1_backtest_data.py`). They have been 100% stale since 2026-05-01/02. The 422 response body isn't logged, and this session can reach neither the API nor its contract, so the rejected field is unknown. A likely suspect is a change to the request schema (for example `subawards` or one of the `fields`), but that is unconfirmed.

Files: `cloud/energy.py`.

## 2026-12-16

**Symptom 1: dashboard and screeners one session behind, unflagged.** Daily run 49727193408 succeeded, but `reports/2026-12-16/` is built from the Dec 14 close: `dashboard_digest.json` `as_of_file` is 2026-12-14 (same as Dec 15), and the gainers/losers CSVs are identical to Dec 15's. In the log, SPY, QQQ, AAPL, MSFT and most listed names show `No new data` in the main pass (07:08 UTC) and again in the low-concurrency recheck (`6656 series flagged suspiciously stale`, 07:34 UTC; normally about 1,000). Only 905 Yahoo series got new bars, against about 6,500 on other nights. `health.json` still showed `stale_dashboard_symbols: []`.

**Cause.** On Yahoo's side, as far as the evidence goes: its history (chart) endpoint had no Dec 15 daily bars at 2-2:30 am ET, while its quote endpoint did. The quote test at 08:16 UTC matched only 1,682 quotes to a stored bar of the same session, against about 6,900 on Dec 12 and Dec 15, so most quotes were already dated Dec 15. No code, package or schedule change between Dec 15 and Dec 16 touches the price update. The health check missed it because its daily rule only flags a series after 5 days.

**Fix.** `cloud/research_data.py` `health()`: a dashboard symbol whose stored bars end before the session in tonight's Yahoo quote (`quote_snapshots`, written by the `quote_test` step just before) is now added to `stale_dashboard_symbols` as e.g. `SPY (2026-12-14; quote has 2026-12-15)`, so the commentary opens with a Data note. Only past sessions count, and any error leaves the list as before. The missing bars themselves fill on the next run (each fetch starts from the stored date). Checked with an in-memory simulation; to be confirmed by the next run.

**Symptom 2: the `energy` table grows by about 93,000 rows a night.** `[db] copied energy` went 376,736 → 470,100 → 563,464 → 656,732 over the Dec 12-16 runs, and `[energy] eia` reports 93,841 rows every night, although it should re-pull only the last 8 weeks.

**Cause.** The `/v2/seriesid/` route ignores `start` and returns each series' full history. `update_eia` deleted only the last 8 weeks before inserting it, so every older row was added again each night. The digest and seasonal charts were not visibly affected (they take the last value per date), but the table and the energy sync kept growing.

**Fix.** `cloud/energy.py` `update_eia`: when the pull reaches back before the revision window, the series is replaced outright. This also removes the duplicates already stored, on the next run. If the API ever honors `start`, the 8-week replacement works as before. Checked with an in-memory simulation (3 runs of a full-history pull: 1,200 rows, 1,200 distinct dates). To be confirmed by the next run: `[db] copied energy` should show about 95,000 rows the night after.

Files: `cloud/research_data.py`, `cloud/energy.py`.

## 2026-12-15

**Symptom.** Every options run ends with the same tickers logging `Error or empty snapshot — 'option_type'` and saving nothing: CHTR, CLBK, FOXA, KMB, PMCB, REAX, RGEN, RIG, SMSI in runs 49471709077 (Dec 15) and 48936671811 (Dec 12), plus INVZ in an earlier run. These are optionable names (KMB, CHTR, FOXA, RIG), so their options snapshots and IV screener inputs go stale. Each one is also retried three times over its full chain.

**Cause.** Bug in the original script: `YahooAPI.get_options_chain` (`03. Automation/a1_backtest_data.py`). When one expiration returns no calls and no puts, `_normalize` returns two empty, column-less frames, and `sort_values(['option_type', 'strike'])` on their concat raises `KeyError('option_type')`. `load_options_chain` loops over every expiry, so a single empty expiry throws away the whole ticker. Reproduced locally: `pd.concat([DataFrame(), DataFrame()]).sort_values(['option_type','strike'])` raises `KeyError: 'option_type'`.

**Fix.** Empty frames are dropped before the concat; an expiry with no contracts now returns an empty frame and is skipped like any other empty expiry. This is a three-line change to the original script, since the fault is in its own logic. To be confirmed by the next options run (the 9 tickers should log `Snapshot saved`).

Files: `03. Automation/a1_backtest_data.py`.

## 2026-12-13

**Symptom.** In `reports/2026-12-12/` the gold, silver, platinum, palladium, copper, WTI, Brent, RBOB, heating oil, natural gas and cotton tiles are identical to the Dec 11 report (WTI 78.87 ▼3.04 in both, against an actual Dec 11 settle of 77.20). Daily run 48936715886 logged `No new data - Data Loaded from Existing` for `CL=F`, `BZ=F`, `GC=F`, `SI=F`, `HG=F`, `NG=F`, `RB=F`, `HO=F` and `CT=F`. Coffee, cocoa, orange juice, cattle, lumber and aluminum updated normally. No error was raised, and `health.json` showed nothing stale.

**Cause.** These futures trade overnight, from about 6 pm ET the evening before. The Dec 11 run (about 2 am ET) saved Yahoo's Dec 11 bar, which held only a few hours of overnight trading. `update_series` re-fetches a 5-day overlap, but it saves the overlapping rows only when the fetch also brings a later date. On Saturday there was no later session, so the final Dec 11 bar was thrown away and the overnight one stayed. On other weekdays the next run did replace yesterday's bar, but the newest futures value on each dashboard was always a 2 am overnight price, not a settlement. Products that hadn't opened by 2 am (coffee, cocoa, OJ, livestock) never got a partial bar, which is why they were fine. Moving the schedule can't fix it: these markets are closed only from about 5 to 6 pm ET.

**Fix.** Patch in `cloud/runtime.py` (the original scripts are unchanged):
- `DataLoader.load_symbol`: for futures (`=F`, `.NYM`, `.CMX`, `.CBT`, `.CME`, `.NYB`), drop bars whose session is still trading: any bar dated after today (ET), and today's bar before 6 pm ET. A 2 am run now shows the previous day's settlement, correctly dated.
- `DataUpdateManager.update_series`: for continuous futures (`=F`), start the fetch one day before the last stored bar, so that bar is always replaced by the fresh copy, even when no later session exists. This also repairs the Dec 11 bars already stored, on the next run. Dated contracts are left out so an expired contract still gets marked empty and retired.

Checked with a simulation that runs the real `update_series` against fake Yahoo responses: unpatched, it reproduces the frozen 78.87. Patched, the Friday run stores through Dec 10, the Saturday run stores the 77.20 settle, and a stored 78.87 bar is replaced on the next run without losing later sessions. Stocks are unaffected.

Files: `cloud/runtime.py`.

## 2026-12-10

**Symptom.** No `reports/2026-12-10/`. GitHub fired a Dec 9 daily schedule about 17 hours late, at 7:23 pm Toronto (run 48439248300). It ran (data through the Dec 9 close, healthy: 50 min, 0 skipped, 0 rate-limit hits), but it was filed as `reports/2026-12-09/`, overwriting the morning report the Dec 9 write-ups were based on. Tonight's 00:31 kick-off dispatch then skipped with "a run already started tonight" (run 48480250757), so no report exists for today. The morning write-ups would also stop, since `research/commentary/2026-12-09.md` already exists. And the IV screeners in that run used the Dec 8 options snapshot, because tonight's options run came after it.

**Cause.** `toronto_guard.sh` let automatic starts run from 6 pm. An evening start gets that day's date, and it counts as "tonight's run" for the next 10 hours.

**Fix.** Automatic starts (schedules, `if_missing` dispatches) now run only between midnight and 9 am Toronto. All triggers (12:17 am options, 12:31 am kick-off, 2:43/4:43 am daily) are inside that window. Plain manual runs are unaffected. Started a catch-up run with `steps=screeners,dashboard,research_data` to build `reports/2026-12-10/` from the Dec 9 close and tonight's options snapshot. No price update was needed: the 7:23 pm run already stored the Dec 9 close.

Files: `.github/scripts/toronto_guard.sh`.

## 2026-12-09

**Symptom.** Daily run 48236719110 ended `failure` and `reports/2026-12-09/` on main holds only an empty `screeners.html` (no dashboard, no screener CSVs, no `data/`), so the morning write-ups have no inputs. The pipeline step itself succeeded on attempt 2 (62.7 min, 0 series skipped for budget, 0 rate-limit hits, all steps ok) and the site deployed; only the commit failed.

**Cause.** Attempt 1 of both nightly runs (05:31 UTC) failed in about a minute with `_duckdb.Error: Your MotherDuck trial has ended`. The daily job's `always()` publish/commit steps still archived an empty `reports/2026-12-09/` and pushed it (commit 0ee6852). After access was restored, attempt 2 (06:22 UTC) produced full outputs, but its commit hit an add/add conflict on `reports/2026-12-09/screeners.html` and `reports/manifest.json`. The retry loop didn't abort the half-done rebase, so all five retries failed and the outputs were lost with the runner.

**Fix.**
- `cloud/publish.py` `archive()`: a run that produced no dashboard, no screener CSVs and no research data no longer creates `reports/<date>/`.
- `.github/workflows/daily.yml` commit step: rebase with `-X theirs` so a later run's files for the same date win over an earlier run's, and `git rebase --abort` between retries.
- Started a catch-up run with `steps=screeners,dashboard,research_data` (the database update already completed in attempt 2) to regenerate and commit today's report.

Files: `cloud/publish.py`, `.github/workflows/daily.yml`.

## 2026-12-08

**Symptom.** First nightly run with the `energy` step (daily run 47995005910): JODI loaded 39 series but every one ends at 2025-12, so `health.json` shows jodi 100% stale and the dashboard's Black Sea / North Sea tiles are almost a year old. The log shows no error.

**Cause.** JODI publishes the current, still-updating year under a different file name (`annual-csv/primary/primaryyear2026.csv`, `secondary/secondaryyear2026.csv`; earlier years are `{year}.csv`, per https://www.jodidata.org/oil/database/data-downloads.aspx). `cloud/energy.py` asked for `.../2026.csv`, got a 404 and skipped it silently. And because the registry was stamped refreshed, the 6-day refresh gate would have kept the next pull off until Dec 14.

**Fix.** `cloud/energy.py`:
- `_jodi_frame` falls back to `{kind}year{year}.csv` when `{year}.csv` is a 404.
- A 404 under both names for a past year is now recorded as a file error, not skipped silently.
- `_jodi_due` also re-downloads while the newest stored month is older than 130 days (the health check's `monthly_lagged` threshold), so tonight's run picks up 2026.

To be confirmed by the next run: jodi `pct_stale` should fall to 0 and `energy_digest.json` `releases.jodi.latest_month` should be about 2026-09/10.

Files: `cloud/energy.py`.

## 2026-12-06

**Energy section on the dashboard.** `cloud/energy_dashboard.py` (new) runs right after the `dashboard` step. It builds an Energy section from the `energy` table and inserts it before Screener highlights, with a nav entry. It uses `a0_dashboard.py`'s own helpers (`kpi_tile`, `subsection_html`, `featured_chart_html`) loaded as a library, so the script itself is unchanged. The section has five subsections:
- Crude: commercial, Cushing, Gulf Coast, SPR, utilization, days of supply.
- Gasoline: total, RBOB, demand, days of supply.
- Distillate: total, ULSD, East Coast, demand.
- Natural gas: Lower 48, South Central salt, East, Midwest.
- Black Sea / North Sea: JODI tiles.

Five seasonal charts (this year and last year vs the prior 5-year range and average, by week of year) cover commercial crude, Cushing, gasoline, distillate and Lower 48 gas. Tiles are green on a draw or stronger demand. `dashboard_digest.py` now reads the `energy` section; the commentary covers it only in release weeks. `site_assets/bk.js` gives band lines a legend from their own name ("2021-2025 range") instead of always "±1/2/3σ bands".

Files: `cloud/energy_dashboard.py` (new), `cloud/run.py`, `.claude/tools/dashboard_digest.py`, `cloud/site_assets/bk.js`, `.claude/commands/research_dashboard.md`.

**Energy inventories (new).** The daily job has a new step, `energy` (`cloud/energy.py`), that runs right after `update`:
- **EIA API v2, weekly (53 series).** From the Weekly Petroleum Status Report: crude (US commercial, Cushing, SPR, PADDs 1-5), refinery runs, utilization, production, imports and exports. Gasoline: total, RBOB blending components, finished, PADDs, product supplied. Distillate: total, ULSD (15 ppm and under), the higher-sulfur grades, PADDs, product supplied, exports. Also jet fuel, propane, residual fuel and days of supply. From the Weekly Natural Gas Storage Report: Lower 48, the five regions, and South Central salt vs non-salt. Needs `EIA_API_KEYS` in `.env` / the `SECRETS` secret. Each run re-pulls the last 8 weeks, so EIA's revisions replace the first print. The first run pulls history from 2004.
- **JODI, monthly.** Closing stocks of crude, gasoline and gasoil/diesel for the Black Sea / Caspian countries (RU, KZ, AZ, TR, RO, BG, UA, GE) and the North Sea / ARA countries (NL, BE, DE, FR, IT, GB, NO). No key. Downloaded at most once every 6 days.
- Both are stored in a new `energy` table (series_id, date, value, source). Each series has a registry row (sources `eia` and `jodi`) carrying `new_period_seen`, the run date its latest period first appeared.
- `research_data` also writes `energy_digest.json`. Per series it has the latest value, the weekly change, year ago, and the 5-year average and range for the same week; a `releases` block flags whether each report is new this run.
- `.claude/commands/research_dashboard.md`: the commentary gets an Energy inventories section in release weeks.

Files: `cloud/energy.py` (new), `cloud/settings.py` (dataset, `eia`/`jodi` rate limits, daily step), `cloud/run.py`, `cloud/research_data.py`, `cloud/audit.py`, `.env.example`, `.github/workflows/daily.yml` (steps hint), `.claude/commands/research_dashboard.md`, `README.md`.

## 2026-12-05

**Site.** The landing hero's caustics background is replaced by Kokonut UI's Background Paths ("Calm by default", MIT, from njauyeung/ui-ux-library), ported to plain JS: `cloud/site_assets/paths.js` (new), `site.css` (neutral hero colours, masked line layer), `publish.py` (hero markup). `caustics.js` removed.

**Symptom.** On Dec 4 GitHub fired the schedules about 9 hours late (options at 9:01 am, daily backups at 10:21 am and 11:25 am Toronto). The 11:25 am daily run went ahead and stored half-day Dec 4 bars, and `reports/2026-12-04` is a mid-session snapshot.

**Cause.** The guard only checked for an earlier run in the last 10 hours, not the time of day.

**Fix.** `toronto_guard.sh`: automatic starts (schedules, `if_missing` dispatches) run only between 6 pm and 9 am Toronto. Plain manual runs are unaffected. The half-day bars are rewritten by the next nightly run (7-day overlap).

Files: `.github/scripts/toronto_guard.sh`.

## 2026-12-04

**Symptoms.**
- Daily run 47269639069 failed in "Archive today's outputs and build the site": `restyle._extras` raised `AttributeError: 'NoneType' object has no attribute 'get_text'`. The Pages step still uploaded and deployed the half-built `site/` (assets only, no `index.html`), which took the live site down.
- The dashboard's Screener highlights section read "No screener CSVs found for 2026-12-03", even though the screeners had written their files.
- Options run 47269598174 concluded `success`, but 3,134 of 3,584 tickers failed with `Error or empty snapshot — '2026-12-04'`. Every failure came after 05:00 UTC (midnight in Toronto). Only 89k contracts were saved.

**Causes.**
- The dashboard takes its date from SPY's last bar (Dec 3), and the screeners name their CSVs with the runner's clock (Dec 4). Any run after midnight misses the files and gets a placeholder tile with no `.tile-label`. `restyle` assumed every tile has one.
- `daily.yml` uploaded the Pages artifact with `always()`, even when the build failed.
- `APIKeyManager` (original script) sets up its usage table for the US/Eastern date only once, in `__init__`. When a run crosses midnight Eastern, `self.data[today]` raises `KeyError` on every call. Tonight's runs were started by hand at 23:51 Toronto, so this run crossed midnight.

**Fixes (cloud layer only; `03. Automation/` is unchanged).**
- `cloud/restyle.py`: skips tiles that have no label.
- `cloud/runtime.py`: `patch_screener_paths()` (daily job). When the data-date screener file is missing, it falls back to the file this run wrote under today's date.
- `cloud/runtime.py`: the patched `APIKeyManager.get_key`/`register_call` adds the new day's usage entry when the date rolls over.
- `.github/workflows/daily.yml`: the Pages artifact is uploaded only when `cloud.publish` succeeds, so a failed build leaves the live site as it was.

Files: `cloud/restyle.py`, `cloud/runtime.py`, `.github/workflows/daily.yml`.

## 2026-12-03

**Symptom.** No scheduled run had ever fired: the options and daily workflows only ran when started by hand (Dec 2), so the database stopped at Dec 2 and Dec 3 was never pulled. A freshness audit also found trading days missing inside the stored price history: 2026-09-22 for 5,449 tickers and 2026-09-17 for 1,108, plus scattered days. The options job skipped 799 of ~3,584 tickers on its time budget.

**Causes.**
- GitHub's scheduler never started the `0 * * * *`-minute crons (GitHub drops or delays scheduled runs at busy times, on the hour especially), and there was no fallback.
- The update only moves forward from each series' last stored date, so a day missing inside the history (from the original seed) is never fetched again.
- Each fetch starts at the registry's `last_observation_date`; if the registry ever ran ahead of the stored rows, the days between would be skipped.
- Options budget (110 min) was short of a full pass.

**Fixes.**
- `cloud/repair.py` (new daily step `repair`, 25 min budget): finds missing sessions per ticker against SPY's calendar, fetches each ticker's range once, rescales to the stored adjustment basis, inserts only missing dates, logs every tried day in `gap_repair_log`.
- `cloud/runtime.py`: before each Yahoo/FRED/BLS/BoC fetch, the registry date is pulled back to the stored max date if it is ahead.
- Schedules off the hour (options 12:17 am, daily 2:43 am) plus a 4:43 am daily backup; `toronto_guard.sh` + `other_run.py` run only the first trigger of a night; `if_missing` input for the kick-off dispatch. Options budget 150 min (timeout 190), daily timeout 300.
- `cloud/audit.py` + `audit.yml`: read-only freshness audit of MotherDuck.

Files: `cloud/repair.py`, `cloud/audit.py`, `cloud/run.py`, `cloud/runtime.py`, `cloud/settings.py`, `.github/workflows/{daily,options,audit}.yml`, `.github/scripts/{toronto_guard.sh,other_run.py}`, `README.md`.
