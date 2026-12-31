"""Energy inventories (step `energy` of the daily job).

Two sources, both stored long in the `energy` table (series_id, date, value):

  eia   EIA API v2, weekly. The Weekly Petroleum Status Report (crude by PADD
        and Cushing, SPR, refinery runs, gasoline incl. RBOB blending
        components, distillate split by sulfur grade (ULSD = 15 ppm and under),
        jet, propane, product supplied, days of supply) and the Weekly Natural
        Gas Storage Report (Lower 48, five regions, South Central salt/non-salt).
        Needs EIA_API_KEYS. Each run re-pulls the last 8 weeks, so EIA's
        revisions to the prior week replace the first print.

  jodi  JODI-Oil World Database, monthly closing stocks (thousand barrels) for
        the Black Sea / Caspian exporters and the main European (ARA) countries.
        No key. Lags about two months; re-downloaded at most once every 6 days.

There is no free weekly inventory series for Brent or the Black Sea, so JODI
plus the Brent futures already on the dashboard (BZ=F) are the proxies.

Every series gets a registry row (source eia / jodi) so health.json and the
audit track its freshness. `new_period_seen` records the run date on which a
series' latest period first appeared; the write-up uses it to tell a release
week from a quiet one.

Run on its own: python -m cloud.energy   (uses .env; local DuckDB without MOTHERDUCK_TOKEN)
"""
import datetime as dt
import io
import os
import time

import pandas as pd
import requests

from . import settings
from .ratelimit import LIMITERS

TABLE = 'energy'
EIA_URL = 'https://api.eia.gov/v2/seriesid/{route}'
JODI_URL = 'https://www.jodidata.org/_resources/files/downloads/oil-data/annual-csv/{kind}/{year}.csv'
# the current, still-updating year is published under a different name (e.g. primary/primaryyear2026.csv)
JODI_URL_CURRENT = 'https://www.jodidata.org/_resources/files/downloads/oil-data/annual-csv/{kind}/{kind}year{year}.csv'
REVISION_WEEKS = 8
FIRST_PULL_START = '2004-01-01'   # Cushing starts in 2004; 20+ years covers any 5-year comparison
# Cap on the EIA pull. A healthy night takes about a minute; when the API is slow
# or timing out, 4 attempts x 60 s per series could otherwise run for hours and
# push the whole job past its 300-min limit. Series not reached keep their stored
# data and are tried again next run.
EIA_BUDGET_MIN = 45

