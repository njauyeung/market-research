"""Data files for the daily write-ups (step `research_data` of the daily job).

Writes three JSON files to `02. Outputs/E. Research Data/`, which publish.py
copies into reports/<date>/data/ so the scheduled Claude write-up sessions can
read them straight from the repo (they can't reach MotherDuck):

  dashboard_digest.json   every KPI tile on today's dashboard (dashboard_digest.py)
  screener_sections.json  each screener's final table: liquidity floors, ETF
                          exclusion and top-10 cap applied exactly as in
                          run_screener.py, with the top 5 flagged for write-ups
  health.json             data freshness per source, stale dashboard symbols,
                          and the latest daily/options runs from run_log
  energy_digest.json      EIA weekly petroleum + gas storage and JODI monthly
                          stocks: latest, weekly change, year ago, 5-year
                          average/range, and whether each report is new this run
"""
import datetime as dt
import json
import sys
from pathlib import Path

import pandas as pd

from . import settings

OUT_DIR = settings.OUTPUTS_DIR / 'E. Research Data'

# Days a series' last observation may lag today before it counts as stale, by
# registry frequency. Monthly/quarterly series are dated at the start of the
# period and published weeks after it ends (October CPI is dated 10-01 and
# released mid-November), so their limits include the period plus the lag.
STALE_DAYS = {'daily': 5, 'weekly': 16, 'monthly': 80, 'monthly_lagged': 130,   # JODI: ~2 months behind
              'quarterly': 200, 'annual': 550, 'yearly': 550}


def _today():
    # screener CSVs are dated with the runner's clock (UTC)
    return pd.Timestamp.now().strftime('%Y-%m-%d')


