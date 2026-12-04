"""Fill missing trading days inside each ticker's stored daily price history.

The update step only moves forward: each ticker is fetched from its last stored
date (minus a 5-day overlap) to today. A session missing *inside* the history
(a failed night, a partial seed) is never fetched again. This step finds those
holes and fills them.

How
1. Calendar = the dates SPY has in prices_daily (US sessions).
2. A hole is a calendar date between a ticker's first and last stored date with
   no row for that ticker, and not already tried (remote.gap_repair_log).
3. One Yahoo request per ticker covers its oldest to newest hole (+/- 7 days).
   Stored bars were adjusted when they were fetched; a fresh fetch is adjusted
   as of today (splits, dividends since). Each fetched bar is rescaled by the
   median stored/fetched close on the overlapping days, so filled bars match
   their neighbours.
4. Only rows for hole dates are inserted; nothing stored is changed. Every hole
   tried is logged, filled or not (a thin stock that didn't trade that day has
   no bar), so it isn't requested again.

Holes are worked most-holes-first within a time budget; whatever is left goes
first next time. Runs as step `repair` of the daily job (after `update`).
"""
import datetime as dt
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd

from . import settings
from .runtime import _prepare_rows, _q

TABLE, IDC = 'prices_daily', 'ticker'
SPEC = settings.DATASETS['A. Bars/18. 1-Day Bars']
LOG = 'gap_repair_log'
PRICE_COLS = ('open', 'high', 'low', 'close')


def _holes(con, since):
    """DataFrame (ticker, d) of untried missing sessions."""
    con.execute(f"""CREATE OR REPLACE TEMP TABLE _cal AS
        SELECT DISTINCT date::DATE AS d FROM main.{_q(TABLE)} WHERE ticker = 'SPY' AND date::DATE >= ?""", [since])
    # the last calendar day may be a session that hasn't been fetched for everyone yet
    con.execute("DELETE FROM _cal WHERE d = (SELECT max(d) FROM _cal)")
    tried = f"remote.{LOG}" if _remote_has(con, LOG) else None
    tried_sql = f"AND NOT EXISTS (SELECT 1 FROM {tried} t WHERE t.ticker = s.ticker AND t.d = c.d)" if tried else ''
    return con.execute(f"""
        WITH have AS (SELECT DISTINCT ticker, date::DATE AS d FROM main.{_q(TABLE)} WHERE date::DATE >= ?),
             span AS (SELECT ticker, min(d) AS f, max(d) AS l FROM have GROUP BY 1)
        SELECT s.ticker, c.d
        FROM span s JOIN _cal c ON c.d > s.f AND c.d < s.l
        LEFT JOIN have h ON h.ticker = s.ticker AND h.d = c.d
        WHERE h.ticker IS NULL {tried_sql}""", [since]).df()


def _remote_has(con, table):
    return bool(con.execute("SELECT count(*) FROM duckdb_tables() WHERE database_name = 'remote' AND table_name = ?",
                            [table]).fetchone()[0])


def _fetch(ticker, start, end):
    import yfinance as yf
    df = yf.Ticker(ticker).history(start=start, end=end, interval='1d', auto_adjust=True)
    if df is None or df.empty:
        return None
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    df.index.name = 'date'
    df.columns = [c.lower() for c in df.columns]
    return df


def _rescale(fetched, stored):
    """Bring a fresh fetch onto the stored series' adjustment basis."""
    both = stored[['close']].join(fetched[['close']], how='inner', lsuffix='_s', rsuffix='_f').dropna()
    both = both[(both['close_f'] > 0) & (both['close_s'] > 0)]
    if both.empty:
        return fetched, None
    k = float((both['close_s'] / both['close_f']).median())
    out = fetched.copy()
    if abs(k - 1) > 1e-6:
        for c in PRICE_COLS:
            if c in out:
                out[c] = out[c] * k
        if 'volume' in out and abs(k - 1) > 0.05:      # a split since then: volume scales the other way
            out['volume'] = out['volume'] / k
    return out, k