# (series_id, EIA route id, label, group, units)
# IDs checked against eia.gov/dnav (weekly stocks, supply estimates, gas storage pages).
K, KBD, DAYS, PCT, BCF = 'thousand bbl', 'thousand b/d', 'days', '%', 'Bcf'
EIA_SERIES = [
    # crude
    ('WCESTUS1', 'PET.WCESTUS1.W', 'US commercial crude (ex-SPR)', 'crude', K),
    ('W_EPC0_SAX_YCUOK_MBBL', 'PET.W_EPC0_SAX_YCUOK_MBBL.W', 'Cushing, OK crude', 'crude', K),
    ('WCSSTUS1', 'PET.WCSSTUS1.W', 'Strategic Petroleum Reserve', 'crude', K),
    ('WCESTP11', 'PET.WCESTP11.W', 'PADD 1 (East Coast) crude', 'crude', K),
    ('WCESTP21', 'PET.WCESTP21.W', 'PADD 2 (Midwest) crude', 'crude', K),
    ('WCESTP31', 'PET.WCESTP31.W', 'PADD 3 (Gulf Coast) crude', 'crude', K),
    ('WCESTP41', 'PET.WCESTP41.W', 'PADD 4 (Rockies) crude', 'crude', K),
    ('WCESTP51', 'PET.WCESTP51.W', 'PADD 5 (West Coast) crude', 'crude', K),
    ('W_EPC0_VSD_NUS_DAYS', 'PET.W_EPC0_VSD_NUS_DAYS.W', 'Crude days of supply', 'crude', DAYS),
    ('WCRFPUS2', 'PET.WCRFPUS2.W', 'US crude production', 'crude_flows', KBD),
    ('WCRRIUS2', 'PET.WCRRIUS2.W', 'Refiner crude input', 'crude_flows', KBD),
    ('WPULEUS3', 'PET.WPULEUS3.W', 'Refinery utilization', 'crude_flows', PCT),
    ('WCRIMUS2', 'PET.WCRIMUS2.W', 'Crude imports', 'crude_flows', KBD),
    ('WCREXUS2', 'PET.WCREXUS2.W', 'Crude exports', 'crude_flows', KBD),
    # gasoline
    ('WGTSTUS1', 'PET.WGTSTUS1.W', 'Total motor gasoline', 'gasoline', K),
    ('W_EPOBGRR_SAE_NUS_MBBL', 'PET.W_EPOBGRR_SAE_NUS_MBBL.W', 'RBOB blending components', 'gasoline', K),
    ('WBCSTUS1', 'PET.WBCSTUS1.W', 'All gasoline blending components', 'gasoline', K),
    ('WGFSTUS1', 'PET.WGFSTUS1.W', 'Finished gasoline', 'gasoline', K),
    ('WGTSTP11', 'PET.WGTSTP11.W', 'PADD 1 gasoline', 'gasoline', K),
    ('WGTSTP21', 'PET.WGTSTP21.W', 'PADD 2 gasoline', 'gasoline', K),
    ('WGTSTP31', 'PET.WGTSTP31.W', 'PADD 3 gasoline', 'gasoline', K),
    ('WGTSTP41', 'PET.WGTSTP41.W', 'PADD 4 gasoline', 'gasoline', K),
    ('WGTSTP51', 'PET.WGTSTP51.W', 'PADD 5 gasoline', 'gasoline', K),
    ('W_EPM0_VSD_NUS_DAYS', 'PET.W_EPM0_VSD_NUS_DAYS.W', 'Gasoline days of supply', 'gasoline', DAYS),
    ('WGFUPUS2', 'PET.WGFUPUS2.W', 'Gasoline product supplied (demand)', 'gasoline_flows', KBD),
    ('WGFRPUS2', 'PET.WGFRPUS2.W', 'Finished gasoline production', 'gasoline_flows', KBD),
    ('WGTIMUS2', 'PET.WGTIMUS2.W', 'Gasoline imports', 'gasoline_flows', KBD),
    # distillate (diesel / heating oil)
    ('WDISTUS1', 'PET.WDISTUS1.W', 'Total distillate', 'distillate', K),
    ('WD0ST_NUS_1', 'PET.WD0ST_NUS_1.W', 'ULSD (15 ppm and under)', 'distillate', K),
    ('WD1ST_NUS_1', 'PET.WD1ST_NUS_1.W', 'Distillate >15 to 500 ppm', 'distillate', K),
    ('WDGSTUS1', 'PET.WDGSTUS1.W', 'Distillate >500 ppm (heating oil grade)', 'distillate', K),
    ('WDISTP11', 'PET.WDISTP11.W', 'PADD 1 distillate', 'distillate', K),
    ('WDISTP21', 'PET.WDISTP21.W', 'PADD 2 distillate', 'distillate', K),
    ('WDISTP31', 'PET.WDISTP31.W', 'PADD 3 distillate', 'distillate', K),
    ('WDISTP41', 'PET.WDISTP41.W', 'PADD 4 distillate', 'distillate', K),
    ('WDISTP51', 'PET.WDISTP51.W', 'PADD 5 distillate', 'distillate', K),
    ('W_EPD0_VSD_NUS_DAYS', 'PET.W_EPD0_VSD_NUS_DAYS.W', 'Distillate days of supply', 'distillate', DAYS),
    ('WDIUPUS2', 'PET.WDIUPUS2.W', 'Distillate product supplied (demand)', 'distillate_flows', KBD),
    ('WDIRPUS2', 'PET.WDIRPUS2.W', 'Distillate production', 'distillate_flows', KBD),
    ('WDIEXUS2', 'PET.WDIEXUS2.W', 'Distillate exports', 'distillate_flows', KBD),
    # other products and totals
    ('WKJSTUS1', 'PET.WKJSTUS1.W', 'Jet fuel', 'other', K),
    ('WPRSTUS1', 'PET.WPRSTUS1.W', 'Propane/propylene', 'other', K),
    ('WRESTUS1', 'PET.WRESTUS1.W', 'Residual fuel oil', 'other', K),
    ('WTESTUS1', 'PET.WTESTUS1.W', 'Total crude + products (ex-SPR)', 'other', K),
    ('WRPUPUS2', 'PET.WRPUPUS2.W', 'Total product supplied (demand)', 'other', KBD),
    # natural gas storage (working gas)
    ('NW2_EPG0_SWO_R48_BCF', 'NG.NW2_EPG0_SWO_R48_BCF.W', 'Lower 48 working gas', 'natgas', BCF),
    ('NW2_EPG0_SWO_R31_BCF', 'NG.NW2_EPG0_SWO_R31_BCF.W', 'East', 'natgas', BCF),
    ('NW2_EPG0_SWO_R32_BCF', 'NG.NW2_EPG0_SWO_R32_BCF.W', 'Midwest', 'natgas', BCF),
    ('NW2_EPG0_SWO_R33_BCF', 'NG.NW2_EPG0_SWO_R33_BCF.W', 'South Central', 'natgas', BCF),
    ('NW2_EPG0_SSO_R33_BCF', 'NG.NW2_EPG0_SSO_R33_BCF.W', 'South Central salt', 'natgas', BCF),
    ('NW2_EPG0_SNO_R33_BCF', 'NG.NW2_EPG0_SNO_R33_BCF.W', 'South Central non-salt', 'natgas', BCF),
    ('NW2_EPG0_SWO_R34_BCF', 'NG.NW2_EPG0_SWO_R34_BCF.W', 'Mountain', 'natgas', BCF),
    ('NW2_EPG0_SWO_R35_BCF', 'NG.NW2_EPG0_SWO_R35_BCF.W', 'Pacific', 'natgas', BCF),
]