def _jsonable(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if hasattr(v, 'item'):
        return v.item()
    if isinstance(v, (pd.Timestamp, dt.date)):
        return str(v)[:10]
    return v


# ── dashboard digest ─────────────────────────────────────────────────────────
def dashboard_digest():
    sys.path.insert(0, str(settings.TOOLS_DIR))
    from dashboard_digest import extract_digest
    files = sorted(settings.DASHBOARD_DIR.glob('*_daily_dashboard.html'), key=lambda p: p.stat().st_mtime)
    if not files:
        return None
    digest = extract_digest(str(files[-1]))
    digest['file'] = files[-1].name
    return digest


# ── screener sections ────────────────────────────────────────────────────────
def screener_sections(data_date):
    sys.path.insert(0, str(settings.TOOLS_DIR))
    sys.path.insert(0, str(settings.AUTOMATION_DIR))
    import run_screener as rs
    from a1_backtest_data import DataStorage, get_backtest_config

    # the floors read each ticker's daily bars; in the cloud they live in DuckDB
    bars = DataStorage(base_path=get_backtest_config()['symbol_save_file_path'])
    cache = {}

    def floors(ticker, date):
        if ticker not in cache:
            ok = False
            try:
                df = bars.load_df(ticker)
                if df is not None and not df.empty and {'close', 'volume'} <= set(df.columns):
                    df = df.dropna(subset=['close'])
                    last = pd.Timestamp(df.index[-1])
                    if (pd.Timestamp(date) - last).days <= rs.DELISTED_STALENESS_DAYS:
                        tail = df.tail(rs.PRICE_FLOOR_LOOKBACK)
                        ok = (len(tail) >= rs.PRICE_FLOOR_LOOKBACK and tail['close'].min() > rs.PRICE_FLOOR
                              and (tail['volume'].iloc[-1] or 0) >= rs.VOLUME_FLOOR)
            except Exception:
                ok = False
            cache[ticker] = ok
        return cache[ticker]

    sections = []
    for key in rs._SECTION_ORDER:
        spec = rs._SECTION_SPECS[key]
        if spec['merged']:
            (s50, t50), (s200, t200) = rs._MERGED_MA_SOURCES[key]
            p50 = Path(rs.SCREENERS_DIR) / s50 / t50.format(date=data_date)
            p200 = Path(rs.SCREENERS_DIR) / s200 / t200.format(date=data_date)
            if not (p50.exists() and p200.exists()):
                sections.append(dict(key=key, title=spec['title'], rows=[], note='source file missing'))
                continue
            rows = spec['processor'](str(p50), str(p200), **spec['kwargs'])
            source = f'{p50.name} + {p200.name}'
        else:
            p = Path(rs._source_path(data_date, key))
            if not p.exists():
                sections.append(dict(key=key, title=spec['title'], rows=[], note='source file missing'))
                continue
            rows = spec['processor'](str(p), **spec['kwargs'])
            source = p.name
        candidates = len(rows or [])
        rows = [r for r in (rows or []) if floors(r['ticker'], data_date)]
        rows = rs._merge_company_info(rows)
        rows = [r for r in rows if not rs._is_etf(r)]
        rows = sorted(rows, key=lambda r: spec['key_top5'](r), reverse=True)[:rs.REPORT_ROW_CAP]
        cols = [(c, k) for c, k in zip(spec['cols'], spec['keys']) if k not in (rs._DETAIL_KEY,)]
        out = []
        for i, r in enumerate(rows):
            rec = {c if k != rs._TICKER_KEY else 'Ticker': _jsonable(r.get(k)) for c, k in cols}
            rec.update(company=_jsonable(r.get('company_name')), sector=_jsonable(r.get('sector')),
                       industry=_jsonable(r.get('industry')), rank=i + 1,
                       write_up=i < rs.WRITEUP_ROW_CAP)
            out.append(rec)
        sections.append(dict(key=key, title=spec['title'], nav_label=spec.get('nav_label'),
                             criteria=spec['criteria'], source_file=source,
                             candidates=candidates, rows=out,
                             note=None if out else 'no names passed the floors today'))
    return sections


# ── health ───────────────────────────────────────────────────────────────────
def _behind_quote(store, registry, already):
    """Dashboard symbols whose stored bars end before the session in tonight's
    Yahoo quote (the quote_test step runs before this one). The 5-day rule in
    health() misses a one-session lag: on Dec 16 Yahoo's history endpoint had
    no Dec 15 bars, so SPY and the dashboard stayed at Dec 14 with nothing
    flagged. Only past sessions count (quote date before the run's UTC date)."""
    try:
        today = dt.datetime.now(dt.timezone.utc).date()
        rows = store.con.execute(
            "SELECT symbol, max(CAST(regularMarketTime AS DATE)) FROM remote.quote_snapshots "
            "WHERE snapshot_date = ? GROUP BY symbol", [today]).fetchall()
    except Exception:
        return []
    quoted = {s: d for s, d in rows if s in settings.PRIORITY_SYMBOLS and d is not None and d < today}
    out = set()
    for v in registry.values():
        sid = v.get('series_id')
        if v.get('source') != 'yahoo' or sid not in quoted or sid in already:
            continue
        last = pd.to_datetime(v.get('last_observation_date'), errors='coerce')
        if pd.notna(last) and last.date() < quoted[sid]:
            out.add(f"{sid} ({last:%Y-%m-%d}; quote has {quoted[sid]:%Y-%m-%d})")
    return sorted(out)


def health(store, registry):
    today = pd.Timestamp.now().normalize()
    per_source = {}
    stale_priority = []
    for uid, v in registry.items():
        src = v.get('source') or '?'
        status = str(v.get('status') or '').lower()
        if status in ('delisted', 'inactive', 'no_options', 'disabled'):
            continue
        last = pd.to_datetime(v.get('last_observation_date'), errors='coerce')
        limit = STALE_DAYS.get(str(v.get('frequency') or 'daily').lower(), 5)
        d = per_source.setdefault(src, dict(series=0, stale=0, never=0, examples=[]))
        d['series'] += 1
        if pd.isna(last):
            d['never'] += 1
            continue
        if (today - last).days > limit:
            d['stale'] += 1
            if len(d['examples']) < 8:
                d['examples'].append(f"{v.get('series_id')} ({last:%Y-%m-%d})")
            if src == 'yahoo' and v.get('series_id') in settings.PRIORITY_SYMBOLS:
                stale_priority.append(f"{v.get('series_id')} ({last:%Y-%m-%d})")
    stale_priority += _behind_quote(store, registry, {s.split(' ')[0] for s in stale_priority})
    for d in per_source.values():
        d['pct_stale'] = round(100 * d['stale'] / d['series'], 1) if d['series'] else 0.0
    try:
        runs = store.con.execute(
            "SELECT run_id, job, started_at, finished_at, status, series_attempted, series_skipped_budget, "
            "rows_added, details FROM remote.run_log ORDER BY started_at DESC LIMIT 6").df()
        recent_runs = json.loads(runs.to_json(orient='records', date_format='iso'))
    except Exception as e:
        recent_runs = [dict(error=str(e))]
    return dict(generated=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                stale_dashboard_symbols=stale_priority,
                sources=dict(sorted(per_source.items())), recent_runs=recent_runs)


def _write(name, fn):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        data = fn()
    except Exception as e:   # one file failing shouldn't stop the others
        import traceback
        data = dict(error=f'{type(e).__name__}: {e}', trace=traceback.format_exc(limit=4))
    if data is None:
        return 'none'
    (OUT_DIR / f'{name}.json').write_text(json.dumps(data, indent=1, default=str), encoding='utf-8')
    status = 'error' if isinstance(data, dict) and 'error' in data else 'ok'
    print(f'[research_data] {name}: {status}')
    return status


def run_inputs():
    date = _today()
    _write('dashboard_digest', dashboard_digest)
    _write('screener_sections', lambda: dict(data_date=date, sections=screener_sections(date)))


def run_health(store, memory):
    _write('health', lambda: health(store, memory.registry))


def run_energy(store, memory):
    from . import energy
    _write('energy_digest', lambda: energy.digest(store.con, memory.registry))
