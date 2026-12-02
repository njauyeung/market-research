# market-research

The data pipeline, screeners, backtest engine and dashboards behind my Financial Research workspace. The goal is to run them daily in the cloud instead of on my laptop.

## Layout

The folder names match the original workspace (`0. Financial Research`) exactly. The scripts locate each other and the data through these paths, so renaming any of them breaks imports.

```
03. Automation/          pipeline + research code
  _config.py             reads every key from environment variables (no secrets in code)
  a1_backtest_data.py    API clients (Yahoo, FRED, BLS, BoC, SEC, USDA, CFTC, Polymarket,
                         USASpending, Gemini) + DataStorage / DataLoader / DataUpdateManager
  a2/a3/a5_*             backtest engine, strategies, performance analytics
  a4_*                   visualization + Excel/HTML export
  a6_*                   screeners (momentum, gainers/losers, ATR, MA50/200, momentum report, IV)
  a0_data_update.py      daily ETL: refreshes every series in the registry
  a0_screener.py         daily screeners
  a0_dashboard.py        daily HTML dashboard
  a0_ai_research.py      Gemini market briefing
  a0_ai_macro_events.py  Gemini weekly macro events
  a0_metadata_builder.py rebuilds series_registry.json by scanning the data folders
  a10_backtest_research.py  manual research / backtest runner
  a100_streamlit.py      Streamlit front end
  a99_trading_bot_template.py  IBKR bot template
.claude/tools/           helper modules the daily scripts import
                         (futures roll window, screener report, chart + brand utils)
02. Inputs/inputs.xlsx   the control workbook: symbols, series, prompts, mappings, run flags
```

## Not in git

| What | Why |
|---|---|
| `.env` | API keys. Only `.env.example` (names, no values) is committed. |
| `02. Inputs/*` except `inputs.xlsx` | About 25 GB of bars, options, fundamentals, economic and alternative data. Moving to Parquet next. |
| `02. Inputs/0. Metadata/api_key_manager.json` | Uses the real API keys as its JSON keys. |
| `02. Inputs/0. Metadata/series_registry.json` | Runtime state rebuilt from the data (`a0_metadata_builder.py`). Its `storage_path` values are absolute machine paths. |
| `02. Outputs/`, `00. Market Context/`, `01. Archive/` | Generated outputs and the research workspace. |

## Setup

```bash
git clone https://github.com/njauyeung/market-research.git
cd market-research
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill in the keys
```

Each script resolves its data relative to the repo root (`02. Inputs/...`). To run against existing data, put or symlink the data folders into the clone, e.g.

```bash
ln -s "/path/to/0. Financial Research/02. Inputs/A. Bars" "02. Inputs/A. Bars"
```

Then run from the code folder:

```bash
cd "03. Automation"
python a0_data_update.py
python a0_screener.py
python a0_dashboard.py
```

## Roadmap

1. ~~Import the code with secrets moved to environment variables~~
2. Swap CSV storage for Parquet (DuckDB for queries) and measure the size reduction
3. Speed up the daily update (incremental, batched fetches)
4. Schedule the daily run in the cloud and publish a dated HTML report plus a `manifest.json` index
