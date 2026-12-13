"""Runtime patches that let the existing scripts run in the cloud unchanged.

install(store, job) swaps a few methods on the classes in a1_backtest_data:

1. DataStorage.load_df / save_df / exists / delete_df
   For folders under `02. Inputs` (see settings.DATASETS) reads and writes go to
   DuckDB instead of CSV. Output folders (screeners, dashboard) still write
   files, which the publish step picks up.
2. JSONIOManager._read / _write
   series_registry.json and api_key_manager.json live in memory for the run
   (loaded once from DuckDB, saved once at the end) instead of re-reading and
   rewriting a 12 MB file for every series.
3. yfinance HTTP requests, APIKeyManager.get_key
   Every request waits on the shared per-site limiter (cloud/ratelimit.py);
   a Yahoo 429 pauses all threads and halves the rate. One yfinance Ticker is
   reused per symbol, so the options loader fetches each ticker's list of
   expiration dates once instead of once per expiration.
4. DataUpdateManager.update_series
   After the job's time budget is used up, remaining series are skipped
   (stored data returned, no API call, no error recorded).
5. DataLoader pause_seconds -> 0 (the limiter does the pacing) and Plotly
   loaded from its CDN in the dashboard (the vendored file is not in git).
6. Futures bars (DataLoader.load_symbol, DataUpdateManager.update_series)
   A futures bar whose session is still trading is dropped, and continuous
   futures (=F) re-fetch their last stored bar each run so a partial bar
   saved earlier gets replaced by the final one.
"""
import json
import sys
import threading
import time
from pathlib import Path

import pandas as pd

from . import settings
from .ratelimit import LIMITERS, DailyCapReached

STATE = dict(deadline=None, yahoo_deadline=None, skipped=0, attempted=0, rows_added=0, job=None)
_SKIPPED = set()
_new_lock = threading.Lock()


def _q(name):
    return '"' + str(name).replace('"', '""') + '"'


def _norm_col(c):
    return str(c).strip().replace(' ', '_')


def dataset_for(base_path):
    try:
        rel = Path(base_path).resolve().relative_to(settings.INPUTS_DIR.resolve()).as_posix()
    except ValueError:
        return None
    return settings.DATASETS.get(rel)


# ── 1. DataStorage ──────────────────────────────────────────────────────────
def _empty():
    return pd.DataFrame(columns=['date']).set_index('date')


def make_storage_patches(DataStorage, store):
    orig = dict(load_df=DataStorage.load_df, save_df=DataStorage.save_df,
                exists=DataStorage.exists, delete_df=DataStorage.delete_df)

    def load_df(self, symbol):
        spec = dataset_for(self.base_path)
        if spec is None:
            return orig['load_df'](self, symbol)
        table, idc = spec['table'], spec['id']
        if not store.ensure_table(table) or not store.local_exists(table):
            return _empty()
        cur = store.cursor()
        df = cur.execute(f"SELECT * FROM {_q(table)} WHERE {_q(idc)} = ? ORDER BY date", [symbol]).df()
        if df.empty:
            # keep the table's columns, so callers that index df['close'] on a
            # symbol with no stored rows get an empty column instead of a KeyError
            cols = [c for c in df.columns if c not in (idc, 'date')]
            if spec.get('wide'):
                cols = [symbol]
            return pd.DataFrame(columns=['date'] + cols).set_index('date')
        df = df.drop(columns=[idc])
        if spec.get('wide'):
            df = df[['date', 'value']].rename(columns={'value': symbol})
        df['date'] = pd.to_datetime(df['date'])
        return df.set_index('date')

    def exists(self, symbol):
        spec = dataset_for(self.base_path)
        if spec is None:
            return orig['exists'](self, symbol)
        table = spec['table']
        if not store.ensure_table(table) or not store.local_exists(table):
            return False
        return bool(store.cursor().execute(
            f"SELECT count(*) FROM {_q(table)} WHERE {_q(spec['id'])} = ?", [symbol]).fetchall()[0][0])

    def delete_df(self, series_id):
        spec = dataset_for(self.base_path)
        if spec is None:
            return orig['delete_df'](self, series_id)
        table = spec['table']
        if store.ensure_table(table) and store.local_exists(table):
            with store.lock:
                store.con.execute(f"DELETE FROM {_q(table)} WHERE {_q(spec['id'])} = ?", [series_id])
                store.mark_touched(table, series_id)

    def save_df(self, symbol, df, update_metadata=True, uid=None, source=None, type=None,
                last_pull_rows=0, last_error=None, frequency=None):
        spec = dataset_for(self.base_path)
        if spec is None:
            return orig['save_df'](self, symbol, df, update_metadata, uid, source, type,
                                   last_pull_rows, last_error, frequency)
        df.index.name = 'date'
        _write_dataset(store, spec, symbol, df)
        if update_metadata:
            # the run may only hold recent rows (options): keep the earliest known date
            first = df.index.min()
            prev = (self.metadata_storage.get(uid) or {}).get('first_observation_date') if uid else None
            if prev and pd.notna(first) and pd.Timestamp(prev) < pd.Timestamp(first):
                first = pd.Timestamp(prev)
            self.metadata_storage.update_metadata(
                data=df, uid=uid, series_id=symbol, source=source, type=type, frequency=frequency,
                first_observation_date=first, last_observation_date=df.index.max(),
                last_pull_rows=last_pull_rows, last_error=last_error,
                storage_path=f"duckdb://{spec['table']}/{symbol}")

    DataStorage.load_df, DataStorage.exists = load_df, exists
    DataStorage.delete_df, DataStorage.save_df = delete_df, save_df