# JODI: closing stocks (CLOSTLV), thousand barrels (KBBL).
JODI_COUNTRIES = {
    # Black Sea / Caspian export routes (CPC via Novorossiysk, Urals, BTC via Ceyhan)
    'RU': 'Russia', 'KZ': 'Kazakhstan', 'AZ': 'Azerbaijan', 'TR': 'Turkey',
    'RO': 'Romania', 'BG': 'Bulgaria', 'UA': 'Ukraine', 'GE': 'Georgia',
    # North Sea / ARA (Brent's home market)
    'NL': 'Netherlands', 'BE': 'Belgium', 'DE': 'Germany', 'FR': 'France',
    'IT': 'Italy', 'GB': 'United Kingdom', 'NO': 'Norway',
}
JODI_GROUP = {cc: ('blacksea' if cc in {'RU', 'KZ', 'AZ', 'TR', 'RO', 'BG', 'UA', 'GE'} else 'europe')
              for cc in JODI_COUNTRIES}
JODI_PRODUCTS = {   # product code -> (file kind, label)
    'CRUDEOIL': ('primary', 'crude'),
    'GASOLINE': ('secondary', 'gasoline'),
    'GASDIES': ('secondary', 'gasoil/diesel'),
}
JODI_REFRESH_DAYS = 6
JODI_STALE_DAYS = 130   # same as research_data.STALE_DAYS['monthly_lagged']

GROUP_TITLES = {
    'crude': 'Crude oil stocks', 'crude_flows': 'Crude supply and refining',
    'gasoline': 'Gasoline stocks (incl. RBOB)', 'gasoline_flows': 'Gasoline supply and demand',
    'distillate': 'Distillate stocks (diesel / heating oil)', 'distillate_flows': 'Distillate supply and demand',
    'other': 'Other products and totals', 'natgas': 'Natural gas storage',
    'blacksea': 'Black Sea / Caspian (JODI, monthly)', 'europe': 'North Sea / ARA countries (JODI, monthly)',
}


def _keys():
    raw = os.environ.get('EIA_API_KEYS') or os.environ.get('EIA_API_KEY') or ''
    return [k.strip() for k in raw.split(',') if k.strip()]


def _scrub(msg, keys):
    msg = str(msg)
    for k in keys:
        msg = msg.replace(k, '***')
    return msg[:300]


def _today():
    return dt.datetime.now(dt.timezone.utc).date()


