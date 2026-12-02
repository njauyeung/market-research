"""One-time upload of the Parquet data and the series registry to MotherDuck.

Run on the Mac (MotherDuck can't be reached from GitHub until the data is there):

    pip install duckdb python-dotenv pandas pyarrow
    python cloud/seed_motherduck.py ~/Downloads/market-research-parquet \
        "~/Library/CloudStorage/OneDrive-Personal/Work/0. Financial Research/02. Inputs/0. Metadata/series_registry.json"

Reads MOTHERDUCK_TOKEN from the environment or from a .env file in the current
folder or the repo root. Creates database `market_research` with one table per
dataset folder plus `series_registry`. Safe to re-run: tables already uploaded are skipped (add --force to
replace them).
"""
import json
import os
import sys
from pathlib import Path

import duckdb
import pandas as pd

try:
    from dotenv import load_dotenv
    load_dotenv(Path.cwd() / '.env')
    load_dotenv(Path(__file__).resolve().parent.parent / '.env')
except ImportError:
    pass

DB = os.environ.get('MOTHERDUCK_DB', 'market_research')
CORE = ['series_id', 'source', 'type', 'frequency', 'first_observation_date', 'last_observation_date',
        'last_pull_rows', 'last_updated', 'status', 'last_error', 'consecutive_empty_pulls']


def registry_frame(path):
    r = json.load(open(path, encoding='utf-8'))
    rows = []
    for uid, v in r.items():
        row = {'uid': uid, **{k: v.get(k) for k in CORE}}
        if not row['last_error'] and v.get('error'):
            row['last_error'] = v.get('error')
        extra = {k: v[k] for k in v if k not in CORE + ['storage_path', 'error', 'uid']}
        row['params'] = json.dumps(extra) if extra else None
        rows.append(row)
    df = pd.DataFrame(rows, columns=['uid'] + CORE + ['params'])
    for c in ['first_observation_date', 'last_observation_date']:
        df[c] = pd.to_datetime(df[c], errors='coerce').dt.date
    df['last_updated'] = pd.to_datetime(df['last_updated'], errors='coerce')
    df['last_pull_rows'] = pd.to_numeric(df['last_pull_rows'], errors='coerce')
    df['consecutive_empty_pulls'] = pd.to_numeric(df['consecutive_empty_pulls'], errors='coerce').fillna(0).astype('int64')
    df['last_error'] = df['last_error'].astype('string')
    return df


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    parquet_dir = Path(os.path.expanduser(sys.argv[1]))
    registry_path = Path(os.path.expanduser(sys.argv[2]))
    if not os.environ.get('MOTHERDUCK_TOKEN'):
        sys.exit('MOTHERDUCK_TOKEN is not set (add it to .env)')
    os.environ['motherduck_token'] = os.environ['MOTHERDUCK_TOKEN']

    con = duckdb.connect('md:')
    con.execute(f'CREATE DATABASE IF NOT EXISTS {DB}')
    con.execute(f'USE {DB}')

    ids = {'prices_daily': 'ticker', 'prices_5min': 'ticker', 'prices_1min': 'ticker',
           'options_chain': 'file_id', 'fundamentals': 'ticker', 'insiders': 'ticker'}
    force = '--force' in sys.argv
    existing = {r[0] for r in con.execute('SELECT table_name FROM information_schema.tables '
                                          'WHERE table_catalog = current_database()').fetchall()}
    for d in sorted(p for p in parquet_dir.iterdir() if p.is_dir() and not p.name.startswith('_')):
        files = sorted(d.glob('*.parquet'))
        if not files:
            continue
        if d.name in existing and not force:
            print(f'skipping {d.name} (already uploaded; use --force to redo)')
            continue
        src = f"read_parquet('{d}/*.parquet', union_by_name=true)"
        cols = [r[0] for r in con.execute(f'DESCRIBE SELECT * FROM {src}').fetchall()]
        # the cloud runtime keys every time series on a column named `date`;
        # the intraday bars were saved with `time`, so rename it on the way in
        select = 'SELECT *'
        if 'date' not in cols and 'time' in cols:
            select = 'SELECT * EXCLUDE ("time"), "time" AS date'
            cols.append('date')
        idc = ids.get(d.name)
        order = f'ORDER BY "{idc}", date' if idc and 'date' in cols else ''
        print(f'uploading {d.name} ({len(files)} files)...', flush=True)
        con.execute(f'CREATE OR REPLACE TABLE {d.name} AS {select} FROM {src} {order}')
        n = con.execute(f'SELECT count(*) FROM {d.name}').fetchall()[0][0]
        print(f'  {d.name}: {n:,} rows')

    reg = registry_frame(registry_path)
    con.register('_reg', reg)
    con.execute('CREATE OR REPLACE TABLE series_registry AS SELECT * FROM _reg')
    print(f'series_registry: {len(reg):,} series')
    print(f'done - database md:{DB}')


if __name__ == '__main__':
    main()
