"""DuckDB / MotherDuck storage for the cloud runtime.

Layout
- remote: MotherDuck database `market_research` (or a local .duckdb file when no
  MOTHERDUCK_TOKEN is set). Holds every dataset table, `series_registry`,
  `api_usage`, `run_log` and `quote_snapshots`.
- work:   a DuckDB file on the runner's disk. The run copies the tables it needs
  into it once, reads and writes locally (thousands of small per-ticker reads),
  then pushes only the new or changed rows back to the remote in one go.
"""
import json
import os
import threading
import datetime as dt

import duckdb
import pandas as pd

from . import settings

REGISTRY_CORE = ['series_id', 'source', 'type', 'frequency', 'first_observation_date',
                 'last_observation_date', 'last_pull_rows', 'last_updated', 'status',
                 'last_error', 'consecutive_empty_pulls']


def _q(name):
    return '"' + str(name).replace('"', '""') + '"'


class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self._local = threading.local()
        settings.WORK_DB.parent.mkdir(parents=True, exist_ok=True)
        if settings.WORK_DB.exists():
            settings.WORK_DB.unlink()
        self.con = duckdb.connect(str(settings.WORK_DB))
        self.con.execute("SET preserve_insertion_order=false")

        token = os.environ.get('MOTHERDUCK_TOKEN') or os.environ.get('motherduck_token')
        if token:
            os.environ['motherduck_token'] = token
            self.con.execute(f"ATTACH 'md:{settings.MOTHERDUCK_DB}' AS remote")
            self.remote_label = f'MotherDuck md:{settings.MOTHERDUCK_DB}'
        else:
            settings.LOCAL_DB.parent.mkdir(parents=True, exist_ok=True)
            self.con.execute(f"ATTACH '{settings.LOCAL_DB}' AS remote")
            self.remote_label = f'local file {settings.LOCAL_DB}'
        print(f'[db] remote = {self.remote_label}')

        self.touched = {}          # table -> set of ids written this run
        self.overlap = {}          # table -> {id: cutoff}: remote rows after cutoff are replaced
        self.copied = set()        # tables copied into the work db
        self._ensure_remote_meta_tables()

    # ── connections ────────────────────────────────────────────────────────
    def cursor(self):
        """One cursor per thread (a DuckDB connection is not shared across threads)."""
        cur = getattr(self._local, 'cur', None)
        if cur is None:
            cur = self.con.cursor()
            self._local.cur = cur
        return cur

    def remote_tables(self):
        rows = self.con.execute(
            "SELECT table_name FROM duckdb_tables() WHERE database_name = 'remote'").fetchall()
        return {r[0] for r in rows}

    def _ensure_remote_meta_tables(self):
        with self.lock:
            self.con.execute("""CREATE TABLE IF NOT EXISTS remote.api_usage (
                usage_date DATE, service VARCHAR, requests BIGINT, rate_limit_hits BIGINT,
                job VARCHAR, run_id VARCHAR)""")
            self.con.execute("""CREATE TABLE IF NOT EXISTS remote.run_log (
                run_id VARCHAR, job VARCHAR, started_at TIMESTAMP, finished_at TIMESTAMP,
                status VARCHAR, series_attempted BIGINT, series_skipped_budget BIGINT,
                rows_added BIGINT, details JSON)""")

    # ── dataset tables ─────────────────────────────────────────────────────
    def ensure_table(self, table):
        """Copy a dataset table from the remote into the work db (once per run)."""
        if table in self.copied:
            return True
        with self.lock:
            if table in self.copied:
                return True
            if table not in self.remote_tables():
                self.copied.add(table)
                return False
            spec = next(v for v in settings.DATASETS.values() if v['table'] == table)
            where = settings.COPY_FILTERS.get(table)
            where_sql = f"WHERE {where}" if where else ''
            order = f"ORDER BY {_q(spec['id'])}, date" if 'date' in self._remote_columns(table) else ''
            self.con.execute(f"CREATE TABLE main.{_q(table)} AS SELECT * FROM remote.{_q(table)} {where_sql} {order}")
            n = self.con.execute(f"SELECT count(*) FROM main.{_q(table)}").fetchall()[0][0]
            print(f'[db] copied {table}: {n:,} rows')
            self.copied.add(table)
            return True

    def _remote_columns(self, table):
        return [r[0] for r in self.con.execute(
            f"SELECT column_name FROM duckdb_columns() WHERE database_name='remote' AND table_name=?",
            [table]).fetchall()]

    def local_exists(self, table):
        return bool(self.cursor().execute(
            "SELECT count(*) FROM duckdb_tables() WHERE database_name = current_database() AND table_name = ?",
            [table]).fetchall()[0][0])

    def local_columns(self, table):
        return {r[0]: r[1] for r in self.cursor().execute(
            "SELECT column_name, data_type FROM duckdb_columns() WHERE database_name = current_database() AND table_name = ?",
            [table]).fetchall()}

    def mark_touched(self, table, series_id):
        with self.lock:
            self.touched.setdefault(table, set()).add(series_id)

    # ── registry ───────────────────────────────────────────────────────────
    def load_registry(self):
        if 'series_registry' not in self.remote_tables():
            print('[db] remote has no series_registry yet - starting empty')
            return {}
        df = self.con.execute("SELECT * FROM remote.series_registry").df()
        reg = {}
        for row in df.to_dict('records'):
            uid = row.pop('uid')
            params = row.pop('params', None)
            entry = {}
            for k, v in row.items():
                if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NaT:
                    entry[k] = None
                elif isinstance(v, (pd.Timestamp, dt.datetime)):
                    entry[k] = v.strftime('%Y-%m-%d %H:%M:%S') if k == 'last_updated' else v.strftime('%Y-%m-%d')
                elif isinstance(v, dt.date):
                    entry[k] = v.strftime('%Y-%m-%d')
                else:
                    entry[k] = v.item() if hasattr(v, 'item') else v
            if isinstance(params, str) and params:
                entry.update(json.loads(params))
            entry['storage_path'] = f"duckdb://{entry.get('source')}/{entry.get('series_id')}"
            reg[uid] = entry
        print(f'[db] registry: {len(reg):,} series')
        return reg

    def save_registry(self, reg):
        rows = []
        for uid, v in reg.items():
            row = {'uid': uid, **{k: v.get(k) for k in REGISTRY_CORE}}
            if not row['last_error'] and v.get('error'):
                row['last_error'] = v.get('error')
            extra = {k: v[k] for k in v if k not in REGISTRY_CORE + ['storage_path', 'error', 'uid']}
            row['params'] = json.dumps(extra, default=str) if extra else None
            rows.append(row)
        df = pd.DataFrame(rows, columns=['uid'] + REGISTRY_CORE + ['params'])
        for c in ['first_observation_date', 'last_observation_date']:
            df[c] = pd.to_datetime(df[c], errors='coerce').dt.date
        df['last_updated'] = pd.to_datetime(df['last_updated'], errors='coerce')
        df['last_pull_rows'] = pd.to_numeric(df['last_pull_rows'], errors='coerce')
        df['consecutive_empty_pulls'] = pd.to_numeric(df['consecutive_empty_pulls'], errors='coerce').fillna(0).astype('int64')
        df['last_error'] = df['last_error'].astype('string')
        with self.lock:
            self.con.register('_reg_df', df)
            self.con.execute("CREATE OR REPLACE TABLE remote.series_registry AS SELECT * FROM _reg_df")
            self.con.unregister('_reg_df')
        print(f'[db] registry saved: {len(df):,} series')

    # ── usage + run log ────────────────────────────────────────────────────
    def usage_today(self, job):
        today = dt.datetime.now(dt.timezone.utc).date()
        rows = self.con.execute(
            "SELECT service, sum(requests) FROM remote.api_usage WHERE usage_date = ? GROUP BY 1", [today]).fetchall()
        return dict(rows)

    def save_usage(self, stats, job, run_id):
        today = dt.datetime.now(dt.timezone.utc).date()
        with self.lock:
            for s in stats:
                self.con.execute("INSERT INTO remote.api_usage VALUES (?, ?, ?, ?, ?, ?)",
                                 [today, s['service'], s['requests'], s['rate_limit_hits'], job, run_id])

    def log_run(self, **row):
        with self.lock:
            self.con.execute("INSERT INTO remote.run_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
                row['run_id'], row['job'], row['started_at'], row['finished_at'], row['status'],
                row['series_attempted'], row['series_skipped_budget'], row['rows_added'],
                json.dumps(row.get('details', {}), default=str)])

    # ── sync back to remote ────────────────────────────────────────────────
    def sync(self):
        """Push this run's changes to the remote (new rows for append tables,
        full series for replace tables). Clears the change log afterwards."""
        added = 0
        with self.lock:
            remote = self.remote_tables()
            for table, ids in self.touched.items():
                if not ids:
                    continue
                spec = next(v for v in settings.DATASETS.values() if v['table'] == table)
                idc = _q(spec['id'])
                if table not in remote:
                    self.con.execute(f"CREATE TABLE remote.{_q(table)} AS SELECT * FROM main.{_q(table)} LIMIT 0")
                # add any new columns to the remote table first
                rcols = set(self._remote_columns(table))
                for col, typ in self.local_columns(table).items():
                    if col not in rcols:
                        self.con.execute(f"ALTER TABLE remote.{_q(table)} ADD COLUMN {_q(col)} {typ}")
                self.con.register('_ids', pd.DataFrame({'id': sorted(ids)}))
                if spec['mode'] == 'append':
                    staged = f"_new_{table}"
                    cut = self.overlap.get(table)
                    if cut:   # rewritten recent days: drop the remote copies first
                        self.con.register('_cut', pd.DataFrame({'id': list(cut), 'cutoff': list(cut.values())}))
                        self.con.execute(f"DELETE FROM remote.{_q(table)} AS t USING _cut "
                                         f"WHERE t.{idc} = _cut.id AND t.date > _cut.cutoff")
                        self.con.unregister('_cut')
                    if self.local_exists(staged):
                        n = self.con.execute(f"SELECT count(*) FROM main.{_q(staged)}").fetchall()[0][0]
                        self.con.execute(f"INSERT INTO remote.{_q(table)} BY NAME SELECT * FROM main.{_q(staged)}")
                        added += n
                        print(f'[db] {table}: +{n:,} rows')
                else:
                    self.con.execute(f"DELETE FROM remote.{_q(table)} WHERE {idc} IN (SELECT id FROM _ids)")
                    n = self.con.execute(
                        f"SELECT count(*) FROM main.{_q(table)} WHERE {idc} IN (SELECT id FROM _ids)").fetchall()[0][0]
                    self.con.execute(
                        f"INSERT INTO remote.{_q(table)} BY NAME SELECT * FROM main.{_q(table)} WHERE {idc} IN (SELECT id FROM _ids)")
                    added += n
                    print(f'[db] {table}: replaced {len(ids):,} series ({n:,} rows)')
                self.con.unregister('_ids')
                if spec['mode'] == 'append' and self.local_exists(f"_new_{table}"):
                    self.con.execute(f"DELETE FROM main.{_q('_new_' + table)}")
            self.touched = {}
            self.overlap = {}
        return added

    def close(self):
        self.con.close()