# ── storage ──────────────────────────────────────────────────────────────────
def _ensure_local(store):
    store.ensure_table(TABLE)
    if not store.local_exists(TABLE):
        store.cursor().execute(
            f'CREATE TABLE "{TABLE}" (series_id VARCHAR, date DATE, value DOUBLE, source VARCHAR)')


def _stored_max(store, sid):
    d = store.cursor().execute(f'SELECT max(date) FROM "{TABLE}" WHERE series_id = ?', [sid]).fetchone()[0]
    return pd.Timestamp(d) if d is not None else None


def _write(store, sid, source, df, since):
    """Replace this series' rows from `since` on with df (date, value)."""
    cur = store.cursor()
    with store.lock:
        if since is None:
            cur.execute(f'DELETE FROM "{TABLE}" WHERE series_id = ?', [sid])
        else:
            cur.execute(f'DELETE FROM "{TABLE}" WHERE series_id = ? AND date >= ?', [sid, since.date()])
        rows = pd.DataFrame({'series_id': sid, 'date': pd.to_datetime(df['date']).dt.date,
                             'value': pd.to_numeric(df['value'], errors='coerce'), 'source': source})
        rows = rows.dropna(subset=['value'])
        cur.register('_energy_rows', rows)
        cur.execute(f'INSERT INTO "{TABLE}" BY NAME SELECT * FROM _energy_rows')
        cur.unregister('_energy_rows')
    store.mark_touched(TABLE, sid)
    return len(rows)


def _reg_update(registry, uid, base, *, rows, last, error=None, frequency='weekly'):
    e = registry.get(uid) or {}
    prev_last = e.get('last_observation_date')
    e.update(base)
    e.update(type='energy', frequency=frequency,
             last_updated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))
    if error:
        e.update(status='error', last_error=error,
                 consecutive_empty_pulls=int(e.get('consecutive_empty_pulls') or 0) + 1)
    else:
        e.update(status='active', last_error=None, last_pull_rows=rows, consecutive_empty_pulls=0)
        if last is not None:
            last_s = last.strftime('%Y-%m-%d')
            if last_s != prev_last:
                e['new_period_seen'] = _today().isoformat()
            e['last_observation_date'] = last_s
            e.setdefault('first_observation_date', None)
    registry[uid] = e


# ── EIA ──────────────────────────────────────────────────────────────────────
def _eia_get(route, params, keys, state):
    """GET one page, rotating keys on auth/limit errors. Returns the JSON."""
    lim = LIMITERS.get('eia')
    last_err = None
    for attempt in range(4):
        key = keys[state['key'] % len(keys)]
        lim.acquire()
        try:
            r = requests.get(EIA_URL.format(route=route), params={**params, 'api_key': key}, timeout=60)
        except requests.RequestException as e:
            last_err = f'{type(e).__name__}'
            state['retries'] = state.get('retries', 0) + 1
            print(f'[energy] eia {route}: attempt {attempt + 1} failed: {last_err}', flush=True)
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code == 200:
            return r.json()
        last_err = f'HTTP {r.status_code}: {_scrub(r.text, keys)}'
        state['retries'] = state.get('retries', 0) + 1
        print(f'[energy] eia {route}: attempt {attempt + 1} failed: {last_err[:200]}', flush=True)
        if r.status_code == 429:
            time.sleep(lim.penalize())
        elif r.status_code in (401, 403) and len(keys) > 1:
            state['key'] += 1
        elif r.status_code >= 500:
            time.sleep(10 * (attempt + 1))
        else:
            break
    raise RuntimeError(last_err or 'request failed')


def _eia_series(route, start, keys, state):
    rows, offset = [], 0
    while True:
        params = {'length': 5000, 'offset': offset}
        if start:
            params['start'] = start
        js = _eia_get(route, params, keys, state)
        if 'error' in js and not js.get('response'):
            raise RuntimeError(_scrub(js['error'], keys))
        resp = js.get('response') or {}
        data = resp.get('data') or []
        rows.extend(data)
        total = int(resp.get('total') or len(rows))
        offset += len(data)
        if not data or offset >= total:
            break
    if not rows:
        return pd.DataFrame(columns=['date', 'value'])
    df = pd.DataFrame(rows)
    vcol = 'value' if 'value' in df.columns else next(
        (c for c in df.columns if c not in ('period', 'series', 'series-description', 'units', 'unit')), None)
    df = pd.DataFrame({'date': pd.to_datetime(df['period'], errors='coerce'),
                       'value': pd.to_numeric(df[vcol], errors='coerce')})
    return df.dropna().drop_duplicates('date', keep='last').sort_values('date')