def run(store, budget_min=25, since='1990-01-01', workers=6):
    t0 = time.time()
    deadline = t0 + budget_min * 60
    con = store.con
    if not store.ensure_table(TABLE):
        logging.info('[repair] no prices_daily table')
        return dict(tickers=0)

    holes = _holes(con, since)
    if holes.empty:
        logging.info('[repair] no missing sessions')
        return dict(tickers=0, holes=0)
    holes['d'] = pd.to_datetime(holes['d'])
    per = holes.groupby('ticker')['d'].agg(['min', 'max', 'count']).sort_values('count', ascending=False)
    logging.info(f'[repair] {len(holes):,} missing sessions across {len(per):,} tickers since {since}; '
                 f'budget {budget_min} min')

    want_by = holes.groupby('ticker')['d'].apply(set).to_dict()
    tried_rows, filled_rows, done, errors = [], 0, 0, 0
    staged = f'_new_{TABLE}'

    def work(ticker, lo, hi):
        start = (lo - pd.Timedelta(days=10)).strftime('%Y-%m-%d')
        end = (hi + pd.Timedelta(days=10)).strftime('%Y-%m-%d')
        return _fetch(ticker, start, end)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {}
        it = iter(per.itertuples())
        def submit_next():
            for r in it:
                if time.time() > deadline:
                    return False
                futs[ex.submit(work, r.Index, r.min, r.max)] = r
                return True
            return False
        for _ in range(workers * 2):
            if not submit_next():
                break
        while futs:
            fut = next(as_completed(list(futs)))
            r = futs.pop(fut)
            ticker = r.Index
            want = want_by[ticker]
            filled = set()
            try:
                df = fut.result()
            except Exception as e:
                df, errors = None, errors + 1
                logging.info(f'[repair] {ticker}: {type(e).__name__}: {str(e)[:120]}')
            if df is not None:
                with store.lock:
                    stored = con.execute(f"""SELECT date::TIMESTAMP AS date, close FROM main.{_q(TABLE)}
                        WHERE ticker = ? AND date BETWEEN ? AND ?""",
                        [ticker, r.min - pd.Timedelta(days=12), r.max + pd.Timedelta(days=12)]).df()
                stored = stored.set_index(pd.to_datetime(stored['date']).dt.normalize())[['close']]
                df, k = _rescale(df, stored)
                add = df[df.index.isin(want)]
                if not add.empty:
                    rows = _prepare_rows(SPEC, ticker, add)
                    with store.lock:
                        if not store.local_exists(staged):
                            con.execute(f"CREATE TABLE {_q(staged)} AS SELECT * FROM {_q(TABLE)} LIMIT 0")
                        for c in list(rows.columns):
                            if c not in store.local_columns(TABLE):
                                rows = rows.drop(columns=[c])     # don't widen the table from a repair
                        con.register('_rows', rows)
                        con.execute(f"INSERT INTO {_q(TABLE)} BY NAME SELECT * FROM _rows")
                        con.execute(f"INSERT INTO {_q(staged)} BY NAME SELECT * FROM _rows")
                        con.unregister('_rows')
                        store.mark_touched(TABLE, ticker)
                    filled = set(add.index)
                    filled_rows += len(add)
            now = dt.datetime.now(dt.timezone.utc)
            tried_rows += [(ticker, d.date(), d in filled, now) for d in want]
            done += 1
            if done % 500 == 0:
                logging.info(f'[repair] {done:,}/{len(per):,} tickers, {filled_rows:,} sessions filled')
            submit_next()

    added = store.sync()
    if tried_rows:
        log = pd.DataFrame(tried_rows, columns=['ticker', 'd', 'filled', 'tried_at'])
        with store.lock:
            con.execute(f"""CREATE TABLE IF NOT EXISTS remote.{LOG} (
                ticker VARCHAR, d DATE, filled BOOLEAN, tried_at TIMESTAMP)""")
            con.register('_log', log)
            con.execute(f"INSERT INTO remote.{LOG} SELECT * FROM _log")
            con.unregister('_log')
    left = len(per) - done
    summary = dict(tickers_with_holes=int(len(per)), tickers_done=done, tickers_left=int(left),
                   sessions_missing=int(len(holes)), sessions_filled=int(filled_rows), rows_synced=int(added),
                   fetch_errors=errors, minutes=round((time.time() - t0) / 60, 1))
    logging.info(f'[repair] {summary}')
    return summary