def _prepare_rows(spec, symbol, df):
    out = df.reset_index()
    if spec.get('wide'):
        vcols = [c for c in out.columns if c != 'date']
        if not vcols:
            return None
        out = pd.DataFrame({'date': out['date'], 'value': pd.to_numeric(out[vcols[0]], errors='coerce')})
    out.columns = [_norm_col(c) for c in out.columns]
    if out.columns.duplicated().any():   # e.g. 'stock splits' + 'stock_splits' after a concat
        out = out.T.groupby(level=0, sort=False).first().T
    out.insert(0, spec['id'], symbol)
    if spec['id'] in out.columns[1:]:
        out = out.loc[:, ~out.columns.duplicated()]
    out['date'] = pd.to_datetime(out['date'], errors='coerce')
    return out


def _write_dataset(store, spec, symbol, df):
    table, idc = spec['table'], spec['id']
    rows = _prepare_rows(spec, symbol, df)
    if rows is None or rows.empty:
        return
    store.ensure_table(table)
    with store.lock:
        con = store.con
        if not store.local_exists(table):
            con.register('_rows', rows)
            con.execute(f"CREATE TABLE {_q(table)} AS SELECT * FROM _rows LIMIT 0")
            con.unregister('_rows')
        cols = store.local_columns(table)
        for c in rows.columns:
            if c not in cols:
                typ = 'DOUBLE' if pd.api.types.is_numeric_dtype(rows[c]) else (
                    'TIMESTAMP' if pd.api.types.is_datetime64_any_dtype(rows[c]) else 'VARCHAR')
                con.execute(f"ALTER TABLE {_q(table)} ADD COLUMN {_q(c)} {typ}")
        if spec['mode'] == 'append':
            last = con.execute(f"SELECT max(date) FROM {_q(table)} WHERE {_q(idc)} = ?", [symbol]).fetchall()[0][0]
            cutoff = None
            if last is not None:
                cutoff = pd.Timestamp(last)
                if spec.get('overlap_days'):
                    # rewrite the recent days too (heals a partial intraday bar)
                    cutoff = cutoff - pd.Timedelta(days=spec['overlap_days'])
                rows = rows[rows['date'] > cutoff]
            if rows.empty:
                return
            staged = f'_new_{table}'
            if not store.local_exists(staged):
                con.execute(f"CREATE TABLE {_q(staged)} AS SELECT * FROM {_q(table)} LIMIT 0")
            for c in rows.columns:
                if c not in store.local_columns(staged):
                    con.execute(f"ALTER TABLE {_q(staged)} ADD COLUMN {_q(c)} {store.local_columns(table)[c]}")
            if cutoff is not None and spec.get('overlap_days'):
                for t in (table, staged):
                    con.execute(f"DELETE FROM {_q(t)} WHERE {_q(idc)} = ? AND date > ?", [symbol, cutoff])
                prev = store.overlap.setdefault(table, {}).get(symbol)
                store.overlap[table][symbol] = cutoff if prev is None else min(prev, cutoff)
            con.register('_rows', rows)
            con.execute(f"INSERT INTO {_q(table)} BY NAME SELECT * FROM _rows")
            con.execute(f"INSERT INTO {_q(staged)} BY NAME SELECT * FROM _rows")
            con.unregister('_rows')
        else:
            con.execute(f"DELETE FROM {_q(table)} WHERE {_q(idc)} = ?", [symbol])
            con.register('_rows', rows)
            con.execute(f"INSERT INTO {_q(table)} BY NAME SELECT * FROM _rows")
            con.unregister('_rows')
        store.mark_touched(table, symbol)