def update_eia(store, registry):
    keys = _keys()
    if not keys:
        print('[energy] EIA_API_KEYS not set - skipping EIA')
        return dict(skipped='no EIA_API_KEYS')
    state = dict(key=0, retries=0)
    out = dict(series=0, rows=0, errors={}, skipped_budget=0)
    deadline = time.monotonic() + EIA_BUDGET_MIN * 60
    for i, (sid, route, label, group, units) in enumerate(EIA_SERIES):
        if time.monotonic() > deadline:
            out['skipped_budget'] = len(EIA_SERIES) - i
            print(f"[energy] eia: {EIA_BUDGET_MIN}-min budget used up, "
                  f"{out['skipped_budget']} series left for the next run", flush=True)
            break
        uid = f'eia_energy_{sid}'
        base = dict(series_id=sid, source='eia', label=label, group=group, units=units, route=route)
        stored = _stored_max(store, sid)
        since = stored - pd.Timedelta(weeks=REVISION_WEEKS) if stored is not None else None
        try:
            df = _eia_series(route, since.strftime('%Y-%m-%d') if since is not None else FIRST_PULL_START,
                             keys, state)
            # The /v2/seriesid/ route ignores `start` and returns the whole history
            # (93,841 rows every night). Writing that over only the last 8 weeks
            # duplicated everything older each run, so when the pull reaches back
            # before `since`, replace the series outright.
            if since is not None and len(df) and df['date'].min() < since:
                since = None
            n = _write(store, sid, 'eia', df, since) if len(df) else 0
            last = df['date'].max() if len(df) else stored
            _reg_update(registry, uid, base, rows=n, last=last)
            out['series'] += 1
            out['rows'] += n
        except Exception as e:
            msg = _scrub(e, keys)
            out['errors'][sid] = msg
            _reg_update(registry, uid, base, rows=0, last=None, error=msg)
            print(f'[energy] eia {sid}: {msg}')
    out['retries'] = state['retries']
    print(f"[energy] eia: {out['series']}/{len(EIA_SERIES)} series, {out['rows']:,} rows, "
          f"{len(out['errors'])} errors, {out['retries']} retried requests", flush=True)
    return out


# ── JODI ─────────────────────────────────────────────────────────────────────
def _jodi_due(registry):
    stamps = [v.get('last_updated') for v in registry.values() if v.get('source') == 'jodi' and v.get('status') == 'active']
    if not stamps:
        return True
    last = pd.to_datetime(max(stamps), errors='coerce')
    if pd.isna(last) or (pd.Timestamp.now() - last).days >= JODI_REFRESH_DAYS:
        return True
    # while the newest stored month is stale (JODI lags ~2 months), try again every run
    newest = pd.to_datetime(max((v.get('last_observation_date') or '') for v in registry.values()
                                if v.get('source') == 'jodi') or None, errors='coerce')
    return pd.isna(newest) or (pd.Timestamp.now() - newest).days > JODI_STALE_DAYS


def _jodi_frame(kind, year):
    LIMITERS.get('jodi').acquire()
    r = requests.get(JODI_URL.format(kind=kind, year=year), timeout=180)
    if r.status_code == 404:
        LIMITERS.get('jodi').acquire()
        r = requests.get(JODI_URL_CURRENT.format(kind=kind, year=year), timeout=180)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    df = pd.read_csv(io.BytesIO(r.content), dtype=str)
    df.columns = [c.strip().upper() for c in df.columns]
    need = {'REF_AREA', 'TIME_PERIOD', 'ENERGY_PRODUCT', 'FLOW_BREAKDOWN', 'UNIT_MEASURE', 'OBS_VALUE'}
    if not need <= set(df.columns):
        raise RuntimeError(f'unexpected JODI columns: {sorted(df.columns)[:12]}')
    df = df[df['FLOW_BREAKDOWN'].eq('CLOSTLV') & df['UNIT_MEASURE'].eq('KBBL')
            & df['REF_AREA'].isin(JODI_COUNTRIES) & df['ENERGY_PRODUCT'].isin(JODI_PRODUCTS)]
    return df


