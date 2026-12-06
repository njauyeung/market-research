# market-research

The data pipeline, screeners and dashboard behind my financial research. GitHub Actions runs it every weekday on free plans: the data lives in MotherDuck (cloud DuckDB), and the results are published to GitHub Pages.

## What the site shows

One page (`index.html`): a landing hero, then three tabs that fade between panels. The tabs stay pinned at the top once you scroll, and a switch in the top-right corner flips light and dark.

| Tab | What's on it |
|---|---|
| **Dashboard** | The latest daily dashboard built by the Python pipeline: macro (GDP, labour, housing, liquidity, rates, consumer), equities, commodities and curve spreads, energy inventories (EIA weekly, JODI monthly), plus screener highlights |
| **Commentary** (`commentary/` for past editions) | A daily written read of the dashboard (what moved, why, what it means), researched and written by Claude each morning, with every past edition listed below it |
| **Screeners** (`screener-reports/` for past reports) | The day's top screener names, researched by Claude: catalyst, deeper dive and a call on each, with every past report listed below it |

**How the page is built.** `cloud/publish.py` assembles it; `cloud/restyle.py` takes the dashboard the original scripts write (unchanged in `reports/`) and swaps each Plotly chart for its data, which `cloud/site_assets/bk.js` draws as plain SVG in the style of [Bklit UI](https://bklit.com/charts) (no chart library). The hero background is a port of Kokonut UI's Caustics Background (`site_assets/caustics.js`, MIT). Fonts are Satoshi (everything) and Switzer (Commentary), self-hosted from `njauyeung/ui-ux-library`.

Also published, linked from inside the tabs: the raw screener tables (`screeners/`), the archive of past days (`history/`), and `manifest.json` / `latest.json`, a machine-readable index for agents.

**Screeners** (`screeners/index.html`) | Every screener's tables for the latest day, one section per screener (below) |
| **History** (`history/index.html`) | Every past day: screener tables for all days, and the dashboards for the last 30 days (older dashboards are kept gzipped in `reports/`) |
| `manifest.json`, `latest.json` | A machine-readable index of every day and file, for Claude or other agents to read |

**Screeners**

| Screener | What it finds |
|---|---|
| Momentum | Stocks at or near their 52-week high or low (breakout = within 0.5% on 1.2x normal volume; near = within 5%) |
| Gainers & losers | The day's biggest moves (5%+) among stocks over $5 trading 1M+ shares |
| ATR | The most volatile names relative to price (average true range as a % of price) |
| MA50 / MA200 | Distance from the 50- and 200-day moving averages, and recent crossovers |
| Momentum report | Positive returns across 13, 26 and 52 weeks, tiered and ranked by composite score |
| IV ATR | At-the-money implied volatility above 100% while the stock stays range-bound |
| IV High | At-the-money implied volatility above 80% |

## Schedule

| Job | When (Toronto time) | What it does | Time limit |
|---|---|---|---|
| Options | Tue–Sat 12:17 am | Saves a full options-chain snapshot (every expiration) for about 3,600 tickers | 150 min |
| Daily | Tue–Sat 2:43 am (backup 4:43 am) | Updates prices (about 7,900 tickers), economic and alternative data through the previous close; pulls EIA weekly petroleum and natural gas inventories and JODI monthly stocks (`cloud/energy.py`); fills missing days inside price history; tests the multi-symbol quote; runs the screeners; builds the dashboard; publishes the site and commits that day to `reports/` | 150 min for the update, 25 min for gap repair, 5 h for the whole job |

GitHub sometimes drops scheduled runs, so the schedules are off the hour, the daily job has a backup trigger, and a Claude scheduled task ("Pipeline kick-off", 12:31 am) dispatches both jobs with `if_missing=true`. `.github/scripts/toronto_guard.sh` lets only the first trigger of each night run.

Each series is fetched from its last stored date up to today (never from a registry date that is ahead of the stored rows), so if a run is missed the next one catches up. Days missing *inside* a ticker's history are filled by the `repair` step (`cloud/repair.py`): one request per ticker, rescaled to the stored adjustment basis, only missing dates inserted; every day tried is logged in `gap_repair_log` so it isn't asked for twice. `python -m cloud.audit` (or the **Data freshness audit** workflow) reports how far each table and the registry reach, and which sessions are missing. Options runs first so the IV screeners use that night's snapshot. SEC fundamentals and insider filings are currently off.

Each job has a time limit. When it runs out, the remaining series are skipped, without being marked as errors, and run first the next time, because series always run stalest-first (the dashboard's market symbols always go first). The last 20 minutes of the daily budget are kept for the economic sources, which run after Yahoo. Both workflows can also be started by hand from the **Actions** tab ("Run workflow").

## How it works

```
03. Automation/        the original pipeline, screeners, dashboard (unchanged)
.claude/tools/         helper modules those scripts import
02. Inputs/inputs.xlsx the control workbook: symbols, series, prompts, run flags
cloud/                 runs the original scripts in the cloud:
  runtime.py           redirects their CSV/JSON reads and writes to DuckDB, adds the rate limiter
  ratelimit.py         one shared limiter per site, several time windows at once
  db.py                MotherDuck connection, registry, sync of new rows
  run.py               python -m cloud.run daily|options
  energy.py            EIA weekly petroleum + gas storage, JODI monthly stocks -> `energy` table + energy_digest.json
  energy_dashboard.py  adds the Energy section to the dashboard after the `dashboard` step
  publish.py           builds reports/ (history) and site/ (GitHub Pages)
  quote_test.py        tests Yahoo's multi-symbol quote (many tickers per request)
  seed_motherduck.py   one-time upload of the Parquet data + registry
reports/               committed daily history: screeners (CSV + HTML) and dashboards
.github/workflows/     daily.yml, options.yml
```

**Data (MotherDuck database `market_research`):** one table per dataset (`prices_daily`, `options_chain`, `economic`, `energy`, `fundamentals`, `insiders`, `alternative`, `usa_spending`, `cftc_cot`, `polymarket`, ...), plus:
- `series_registry`: one row per series, with its last observation, rows pulled, status, last error and consecutive empty pulls
- `run_log`: every run, with its timing, rows added and rate-limit stats
- `api_usage`: requests per service per day
- `quote_snapshots`, `quote_test_results`: the multi-symbol quote test

Price bars and options snapshots are append-only: each run adds only rows newer than what's stored. Small series that get revised (economic data, fundamentals) are replaced per series.

**Rate limits:** every request waits on a shared per-site limiter (`cloud/settings.py`, `RATE_LIMITS`). Each limiter checks several windows at once (1 s, 10 s, 1 min, 10 min, 30 min, 1 h, 1 day) and runs at about 80% of the published limit:

| Source | Published limit |
|---|---|
| FRED | 120 requests/min per key |
| BLS | 50 requests per 10 s; 500 queries/day |
| SEC | 10 requests/s |
| Polymarket | Per 10-second windows |
| CFTC (Socrata) | About 1,000 requests/h |
| EIA | Unpublished (the key is suspended for a cool-down if exceeded), so 2/s and 60/min |
| Yahoo | Unpublished, so the settings are conservative |

Yahoo is counted per HTTP request. On its first 429 response, every thread pauses (60 s, doubling up to 15 min) and the rate is halved for 30 minutes.

## One-time setup

1. **Seed MotherDuck.** Run on the Mac, from a clone of this repo with `.env` filled in:
   ```bash
   pip install duckdb python-dotenv pandas
   python cloud/seed_motherduck.py ~/Downloads/market-research-parquet \
     "$HOME/Library/CloudStorage/OneDrive-Personal/Work/0. Financial Research/02. Inputs/0. Metadata/series_registry.json"
   ```
2. **Secrets.** Repo Settings → Secrets and variables → Actions: one secret named `SECRETS` holding the contents of `.env`. See `.env.example` for the names. Every value is masked in the public logs.
3. **Pages.** Repo Settings → Pages → Source: **GitHub Actions**.

## Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # fill in the keys; without MOTHERDUCK_TOKEN it uses data/market_research.duckdb
python -m cloud.run daily --steps update,screeners,dashboard
python -m cloud.publish   # then open site/index.html
```

The original scripts still run on their own against the CSV workspace (`cd "03. Automation" && python a0_data_update.py`).