# ── 2. Registry + key tracker in memory ─────────────────────────────────────
class MemoryJSON:
    """Holds series_registry.json and api_key_manager.json for the whole run."""

    def __init__(self, registry, sources):
        self.registry = registry          # every series (saved back at the end)
        self.tracker = {}
        self.sources = sources
        self._view = None
        self.lock = threading.RLock()

    def view(self):
        """This job's series, stalest first (oldest last_observation_date first).

        Built once, on the first read - after the futures roll window has added any
        new contracts. Entries are the same objects as in self.registry, so edits
        made through the view land in the registry too; series added through the
        view are merged back in finalize()."""
        with self.lock:
            if self._view is None:
                items = [(k, v) for k, v in self.registry.items()
                         if self.sources is None or v.get('source') in self.sources]
                items.sort(key=lambda kv: (kv[1].get('series_id') not in settings.PRIORITY_SYMBOLS,
                                           kv[1].get('last_observation_date') or '0000'))
                self._view = dict(items)
            return self._view

    def read(self, path):
        if Path(path).name == settings.REGISTRY_JSON.name:
            return self.view()
        return self.tracker

    def write(self, path, data):
        with self.lock:
            if Path(path).name == settings.REGISTRY_JSON.name:
                if data is self._view or data is self.registry:
                    return
                self.view().update(data)
                for k, v in data.items():
                    self.registry[k] = v
            else:
                self.tracker = data

    def widen(self):
        """After the update step: let later steps see every series.

        The job's source filter only decides what gets updated. The screeners
        read the registry too (the IV screeners list their tickers from the
        options_chain entries), so they need the full registry."""
        with self.lock:
            self.finalize()
            self.sources = None
            self._view = None

    def finalize(self):
        with self.lock:
            if self._view is not None:
                for k, v in self._view.items():
                    self.registry[k] = v
        return self.registry


def make_json_patches(JSONIOManager, memory):
    orig_read, orig_write = JSONIOManager._read, JSONIOManager._write
    managed = {settings.REGISTRY_JSON.name, settings.KEY_TRACKER_JSON.name}

    def _read(self, path, retries=10, delay=0.3):
        if Path(path).name in managed:
            return memory.read(path)
        return orig_read(self, path, retries, delay)

    def _write(self, path, data):
        if Path(path).name in managed:
            return memory.write(path, data)
        return orig_write(self, path, data)

    JSONIOManager._read, JSONIOManager._write = _read, _write


# ── 3. Rate limiting ────────────────────────────────────────────────────────
def patch_yfinance():
    from yfinance.data import YfData
    from yfinance.exceptions import YFRateLimitError
    orig = YfData._make_request
    limiter = LIMITERS.get('yahoo')

    def _make_request(self, *args, **kwargs):
        for attempt in range(5):
            limiter.acquire()
            try:
                return orig(self, *args, **kwargs)
            except YFRateLimitError:
                pause = limiter.penalize()
                if attempt == 4:
                    raise
                time.sleep(min(pause, 5))   # the limiter holds the remaining cooldown for all threads
    YfData._make_request = _make_request