def update_jodi(store, registry, force=False):
    if not force and not _jodi_due(registry):
        print('[energy] jodi: refreshed recently - skipping')
        return dict(skipped='recent')
    year = _today().year
    # first pull reaches back far enough for a 5-year comparison
    have_any = store.cursor().execute(f"SELECT count(*) FROM \"{TABLE}\" WHERE source = 'jodi'").fetchone()[0]
    years = range(year - 6, year + 1) if not have_any else (year - 1, year)
    frames, errors = [], {}
    for kind in sorted({k for k, _ in JODI_PRODUCTS.values()}):
        for y in years:
            try:
                f = _jodi_frame(kind, y)
                if f is not None:
                    frames.append(f)
                elif y < year:   # the current year can be absent in January; an earlier one should not be
                    errors[f'{kind}/{y}'] = 'HTTP 404 under both file names'
                    print(f'[energy] jodi {kind}/{y}: not found')
            except Exception as e:
                errors[f'{kind}/{y}'] = f'{type(e).__name__}: {str(e)[:200]}'
                print(f'[energy] jodi {kind}/{y}: {errors[f"{kind}/{y}"]}')
    if not frames:
        return dict(series=0, rows=0, errors=errors)
    df = pd.concat(frames, ignore_index=True)
    df['date'] = pd.to_datetime(df['TIME_PERIOD'], format='%Y-%m', errors='coerce')
    df['value'] = pd.to_numeric(df['OBS_VALUE'], errors='coerce')
    df = df.dropna(subset=['date', 'value'])
    since = pd.Timestamp(year=min(years), month=1, day=1)
    out = dict(series=0, rows=0, errors=errors)
    for (cc, prod), g in df.groupby(['REF_AREA', 'ENERGY_PRODUCT']):
        sid = f'JODI_{cc}_{prod}'
        g = g.sort_values('date').drop_duplicates('date', keep='last')
        n = _write(store, sid, 'jodi', g[['date', 'value']], since if have_any else None)
        _reg_update(registry, f'jodi_energy_{sid}',
                    dict(series_id=sid, source='jodi', label=f'{JODI_COUNTRIES[cc]} {JODI_PRODUCTS[prod][1]}',
                         group=JODI_GROUP[cc], units=K, country=cc, product=prod),
                    rows=n, last=g['date'].max(), frequency='monthly_lagged')
        out['series'] += 1
        out['rows'] += n
    print(f"[energy] jodi: {out['series']} series, {out['rows']:,} rows, {len(errors)} file errors")
    return out


def run(store, registry):
    _ensure_local(store)
    # the sync below also pushes the update step's changes, so time each part
    # separately (the Actions log is buffered and can't show where time went)
    secs, t = {}, time.monotonic()
    summary = dict(eia=update_eia(store, registry))
    secs['eia'], t = round(time.monotonic() - t, 1), time.monotonic()
    summary['jodi'] = update_jodi(store, registry)
    secs['jodi'], t = round(time.monotonic() - t, 1), time.monotonic()
    summary['rows_synced'] = store.sync()
    secs['sync'] = round(time.monotonic() - t, 1)
    summary['seconds'] = secs
    print(f'[energy] seconds: {secs}', flush=True)
    return summary


# ── digest for the write-up (reports/<date>/data/energy_digest.json) ─────────
def _fmt_num(v):
    return None if v is None or pd.isna(v) else round(float(v), 2)


