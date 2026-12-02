"""Build the daily history and the GitHub Pages site: python -m cloud.publish

reports/  (committed to git - the permanent, versioned history)
  YYYY-MM-DD/dashboard.html.gz          that day's dashboard (gzipped, ~1/5 the size)
  YYYY-MM-DD/screeners.html             that day's screener tables
  YYYY-MM-DD/screeners/<type>/*.csv     the raw screener outputs
  manifest.json                         every date and its files

site/     (published to GitHub Pages, rebuilt each run from reports/)
  index.html                 latest dashboard
  screeners/index.html       latest screener tables
  history/index.html         every date
  history/YYYY-MM-DD/...     dashboard (last KEEP_DASHBOARDS days) + screeners (all days)
  manifest.json, latest.json machine-readable index for agents
"""
import datetime as dt
import gzip
import html
import json
import re
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from . import settings

KEEP_DASHBOARDS = 30          # dashboards kept uncompressed on the site (6 MB each)
DATE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})_')

CSS = """
:root{--ink:#04080F;--muted:#5b6170;--line:#e3e6ea;--accent:#8A4F7D;--bg:#fafafa;--up:#2e7d4f;--down:#BB4430}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;color:var(--ink);background:var(--bg)}
header{background:#333232;color:#fff;padding:14px 24px;display:flex;gap:24px;align-items:baseline;flex-wrap:wrap}
header h1{font-size:18px;margin:0}header a{color:#fff;opacity:.85;text-decoration:none}header a:hover{opacity:1;text-decoration:underline}
main{max-width:1200px;margin:0 auto;padding:24px}
nav.toc{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 24px}nav.toc a{border:1px solid var(--line);background:#fff;border-radius:16px;padding:4px 12px;color:var(--ink);text-decoration:none}
section{background:#fff;border:1px solid var(--line);border-radius:8px;padding:16px 20px;margin-bottom:20px}
section h2{margin:0 0 4px;font-size:17px;color:var(--accent)}section p.desc{margin:0 0 12px;color:var(--muted)}
details{margin:10px 0}summary{cursor:pointer;font-weight:600}summary .n{color:var(--muted);font-weight:400}
.tbl{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px;margin-top:8px}
th,td{padding:5px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{background:#f3f1f4;position:sticky;top:0}td:first-child,th:first-child{text-align:left}
td.neg{color:var(--down)}td.pos{color:var(--up)}
ul.dates{columns:3;list-style:none;padding:0}ul.dates li{margin:2px 0}
.note{color:var(--muted);font-size:12px}
"""

DESCRIPTIONS = {
    '01. Momentum': 'Stocks at or near their 52-week high or low. A breakout is within 0.5% of the high/low on 1.2x normal volume; "near" is within 5%.',
    '02. Gainers & Losers': "The day's biggest moves (5%+) among stocks over $5 trading 1M+ shares.",
    '03. ATR': 'Average true range as a % of price: the most volatile names relative to their price.',
    '04. MA50': 'Distance from the 50-day moving average, and stocks that crossed it in the last 5 sessions.',
    '05. MA200': 'Distance from the 200-day moving average, and stocks that crossed it in the last 5 sessions.',
    '06. Momentum Report': 'Positive returns across 13, 26 and 52 weeks (tier 1 = all three, tier 2 = two), ranked by composite score.',
    '07. IV ATR': 'Options with median at-the-money implied volatility above 100%, sorted by how range-bound the stock has been (15-day range / ATR).',
    '08. IV High': 'Stocks whose median at-the-money implied volatility is above 80%.',
}


def _nav(prefix=''):
    return (f'<header><h1>Market Research</h1><a href="{prefix}index.html">Dashboard</a>'
            f'<a href="{prefix}screeners/index.html">Screeners</a><a href="{prefix}history/index.html">History</a></header>')


def _page(title, body, prefix=''):
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title><style>{CSS}</style></head><body>{_nav(prefix)}<main>{body}</main></body></html>')


def _label(stem, date):
    s = stem[len(date) + 1:] if stem.startswith(date) else stem
    words = [w for w in s.split('_') if w not in ('screener', 'momentum', 'report') or s.startswith('momentum_report') and w == 'all']
    if len(words) > 1 and words[0] in ('ma50', 'ma200') and words.count(words[0]) > 1:
        words = words[1:]
    upper = {'tier1': 'Tier 1', 'tier2': 'Tier 2', 'ma50': 'MA50', 'ma200': 'MA200', 'atr': 'ATR', 'iv': 'IV', '3of3': '(3 of 3)', '2of3': '(2 of 3)'}
    text = ' '.join(upper.get(w, w) for w in words).strip() or s.replace('_', ' ')
    return text[0].upper() + text[1:]


