"""Test: today's bar for many tickers per request via Yahoo's multi-symbol quote.

The chart endpoint the pipeline uses needs one request per ticker (~7,900 a day).
Yahoo's quote endpoint returns the current session's open/high/low/price/volume
for many symbols in one request. This test pulls every Yahoo price ticker in
batches, saves each batch result to `quote_snapshots` (snapshot_date, symbol, ...)
so the batches line up as a daily time series, and compares the result with
the bars the regular update stored for the same day.

Results go to the `quote_test_results` table and the run log. Nothing in the
existing pipeline depends on this yet.
"""
import datetime as dt
import logging
import time

import pandas as pd

from .ratelimit import LIMITERS

QUOTE_URL = 'https://query1.finance.yahoo.com/v7/finance/quote'
BATCH_SIZE = 50
FIELDS = ['symbol', 'regularMarketOpen', 'regularMarketDayHigh', 'regularMarketDayLow',
          'regularMarketPrice', 'regularMarketVolume', 'regularMarketPreviousClose',
          'regularMarketTime', 'marketState', 'quoteType', 'currency', 'exchange']


def run(store, batch_size=BATCH_SIZE):
    from yfinance.data import YfData
    yd = YfData()
    reg = store.con.execute(
        "SELECT series_id FROM remote.series_registry WHERE source = 'yahoo' AND type = 'price'").fetchall()
    symbols = sorted({r[0] for r in reg})
    snapshot_date = dt.datetime.now(dt.timezone.utc).date()
    rows, failures, t0 = [], 0, time.time()

    for i in range(0, len(symbols), batch_size):
        batch = symbols[i:i + batch_size]
        try:
            # YfData.get_raw_json goes through the patched _make_request, so the
            # shared Yahoo limiter and 429 backoff apply here too
            data = yd.get_raw_json(QUOTE_URL, params={'symbols': ','.join(batch), 'fields': ','.join(FIELDS)})
            for q in (data.get('quoteResponse') or {}).get('result') or []:
                rows.append({f: q.get(f) for f in FIELDS} | {'batch': i // batch_size})
        except Exception as e:
            failures += 1
            logging.warning(f'[quote_test] batch {i // batch_size} failed: {type(e).__name__}: {e}')

    seconds = round(time.time() - t0, 1)
    requests = (len(symbols) + batch_size - 1) // batch_size
    if not rows:
        logging.warning(f'[quote_test] no quotes returned ({failures}/{requests} batches failed)')
        _save_result(store, snapshot_date, len(symbols), 0, requests, failures, seconds, None)
        return

    df = pd.DataFrame(rows)
    df.insert(0, 'snapshot_date', snapshot_date)
    df['regularMarketTime'] = pd.to_datetime(df['regularMarketTime'], unit='s', errors='coerce')
    with store.lock:
        store.con.register('_q', df)
        store.con.execute("CREATE TABLE IF NOT EXISTS remote.quote_snapshots AS SELECT * FROM _q LIMIT 0")
        store.con.execute("DELETE FROM remote.quote_snapshots WHERE snapshot_date = ?", [snapshot_date])
        store.con.execute("INSERT INTO remote.quote_snapshots BY NAME SELECT * FROM _q")

        # compare with the bars stored by the regular update for the quote's own session date
        match = None
        if store.local_exists('prices_daily'):
            cmp = store.con.execute("""
                SELECT count(*) AS compared,
                       avg(CASE WHEN abs(p.close - q.regularMarketPrice) <= 0.01 * abs(p.close) THEN 1 ELSE 0 END) AS close_within_1pct,
                       avg(CASE WHEN p.volume > 0 AND abs(p.volume - q.regularMarketVolume) <= 0.05 * p.volume THEN 1 ELSE 0 END) AS volume_within_5pct
                FROM _q q JOIN prices_daily p
                  ON p.ticker = q.symbol AND CAST(p.date AS DATE) = CAST(q.regularMarketTime AS DATE)
            """).fetchall()[0]
            match = dict(compared=cmp[0], close_within_1pct=cmp[1], volume_within_5pct=cmp[2])
        store.con.unregister('_q')

    logging.info(f'[quote_test] {len(df):,}/{len(symbols):,} quotes in {requests} requests, {seconds}s; vs stored bars: {match}')
    _save_result(store, snapshot_date, len(symbols), len(df), requests, failures, seconds, match)


def _save_result(store, snapshot_date, symbols, quotes, requests, failures, seconds, match):
    match = match or {}
    with store.lock:
        store.con.execute("""CREATE TABLE IF NOT EXISTS remote.quote_test_results (
            snapshot_date DATE, symbols BIGINT, quotes_returned BIGINT, requests BIGINT,
            failed_requests BIGINT, seconds DOUBLE, compared BIGINT,
            close_within_1pct DOUBLE, volume_within_5pct DOUBLE)""")
        store.con.execute("INSERT INTO remote.quote_test_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            snapshot_date, symbols, quotes, requests, failures, seconds,
            match.get('compared'), match.get('close_within_1pct'), match.get('volume_within_5pct')])