def patch_ticker_cache():
    """Reuse one yfinance Ticker per symbol for the run.

    The options loader asks for each expiration through a fresh Ticker, which
    re-downloads the list of expiration dates every time (2 requests per
    expiration). A shared Ticker fetches that list once per symbol."""
    import yfinance as yf
    if getattr(yf.Ticker, '_cloud_cached', False):
        return
    orig = yf.Ticker
    cache, lock = {}, threading.Lock()

    def Ticker(symbol, *args, **kwargs):
        if args or kwargs:
            return orig(symbol, *args, **kwargs)
        key = str(symbol).upper()
        with lock:
            t = cache.get(key)
            if t is None:
                t = cache[key] = orig(symbol)
        return t
    Ticker._cloud_cached = True
    yf.Ticker = Ticker


def make_key_patches(APIKeyManager):
    orig_init, orig_get = APIKeyManager.__init__, APIKeyManager.get_key

    def __init__(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        self.minute_limit = 10 ** 9      # pacing is done by the shared limiter
        self.daily_limit = 10 ** 9

    orig_register = APIKeyManager.register_call

    def _ensure_today(self):
        # The original sets up its usage table for the US/Eastern date once, in
        # __init__; a run that crosses midnight Eastern then raises KeyError(<new date>)
        # on every call (Dec 4: 3,134 options tickers lost). Add the new day's entry.
        today = self._today()
        if self.service not in self.data.get(today, {}):
            with self.lock:
                self.data.setdefault(today, {}).setdefault(self.service, {
                    k: {'daily_count': 0, 'minute_count': 0, 'minute_start': time.time()}
                    for k in self.key_ids})

    def get_key(self):
        if self.service != 'yahoo':      # Yahoo is limited per HTTP request instead
            LIMITERS.acquire(self.service)
        _ensure_today(self)
        return orig_get(self)

    def register_call(self, key_id):
        _ensure_today(self)
        return orig_register(self, key_id)

    APIKeyManager.__init__, APIKeyManager.get_key = __init__, get_key
    APIKeyManager.register_call = register_call


# ── 4. Time budget ──────────────────────────────────────────────────────────
def _past_deadline(source=None):
    limit = STATE['yahoo_deadline'] if source == 'yahoo' else STATE['deadline']
    return limit is not None and time.time() > limit


# source -> (registry type, dataset table, id column) for series whose fetch
# start comes from the registry's last_observation_date
_START_FROM_DATA = {
    'yahoo': ('price', 'prices_daily', 'ticker'),
    'fred': ('economic', 'economic', 'series_id'),
    'bls': ('economic', 'economic', 'series_id'),
    'boc': ('economic', 'economic', 'series_id'),
}


def _clamp_to_stored(self, series_id, source):
    """Start the fetch from the data actually stored, not the registry.

    The original update starts each fetch at the registry's last_observation_date.
    If the registry ever runs ahead of the stored rows (a run that saved the
    registry but not all of its rows, a manual edit), the days in between would
    never be fetched. Pull that date back to the stored max so the next fetch
    covers them."""
    spec = _START_FROM_DATA.get(source)
    if spec is None:
        return
    typ, table, idc = spec
    meta = self.metadata.get(f'{source}_{typ}_{series_id}')
    if not meta or not meta.get('last_observation_date'):
        return
    store = STATE.get('store')
    if store is None or not store.ensure_table(table) or not store.local_exists(table):
        return
    stored = store.cursor().execute(f"SELECT max(date) FROM {_q(table)} WHERE {_q(idc)} = ?", [series_id]).fetchone()[0]
    if stored is None:
        return
    stored = pd.Timestamp(stored).normalize()
    if pd.Timestamp(meta['last_observation_date']).normalize() > stored:
        print(f'[runtime] {source}_{series_id}: registry date {meta["last_observation_date"]} is past stored '
              f'data {stored:%Y-%m-%d}; fetching from the stored date')
        meta['last_observation_date'] = stored.strftime('%Y-%m-%d')


# ── futures bars: drop partial sessions, re-take the last stored bar ────────
# Commodity futures (CL=F, GC=F, NG=F, CT=F, ...) trade overnight, from about
# 6 pm ET the evening before. When the nightly job runs at 2-3 am ET, Yahoo
# already has a bar for that day, covering only a few hours of overnight
# trading, so the update saved it as that day's "close" (Dec 11: WTI 78.87
# against a 77.20 settle). update_series only replaces stored bars when the
# fetch also brings a later date, so with no session after it (the Saturday
# run, the day after a holiday) the partial bar stayed for good.
FUTURES_SUFFIXES = ('=F', '.NYM', '.CMX', '.CBT', '.CME', '.NYB')
FUTURES_SESSION_END_HOUR_ET = 18     # a bar dated today is final once its session ends


def _is_futures(symbol):
    return isinstance(symbol, str) and symbol.upper().endswith(FUTURES_SUFFIXES)


def drop_partial_futures_bars(df, now_et=None):
    """Drop the bars of a futures session that is still trading: any bar dated
    after today (ET), and today's bar before 6 pm ET."""
    if df is None or df.empty:
        return df
    now_et = now_et if now_et is not None else pd.Timestamp.now(tz='US/Eastern')
    dates = pd.to_datetime(df['date'] if 'date' in df.columns else df.index)
    if getattr(dates, 'tz', None) is not None:
        dates = dates.tz_convert('US/Eastern').tz_localize(None)
    days = pd.DatetimeIndex(dates).normalize()
    today = now_et.tz_localize(None).normalize()
    partial = days > today
    if now_et.hour < FUTURES_SESSION_END_HOUR_ET:
        partial = partial | (days == today)
    return df.loc[~partial] if partial.any() else df


def _stored_max_date(series_id, table='prices_daily', idc='ticker'):
    store = STATE.get('store')
    if store is None or not store.ensure_table(table) or not store.local_exists(table):
        return None
    stored = store.cursor().execute(f"SELECT max(date) FROM {_q(table)} WHERE {_q(idc)} = ?", [series_id]).fetchone()[0]
    return None if stored is None else pd.Timestamp(stored).normalize()


def _refetch_last_futures_bar(self, series_id, source):
    """For continuous futures (=F), start the update one day before the last
    stored bar. That bar then counts as new, so update_series saves the fresh
    copy over the stored one (keep='last') even when no later session exists.
    Only for =F: an expired dated contract would otherwise never be marked
    empty and retired."""
    if source != 'yahoo' or not (isinstance(series_id, str) and series_id.upper().endswith('=F')):
        return
    meta = self.metadata.get(f'yahoo_price_{series_id}')
    if not meta or not meta.get('last_observation_date'):
        return
    stored = _stored_max_date(series_id)
    if stored is None:
        return
    meta['last_observation_date'] = (stored - pd.Timedelta(days=1)).strftime('%Y-%m-%d')


def make_update_patches(DataUpdateManager):
    orig, orig_multi = DataUpdateManager.update_series, DataUpdateManager.update_series_multiple

    def update_series(self, *args, **kwargs):
        series_id = kwargs.get('series_id', args[0] if args else None)
        source = kwargs.get('source', args[1] if len(args) > 1 else None)
        if _past_deadline(source):
            _SKIPPED.add(series_id)
            STATE['skipped'] = len(_SKIPPED)
            return self.storage.load_df(series_id)
        STATE['attempted'] += 1
        try:
            _clamp_to_stored(self, series_id, source)
        except Exception as e:     # a check, never a reason to skip the update
            print(f'[runtime] stored-date check failed for {series_id}: {e}')
        try:
            _refetch_last_futures_bar(self, series_id, source)
        except Exception as e:     # same: never a reason to skip the update
            print(f'[runtime] futures last-bar refetch setup failed for {series_id}: {e}')
        try:
            return orig(self, *args, **kwargs)
        except DailyCapReached as e:
            print(f'[runtime] {e} - skipping {series_id}')
            _SKIPPED.add(series_id)
            STATE['skipped'] = len(_SKIPPED)
            return self.storage.load_df(series_id)

    def update_series_multiple(self, *args, **kwargs):
        if _past_deadline():
            print('[runtime] time budget used - skipping multi-series update')
            return None
        return orig_multi(self, *args, **kwargs)

    DataUpdateManager.update_series = update_series
    DataUpdateManager.update_series_multiple = update_series_multiple


# ── 5. Small fixes ──────────────────────────────────────────────────────────
def make_loader_patch(DataLoader):
    orig = DataLoader.__init__

    def __init__(self, *args, **kwargs):
        kwargs['pause_seconds'] = 0
        orig(self, *args, **kwargs)
    DataLoader.__init__ = __init__

    orig_load = DataLoader.load_symbol

    def load_symbol(self, symbol, *args, **kwargs):
        df = orig_load(self, symbol, *args, **kwargs)
        source = kwargs.get('source', args[0] if args else None)
        api_load = kwargs.get('api_load', args[2] if len(args) > 2 else True)
        if source == 'yahoo' and api_load and _is_futures(symbol):
            df = drop_partial_futures_bars(df)
        return df
    DataLoader.load_symbol = load_symbol


def patch_plotly_cdn():
    sys.path.insert(0, str(settings.TOOLS_DIR))
    import chart_viz_plotly as cvp
    cvp.get_plotly_js_inline = lambda: cvp.PLOTLY_JS_CDN


def patch_screener_paths():
    """The dashboard looks for screener CSVs under SPY's last bar date, but the
    screeners name them with the runner's clock. After midnight those differ
    (Dec 4: "No screener CSVs found for 2026-12-03"), so fall back to today's
    file from this run when the data-date file doesn't exist."""
    import os
    import run_screener as rs
    if getattr(rs._source_path, '_cloud_patched', False):
        return
    orig = rs._source_path

    def _source_path(data_date, key):
        path = orig(data_date, key)
        if not os.path.exists(path):
            alt = orig(pd.Timestamp.now().strftime('%Y-%m-%d'), key)
            if os.path.exists(alt):
                return alt
        return path
    _source_path._cloud_patched = True
    rs._source_path = _source_path


def patch_registry_tools(memory):
    sys.path.insert(0, str(settings.TOOLS_DIR))
    import registry_tools as rt
    rt.load_registry = lambda path=None, *a, **k: memory.registry
    rt.save_registry = lambda reg, path=None, *a, **k: memory.registry.update(reg)


# ── install ─────────────────────────────────────────────────────────────────
def install(store, job, registry):
    for p in (settings.AUTOMATION_DIR, settings.TOOLS_DIR):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    import a1_backtest_data as a1

    spec = settings.JOBS[job]
    STATE['job'] = job
    STATE['store'] = store
    STATE['deadline'] = time.time() + spec['budget_min'] * 60
    reserve = min(spec.get('yahoo_reserve_min', 0), spec['budget_min'] * 0.25)   # short manual budgets keep most for Yahoo
    STATE['yahoo_deadline'] = STATE['deadline'] - reserve * 60
    memory = MemoryJSON(registry, spec['sources'])

    make_storage_patches(a1.DataStorage, store)
    make_json_patches(a1.JSONIOManager, memory)
    make_key_patches(a1.APIKeyManager)
    make_update_patches(a1.DataUpdateManager)
    make_loader_patch(a1.DataLoader)
    patch_yfinance()
    patch_ticker_cache()
    patch_plotly_cdn()
    patch_registry_tools(memory)
    if 'dashboard' in spec.get('steps', []):
        patch_screener_paths()

    # registry JSON on disk for code that reads the file directly (dashboard)
    settings.METADATA_DIR.mkdir(parents=True, exist_ok=True)
    write_registry_snapshot(memory)
    if not settings.KEY_TRACKER_JSON.exists():      # a0_data_update copies it to History at start
        settings.KEY_TRACKER_JSON.write_text('{}', encoding='utf-8')
    return memory


def write_registry_snapshot(memory):
    memory.finalize()
    settings.REGISTRY_JSON.write_text(json.dumps(memory.registry, default=str), encoding='utf-8')
