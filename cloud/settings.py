"""Paths, datasets, rate limits and job definitions for the cloud runtime."""
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
AUTOMATION_DIR = REPO_ROOT / '03. Automation'
TOOLS_DIR = REPO_ROOT / '.claude' / 'tools'
INPUTS_DIR = REPO_ROOT / '02. Inputs'
OUTPUTS_DIR = REPO_ROOT / '02. Outputs'
METADATA_DIR = INPUTS_DIR / '0. Metadata'
REGISTRY_JSON = METADATA_DIR / 'series_registry.json'
KEY_TRACKER_JSON = METADATA_DIR / 'api_key_manager.json'

SCREENERS_DIR = OUTPUTS_DIR / 'A. Screeners'
DASHBOARD_DIR = OUTPUTS_DIR / 'D. Dashboard'
REPORTS_DIR = REPO_ROOT / 'reports'          # committed daily history
SITE_DIR = REPO_ROOT / 'site'                # built GitHub Pages site (not committed)

# Where the data lives. With MOTHERDUCK_TOKEN set the remote is MotherDuck,
# otherwise a local DuckDB file (handy for running on the Mac).
MOTHERDUCK_DB = os.environ.get('MOTHERDUCK_DB', 'market_research')
LOCAL_DB = Path(os.environ.get('LOCAL_DB', REPO_ROOT / 'data' / 'market_research.duckdb'))
WORK_DB = Path(os.environ.get('WORK_DB', '/tmp/market_research_work.duckdb'))


# ── Datasets ────────────────────────────────────────────────────────────────
# Folder (relative to 02. Inputs) -> table, id column, write mode, layout.
#   append : only rows newer than the stored max(date) for that id are added;
#            with overlap_days, the last N days are rewritten too, so a bar saved
#            mid-session (a daytime manual run) is replaced by the final one, as
#            the original scripts' 5-day re-fetch intends
#            (price bars and options snapshots: history never rewritten)
#   replace: the id's rows are replaced on save (small series that get revised)
#   wide   : CSV layout was `date,<SERIES_ID>`; stored long as (series_id, date, value)
DATASETS = {
    'A. Bars/18. 1-Day Bars':               dict(table='prices_daily',       id='ticker',       mode='append', overlap_days=7),
    'A. Bars/08. 5-Minute Bars':            dict(table='prices_5min',        id='ticker',       mode='append', overlap_days=7),
    'A. Bars/05. 1-Minute Bars':            dict(table='prices_1min',        id='ticker',       mode='append', overlap_days=7),
    'A.1. Options/18. 1-Day Bars':          dict(table='options_chain',      id='file_id',      mode='append'),
    'A.2. Volatility/18. 1-Day Bars':       dict(table='implied_volatility', id='ticker',       mode='append'),
    'B. Economic Data':                     dict(table='economic',           id='series_id',    mode='replace', wide=True),
    'B. Economic Data/00. USDA':            dict(table='usda',               id='series_id',    mode='replace', wide=True),
    'C. Fundamentals':                      dict(table='fundamentals',       id='ticker',       mode='replace'),
    'C.1 Insiders':                         dict(table='insiders',           id='ticker',       mode='replace'),
    'D. Alternative Data':                  dict(table='alternative',        id='series_id',    mode='replace'),
    'D. Alternative Data/00. USA Spending': dict(table='usa_spending',       id='series_id',    mode='replace'),
    'D. Alternative Data/01. CFTC CoT':     dict(table='cftc_cot',           id='series_id',    mode='replace'),
    'E. Polymarket':                        dict(table='polymarket',         id='keyword',      mode='replace'),
    'E. Polymarket/history':                dict(table='polymarket_history', id='condition_id', mode='replace'),
    # written by cloud/energy.py (not the original scripts): EIA weekly + JODI monthly
    'F. Energy':                            dict(table='energy',             id='series_id',    mode='replace'),
}

# Rows copied from the remote database into the run's working database.
# Options only need recent snapshots (screeners read the latest day; the
# update step only appends days after the stored max date).
COPY_FILTERS = {
    'options_chain': "date >= current_date - INTERVAL 10 DAY",
}