def _series_stats(s, freq):
    """s: Series indexed by date. Latest vs prior period, year ago and the
    prior five years' same week (52*k weeks back) or same month."""
    s = s.dropna().sort_index()
    if s.empty:
        return None
    d, v = s.index[-1], s.iloc[-1]
    prev = s.iloc[-2] if len(s) > 1 else None
    hist = []
    for k in range(1, 6):
        target = d - pd.Timedelta(weeks=52 * k) if freq == 'weekly' else d - pd.DateOffset(years=k)
        near = s[(s.index >= target - pd.Timedelta(days=4)) & (s.index <= target + pd.Timedelta(days=4))]
        if len(near):
            hist.append(near.iloc[0])
    yago = hist[0] if hist else None
    avg5 = sum(hist) / len(hist) if len(hist) == 5 else None
    return dict(
        date=d.strftime('%Y-%m-%d'), value=_fmt_num(v),
        change=_fmt_num(v - prev) if prev is not None else None,
        prior_date=s.index[-2].strftime('%Y-%m-%d') if len(s) > 1 else None,
        year_ago=_fmt_num(yago),
        vs_year_ago_pct=_fmt_num(100 * (v / yago - 1)) if yago else None,
        five_year_avg=_fmt_num(avg5),
        vs_five_year_pct=_fmt_num(100 * (v / avg5 - 1)) if avg5 else None,
        five_year_min=_fmt_num(min(hist)) if len(hist) == 5 else None,
        five_year_max=_fmt_num(max(hist)) if len(hist) == 5 else None,
        position_in_5yr_range=('above' if len(hist) == 5 and v > max(hist) else
                               'below' if len(hist) == 5 and v < min(hist) else
                               'inside' if len(hist) == 5 else None),
    )


def digest(con, registry, table=f'remote."{TABLE}"'):
    """Build energy_digest.json from the stored data and the registry."""
    try:
        df = con.execute(f"SELECT series_id, date, value FROM {table} "
                         f"WHERE date >= current_date - INTERVAL 2300 DAY").df()
    except Exception as e:
        return dict(error=f'energy table unavailable: {type(e).__name__}: {e}')
    meta = {v['series_id']: v for v in registry.values() if v.get('source') in ('eia', 'jodi')}
    df['date'] = pd.to_datetime(df['date'])
    today = _today().isoformat()
    groups = {}
    order = [s[0] for s in EIA_SERIES] + sorted(sid for sid in meta if sid.startswith('JODI_'))
    for sid in order:
        m = meta.get(sid)
        if not m:
            continue
        s = df[df['series_id'] == sid].set_index('date')['value']
        freq = 'monthly' if m.get('source') == 'jodi' else 'weekly'
        st = _series_stats(s, freq)
        g = groups.setdefault(m.get('group'), dict(title=GROUP_TITLES.get(m.get('group'), m.get('group')), series=[]))
        row = dict(series_id=sid, label=m.get('label'), units=m.get('units'), source=m.get('source'),
                   status=m.get('status'), new_this_run=m.get('new_period_seen') == today,
                   **(st or dict(date=None, value=None)))
        if m.get('status') == 'error':
            row['error'] = m.get('last_error')
        g['series'].append(row)

    def _latest(src_prefix):
        ds = [r['date'] for g in groups.values() for r in g['series']
              if r['date'] and r['series_id'].startswith(src_prefix)]
        return max(ds) if ds else None

    wpsr = [r for k in ('crude', 'gasoline', 'distillate') for r in groups.get(k, {}).get('series', [])]
    gas = groups.get('natgas', {}).get('series', [])
    return dict(
        generated=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
        units_note='Stocks in thousand barrels (natural gas in Bcf); flows in thousand barrels/day. '
                   'change = vs the prior week (prior month for JODI). five_year_* use the same week '
                   'in each of the prior five years.',
        releases=dict(
            wpsr=dict(week_ending=max((r['date'] for r in wpsr if r['date']), default=None),
                      new_this_run=any(r['new_this_run'] for r in wpsr)),
            natgas_storage=dict(week_ending=max((r['date'] for r in gas if r['date']), default=None),
                                new_this_run=any(r['new_this_run'] for r in gas)),
            jodi=dict(latest_month=_latest('JODI_'),
                      new_this_run=any(r['new_this_run'] for k in ('blacksea', 'europe')
                                       for r in groups.get(k, {}).get('series', []))),
        ),
        groups=groups,
    )


if __name__ == '__main__':
    import json
    try:
        from dotenv import load_dotenv
        load_dotenv(settings.REPO_ROOT / '.env')
    except ImportError:
        pass
    from .db import Store
    store = Store()
    reg = store.load_registry()
    print(json.dumps(run(store, reg), indent=2, default=str))
    store.save_registry(reg)
    print(json.dumps(digest(store.con, reg)['releases'], indent=2))
    store.close()