def _table(df):
    df = df.copy()
    if 'Unnamed: 0' in df.columns:
        df = df.rename(columns={'Unnamed: 0': 'ticker'})
    # screener outputs are saved with their index in a column called "date":
    # tickers for some screeners, plain row numbers for others
    if 'date' in df.columns:
        col = df['date']
        if pd.api.types.is_integer_dtype(col) and col.tolist() == list(range(len(col))):
            df = df.drop(columns='date')
        elif pd.to_datetime(col, errors='coerce').isna().all():
            df = df.rename(columns={'date': 'ticker'})
    rows = []
    for _, r in df.iterrows():
        cells = []
        for c in df.columns:
            v = r[c]
            cls = ''
            if isinstance(v, (int, np.integer)) and not isinstance(v, bool):
                txt = f'{v:,}'
            elif isinstance(v, float):
                if pd.isna(v):
                    txt = ''
                else:
                    txt = f'{v:,.2f}'
                    if any(k in str(c).lower() for k in ('pct', 'ret', 'change', 'distance', 'rs')):
                        cls = ' class="neg"' if v < 0 else ' class="pos"' if v > 0 else ''
            else:
                txt = html.escape(str(v))
            cells.append(f'<td{cls}>{txt}</td>')
        rows.append('<tr>' + ''.join(cells) + '</tr>')
    head = ''.join(f'<th>{html.escape(str(c))}</th>' for c in df.columns)
    return f'<div class="tbl"><table><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def screeners_html(date, folder_files, prefix='../'):
    toc, sections = [], []
    for folder, label in settings.SCREENERS:
        files = folder_files.get(folder, [])
        anchor = re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')
        toc.append(f'<a href="#{anchor}">{html.escape(label)}</a>')
        parts = []
        for f in files:
            try:
                df = pd.read_csv(f)
            except Exception:
                continue
            parts.append(f'<details{" open" if len(files) <= 2 else ""}><summary>{html.escape(_label(f.stem, date))} '
                         f'<span class="n">({len(df)} rows)</span></summary>{_table(df) if len(df) else "<p class=note>No matches today.</p>"}</details>')
        body = ''.join(parts) or '<p class="note">No output for this screener today.</p>'
        sections.append(f'<section id="{anchor}"><h2>{html.escape(label)}</h2>'
                        f'<p class="desc">{html.escape(DESCRIPTIONS.get(folder, ""))}</p>{body}</section>')
    body = (f'<h2 style="margin-top:0">Screeners - {date}</h2><nav class="toc">{"".join(toc)}</nav>' + ''.join(sections))
    return _page(f'Screeners {date}', body, prefix)


def collect_today(date):
    """Screener CSVs and the dashboard produced for `date`."""
    folder_files = {}
    for folder, _ in settings.SCREENERS:
        d = settings.SCREENERS_DIR / folder
        if d.exists():
            folder_files[folder] = sorted(p for p in d.glob(f'{date}_*.csv'))
    dashboards = sorted(settings.DASHBOARD_DIR.glob('*_daily_dashboard.html'), key=lambda p: p.stat().st_mtime) \
        if settings.DASHBOARD_DIR.exists() else []
    return folder_files, (dashboards[-1] if dashboards else None)


def archive(date):
    """Copy today's outputs into reports/<date>/ (the committed history)."""
    folder_files, dashboard = collect_today(date)
    out = settings.REPORTS_DIR / date
    out.mkdir(parents=True, exist_ok=True)
    copied = {}
    for folder, files in folder_files.items():
        if not files:
            continue
        dst = out / 'screeners' / re.sub(r'^\d+\.\s*', '', folder).replace(' & ', '-').replace(' ', '-').lower()
        dst.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copy2(f, dst / f.name)
        copied[folder] = sorted(dst / f.name for f in files)
    (out / 'screeners.html').write_text(screeners_html(date, copied, prefix='../../'), encoding='utf-8')
    if dashboard is not None:
        with open(dashboard, 'rb') as src, gzip.open(out / 'dashboard.html.gz', 'wb', compresslevel=9) as dst:
            shutil.copyfileobj(src, dst)
    print(f'[publish] archived {date}: {sum(len(v) for v in copied.values())} screener files, '
          f'dashboard={"yes" if dashboard else "no"}')