# ── Rate limits ─────────────────────────────────────────────────────────────
# (window_seconds, max_requests). Set at ~80% of each published limit; where
# nothing is published the numbers are conservative and Yahoo also backs off
# automatically on its first 429. Counted per HTTP request for Yahoo.
MINUTE, HOUR, DAY = 60, 3600, 86400
RATE_LIMITS = {
    # Yahoo: unpublished. The first live runs (2026-12-02) held ~3 req/s for
    # 3 hours with zero 429s, so this allows ~5.5 req/s sustained; the 429
    # backoff below still halves the rate if Yahoo pushes back.
    'yahoo':        [(1, 8), (10, 60), (MINUTE, 330), (10 * MINUTE, 3000), (30 * MINUTE, 8500), (HOUR, 16000), (DAY, 90000)],
    'fred':         [(1, 2), (MINUTE, 100), (HOUR, 5000)],                    # 120/min per key
    'bls':          [(1, 4), (10, 40), (DAY, 450)],                            # 50/10s, 500/day
    'sec':          [(1, 8), (MINUTE, 400)],                                   # 10/s
    'sec_insider':  [(1, 8), (MINUTE, 400)],
    'polymarket':   [(1, 10), (10, 100)],                                      # /markets 300/10s
    'cftc':         [(1, 2), (HOUR, 800)],                                     # Socrata ~1,000/hr
    'usa_spending': [(1, 2), (MINUTE, 16), (HOUR, 800)],                       # 1,000/hr
    'usda':         [(1, 1), (MINUTE, 40)],                                    # throttles bursts
    'boc':          [(1, 2), (MINUTE, 60)],                                    # unpublished
    'cnbc':         [(1, 1), (MINUTE, 20)],                                    # unpublished
    'google_gemini': [(MINUTE, 8), (DAY, 10)],                                 # keeps the existing 10/day
    'eia':          [(1, 2), (MINUTE, 60), (HOUR, 1500)],                      # unpublished; key is suspended briefly if exceeded
    'jodi':         [(1, 1), (MINUTE, 20)],                                    # static CSV downloads
}
# Seconds to pause after a Yahoo 429; doubles on each repeat, up to the max.
BACKOFF_START, BACKOFF_MAX = 60, 900


# ── Jobs ────────────────────────────────────────────────────────────────────
# Which registry sources each job updates, and its time budget in minutes.
# When the budget runs out the remaining series are skipped (not marked as
# errors) and, because series run stalest-first, they go first next time.
#
# Every series is fetched from its last stored date up to today, so a missed
# run is caught up by the next one. The budgets are sized for a full catch-up;
# `yahoo_reserve_min` keeps that many minutes for the smaller sources (FRED,
# BLS, BoC, CFTC, ...), which run after Yahoo, so prices can't starve them.
# SEC (fundamentals, insiders) is off for now; add 'sec', 'sec_insider' back
# to turn it on.
JOBS = {
    'daily': dict(
        sources={'yahoo', 'fred', 'bls', 'boc', 'cnbc',
                 'polymarket', 'cftc', 'usas', 'usas_awards', 'usda'},
        budget_min=int(os.environ.get('DAILY_BUDGET_MIN', 150)),
        yahoo_reserve_min=20,
        steps=['update', 'energy', 'repair', 'quote_test', 'screeners', 'dashboard', 'research_data'],
    ),
    'options': dict(
        sources={'options_chain', 'implied_volatility'},
        budget_min=int(os.environ.get('OPTIONS_BUDGET_MIN', 150)),
        yahoo_reserve_min=0,
        steps=['update'],
    ),
}

# Step `repair` of the daily job (cloud/repair.py): fills trading days missing
# inside each ticker's stored price history, most-holes-first, within this
# budget. Holes tried once (filled or not) are logged and not requested again.
REPAIR_BUDGET_MIN = int(os.environ.get('REPAIR_BUDGET_MIN', 25))
REPAIR_SINCE = os.environ.get('REPAIR_SINCE', '1990-01-01')

# Updated first in the daily job, whatever their date: the dashboard's market
# series, so they are never the ones left behind if the budget runs short.
PRIORITY_SYMBOLS = {
    'SPY', 'RSP', '^VIX', '^VVIX', 'XLY', 'XLP', 'XLK', 'XLF', 'XLE', 'XLV', 'XLI',
    'XLB', 'XLU', 'XLRE', 'XLC', 'QQQ', 'IWM', 'DIA', 'TLT', 'HYG', 'LQD', 'GLD',
}

# Screener folders published to the site, with the label shown for each.
SCREENERS = [
    ('01. Momentum', 'Momentum (52-week high / low breakouts)'),
    ('02. Gainers & Losers', 'Gainers & losers'),
    ('03. ATR', 'ATR (volatility relative to price)'),
    ('04. MA50', '50-day moving average'),
    ('05. MA200', '200-day moving average'),
    ('06. Momentum Report', 'Momentum report (13w / 26w / 52w consensus)'),
    ('07. IV ATR', 'Implied volatility + range-bound (IV/ATR)'),
    ('08. IV High', 'Implied volatility above 80%'),
]
