"""Read-only freshness audit of the MotherDuck database.

python -m cloud.audit [--out audit.json]

Checks, for every dataset table, how far each series' stored data reaches
compared with the last completed US trading session, compares that with what
series_registry says (the update step starts each fetch from the registry's
last_observation_date, so a registry date later than the stored data would
leave a hole that is never re-fetched), and looks for missing trading days in
recent price history. Prints a summary and writes it as JSON. Writes nothing
to the database.
"""
import argparse
import datetime as dt
import json
import os
import sys

import duckdb
import pandas as pd

from . import settings

try:
    from dotenv import load_dotenv
    load_dotenv(settings.REPO_ROOT / '.env')
except ImportError:
    pass


def _q(n):
    return '"' + str(n).replace('"', '""') + '"'


def _dt(expr, dtype):
    """SQL turning a date column into a DATE whatever it was stored as."""
    if dtype in ('DOUBLE', 'BIGINT', 'INTEGER', 'FLOAT', 'HUGEINT'):
        # epoch seconds, milliseconds or nanoseconds
        return (f"CASE WHEN {expr} > 1e17 THEN to_timestamp({expr} / 1e9) WHEN {expr} > 1e11 "
                f"THEN to_timestamp({expr} / 1e3) ELSE to_timestamp({expr}) END::DATE")
    if dtype == 'VARCHAR':
        return f"try_cast({expr} AS DATE)"
    return f"{expr}::DATE"


def connect():
    token = os.environ.get('MOTHERDUCK_TOKEN') or os.environ.get('motherduck_token')
    if token:
        os.environ['motherduck_token'] = token
        return duckdb.connect(f"md:{settings.MOTHERDUCK_DB}"), f"md:{settings.MOTHERDUCK_DB}"
    return duckdb.connect(str(settings.LOCAL_DB), read_only=True), str(settings.LOCAL_DB)