def manifest():
    days = []
    for d in sorted((p for p in settings.REPORTS_DIR.glob('????-??-??') if p.is_dir()), reverse=True):
        screener_files = sorted(str(p.relative_to(d)) for p in (d / 'screeners').rglob('*.csv')) if (d / 'screeners').exists() else []
        days.append(dict(date=d.name, dashboard=(d / 'dashboard.html.gz').exists(), screeners=screener_files))
    m = dict(updated=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), days=days)
    (settings.REPORTS_DIR / 'manifest.json').write_text(json.dumps(m, indent=2), encoding='utf-8')
    return m


def _inject_nav(page):
    bar = ('<div style="background:#333232;padding:8px 16px;font:14px Arial,sans-serif">'
           '<a href="screeners/index.html" style="color:#fff;margin-right:16px">Screeners</a>'
           '<a href="history/index.html" style="color:#fff">History</a></div>')
    return re.sub(r'(<body[^>]*>)', r'\1' + bar, page, count=1) if '<body' in page else bar + page


def build_site(m):
    site = settings.SITE_DIR
    if site.exists():
        shutil.rmtree(site)
    (site / 'screeners').mkdir(parents=True)
    (site / 'history').mkdir()
    days = m['days']

    latest_dash = next((d['date'] for d in days if d['dashboard']), None)
    if latest_dash:
        page = gzip.open(settings.REPORTS_DIR / latest_dash / 'dashboard.html.gz', 'rt', encoding='utf-8').read()
        (site / 'index.html').write_text(_inject_nav(page), encoding='utf-8')
    else:
        (site / 'index.html').write_text(_page('Market Research', '<p>No dashboard yet.</p>'), encoding='utf-8')

    latest_scr = next((d['date'] for d in days if d['screeners']), None)
    if latest_scr:
        page = (settings.REPORTS_DIR / latest_scr / 'screeners.html').read_text(encoding='utf-8')
        (site / 'screeners' / 'index.html').write_text(page.replace('../../', '../'), encoding='utf-8')

    items = []
    for i, d in enumerate(days):
        day_dir = site / 'history' / d['date']
        day_dir.mkdir(parents=True)
        src = settings.REPORTS_DIR / d['date']
        links = []
        if (src / 'screeners.html').exists():
            shutil.copy2(src / 'screeners.html', day_dir / 'screeners.html')
            links.append(f'<a href="{d["date"]}/screeners.html">screeners</a>')
        if (src / 'screeners').exists():
            shutil.copytree(src / 'screeners', day_dir / 'screeners')
        if d['dashboard'] and i < KEEP_DASHBOARDS:
            page = gzip.open(src / 'dashboard.html.gz', 'rt', encoding='utf-8').read()
            (day_dir / 'dashboard.html').write_text(page, encoding='utf-8')
            links.insert(0, f'<a href="{d["date"]}/dashboard.html">dashboard</a>')
        elif d['dashboard']:
            links.insert(0, f'<span class="note">dashboard in repo: reports/{d["date"]}/dashboard.html.gz</span>')
        items.append(f'<li><b>{d["date"]}</b> - {" · ".join(links)}</li>')
    body = ('<h2 style="margin-top:0">History</h2><p class="note">Dashboards for the last '
            f'{KEEP_DASHBOARDS} days open here; older ones are kept (gzipped) in the repo under reports/.</p>'
            f'<ul class="dates">{"".join(items)}</ul>')
    (site / 'history' / 'index.html').write_text(_page('History', body, '../'), encoding='utf-8')

    site_m = dict(m, latest_dashboard=f'index.html' if latest_dash else None,
                  dashboard_date=latest_dash, screeners_date=latest_scr,
                  latest_screeners='screeners/index.html' if latest_scr else None)
    (site / 'manifest.json').write_text(json.dumps(site_m, indent=2), encoding='utf-8')
    (site / 'latest.json').write_text(json.dumps(dict(dashboard_date=latest_dash, screeners_date=latest_scr,
                                                      screeners=next((d['screeners'] for d in days if d['date'] == latest_scr), []),
                                                      updated=m['updated']), indent=2), encoding='utf-8')
    (site / '.nojekyll').write_text('')
    print(f'[publish] site built: dashboard={latest_dash}, screeners={latest_scr}, {len(days)} days of history')


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--date', default=None, help='report date (default: today in Toronto)')
    p.add_argument('--site-only', action='store_true', help='rebuild site/ from reports/ without archiving')
    a = p.parse_args()
    date = a.date or pd.Timestamp.now(tz='America/Toronto').strftime('%Y-%m-%d')
    settings.REPORTS_DIR.mkdir(exist_ok=True)
    if not a.site_only:
        archive(date)
    build_site(manifest())


if __name__ == '__main__':
    main()