def last_session(con):
    """Last completed US session = the latest date SPY has in prices_daily that is
    before today (Toronto), cross-checked with the weekday calendar."""
    now = pd.Timestamp.now(tz='America/Toronto')
    today = now.normalize().tz_localize(None)
    # a weekday's session counts as complete from 6 pm Toronto (bars settle after the close)
    if today.weekday() < 5 and now.hour >= 18:
        return today, today
    return today, today - pd.offsets.BDay(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=str(settings.OUTPUTS_DIR / 'audit.json'))
    args = ap.parse_args()

    con, label = connect()
    db = con.execute("SELECT current_database()").fetchone()[0]
    tables = {r[0] for r in con.execute(
        "SELECT table_name FROM duckdb_tables() WHERE database_name = current_database()").fetchall()}
    today, expected = last_session(con)
    out = dict(database=label, generated=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
               today_toronto=str(today.date()), expected_last_session=str(expected.date()),
               tables={}, registry={}, gaps={}, runs=[])

    # ── per table: distribution of each series' latest stored date ──────────
    for folder, spec in settings.DATASETS.items():
        t, idc = spec['table'], spec['id']
        if t not in tables:
            out['tables'][t] = dict(missing=True)
            continue
        dtype = con.execute("SELECT data_type FROM duckdb_columns() WHERE database_name = current_database() "
                            "AND table_name = ? AND column_name = 'date'", [t]).fetchone()
        dtype = dtype[0] if dtype else None
        try:
            df = con.execute(f"""SELECT {_q(idc)} AS id, {_dt('max(date)', dtype)} AS last,
                                        count(*) AS n FROM {_q(t)} GROUP BY 1""").df()
        except Exception as e:
            out['tables'][t] = dict(error=f'{type(e).__name__}: {e}', date_type=dtype)
            print(f"{t:20s} ERROR {e}")
            continue
        df['last'] = pd.to_datetime(df['last'])
        lag = (expected - df['last']).dt.days
        dist = df['last'].dt.strftime('%Y-%m-%d').value_counts().sort_index(ascending=False).head(8)
        out['tables'][t] = dict(
            date_type=dtype, series=int(len(df)), rows=int(df['n'].sum()),
            max_date=str(df['last'].max().date()) if len(df) else None,
            at_expected=int((df['last'] >= expected).sum()),
            behind_1_5d=int(((lag > 0) & (lag <= 5)).sum()),
            behind_6_30d=int(((lag > 5) & (lag <= 30)).sum()),
            behind_30d_plus=int((lag > 30).sum()),
            top_last_dates=dist.to_dict())
        print(f"{t:20s} series={len(df):>6,} max={out['tables'][t]['max_date']} "
              f"at_expected={out['tables'][t]['at_expected']:,} 1-5d={out['tables'][t]['behind_1_5d']:,} "
              f"6-30d={out['tables'][t]['behind_6_30d']:,} 30d+={out['tables'][t]['behind_30d_plus']:,}")

    # ── registry vs stored data ─────────────────────────────────────────────
    if 'series_registry' in tables:
        reg = con.execute("SELECT * FROM series_registry").df()
        reg['last_observation_date'] = pd.to_datetime(reg['last_observation_date'], errors='coerce')
        by_src = {}
        for src, g in reg.groupby('source'):
            st = g['status'].fillna('none').value_counts().to_dict()
            lag = (expected - g['last_observation_date']).dt.days
            by_src[src] = dict(series=int(len(g)), status=st,
                               reg_at_expected=int((g['last_observation_date'] >= expected).sum()),
                               reg_behind_1_5d=int(((lag > 0) & (lag <= 5)).sum()),
                               reg_max=str(g['last_observation_date'].max())[:10],
                               with_error=int(g['last_error'].notna().sum()))
        out['registry']['by_source'] = by_src
        # registry ahead of stored data (hole that the next fetch would skip over)
        mism = {}
        src_table = {'yahoo': 'prices_daily', 'fred': 'economic', 'bls': 'economic', 'boc': 'economic',
                     'options_chain': 'options_chain', 'implied_volatility': 'implied_volatility',
                     'cftc': 'cftc_cot', 'usda': 'usda', 'eia': 'energy', 'jodi': 'energy'}
        for src, t in src_table.items():
            if t not in tables:
                continue
            idc = next(v['id'] for v in settings.DATASETS.values() if v['table'] == t)
            g = reg[reg['source'] == src][['series_id', 'last_observation_date', 'status']]
            dtype = out['tables'].get(t, {}).get('date_type')
            stored = con.execute(f"SELECT {_q(idc)} AS series_id, {_dt('max(date)', dtype)} AS stored FROM {_q(t)} GROUP BY 1").df()
            m = g.merge(stored, on='series_id', how='left')
            m['stored'] = pd.to_datetime(m['stored'])
            ahead = m[m['last_observation_date'] > m['stored'] + pd.Timedelta(days=3)]
            nodata = m[m['stored'].isna()]
            mism[src] = dict(registry_ahead_of_data=int(len(ahead)), registry_without_data=int(len(nodata)),
                             examples=[f"{r.series_id} reg={str(r.last_observation_date)[:10]} data={str(r.stored)[:10]}"
                                       for r in ahead.head(8).itertuples()])
        out['registry']['vs_data'] = mism
        for s, d in by_src.items():
            print(f"registry {s:18s} n={d['series']:>6,} at_expected={d['reg_at_expected']:,} "
                  f"max={d['reg_max']} status={d['status']}")
        for s, d in mism.items():
            print(f"registry vs data {s:18s} ahead={d['registry_ahead_of_data']:,} "
                  f"no_data={d['registry_without_data']:,} {d['examples'][:3]}")

    # ── missing sessions in the last 60 trading days (prices_daily) ─────────
    if 'prices_daily' in tables:
        cal = con.execute("""SELECT DISTINCT date::DATE AS d FROM prices_daily WHERE ticker='SPY'
                             AND date >= current_date - INTERVAL 100 DAY ORDER BY 1""").df()['d']
        cal = pd.to_datetime(cal).tolist()[-60:]
        bdays = pd.bdate_range(cal[0], expected) if cal else []
        spy_missing = [str(d.date()) for d in bdays if d not in set(cal)]
        if cal:
            con.register('_cal', pd.DataFrame({'d': [c.date() for c in cal]}))
            gaps = con.execute("""
                WITH recent AS (SELECT ticker, date::DATE AS d FROM prices_daily WHERE date::DATE >= (SELECT min(d) FROM _cal)),
                     span AS (SELECT ticker, min(d) AS f, max(d) AS l, count(DISTINCT d) AS have FROM recent GROUP BY 1)
                SELECT s.ticker, s.have, (SELECT count(*) FROM _cal c WHERE c.d BETWEEN s.f AND s.l) AS should
                FROM span s""").df()
            # which sessions are missing, counted over tickers that traded before and after them
            per_day = con.execute("""
                WITH recent AS (SELECT DISTINCT ticker, date::DATE AS d FROM prices_daily WHERE date::DATE >= (SELECT min(d) FROM _cal)),
                     span AS (SELECT ticker, min(d) AS f, max(d) AS l FROM recent GROUP BY 1)
                SELECT c.d, count(*) AS tickers_missing
                FROM span s JOIN _cal c ON c.d BETWEEN s.f AND s.l
                LEFT JOIN recent r ON r.ticker = s.ticker AND r.d = c.d
                WHERE r.ticker IS NULL GROUP BY 1 ORDER BY 1""").df()
            out['gaps_by_date'] = {str(r.d)[:10]: int(r.tickers_missing) for r in per_day.itertuples()}
            print('missing by date:', out['gaps_by_date'])
            # tickers whose data stops before the last session even though they traded recently
            lastd = con.execute("""SELECT max(date)::DATE AS l, ticker FROM prices_daily GROUP BY 2""").df()
            lastd['l'] = pd.to_datetime(lastd['l'])
            out['last_date_hist'] = lastd['l'].dt.strftime('%Y-%m-%d').value_counts().sort_index(ascending=False).head(12).to_dict()
            print('last stored date per ticker:', out['last_date_hist'])
            gaps['missing'] = gaps['should'] - gaps['have']
            g = gaps[gaps['missing'] > 0].sort_values('missing', ascending=False)
            out['gaps'] = dict(window_start=str(cal[0].date()), spy_missing_weekdays=spy_missing,
                               tickers_with_holes=int(len(g)), holes_total=int(g['missing'].sum()),
                               worst=[f"{r.ticker}:{r.missing}" for r in g.head(15).itertuples()])
            print(f"gaps since {cal[0].date()}: SPY missing weekdays={spy_missing} "
                  f"tickers with holes={len(g):,} worst={out['gaps']['worst'][:8]}")

    if 'run_log' in tables:
        rl = con.execute("""SELECT run_id, job, started_at, finished_at, status, series_attempted,
                                   series_skipped_budget, rows_added FROM run_log ORDER BY started_at DESC LIMIT 12""").df()
        out['runs'] = json.loads(rl.to_json(orient='records', date_format='iso'))
        print(rl.to_string(index=False))

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, 'w') as f:
        json.dump(out, f, indent=1, default=str)
    summ = os.environ.get('GITHUB_STEP_SUMMARY')
    if summ:
        with open(summ, 'a') as f:
            f.write('```json\n' + json.dumps(out, indent=1, default=str)[:60000] + '\n```\n')


if __name__ == '__main__':
    main()
