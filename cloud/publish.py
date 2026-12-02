"""Build the daily history and the GitHub Pages site: python -m cloud.publish

reports/  (committed to git - the permanent, versioned history)
  YYYY-MM-DD/dashboard.html.gz          that day's dashboard (gzipped, ~1/5 the size)
  YYYY-MM-DD/screeners.html             that day's screener tables
  YYYY-MM-DD/screeners/<type>/*.csv     the raw screener outputs
  manifest.json                         every date and its files

research/ (committed by the scheduled Claude write-ups)
  commentary/YYYY-MM-DD.md              market commentary on that day's dashboard
  screeners/YYYY-MM-DD.md               screener report: the top names researched

site/     (published to GitHub Pages, rebuilt each run from reports/ and research/)
  index.html                 latest dashboard
  commentary/                latest market commentary + every past one
  screener-reports/          latest screener report + every past one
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
article{background:#fff;border:1px solid var(--line);border-radius:8px;padding:28px 36px;max-width:860px;margin:0 auto 24px;font-size:15px;line-height:1.65}
article h1{font-size:26px;margin:0 0 6px}article h2{font-size:19px;color:var(--accent);margin:28px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}
article h3{font-size:16px;margin:20px 0 6px}article table{font-size:13px}article td,article th{white-space:normal}
article blockquote{margin:12px 0;padding:8px 14px;border-left:3px solid var(--accent);background:#f7f4f7;color:#333}
article a{color:#2F5CFF}.rec-up{color:var(--up);font-weight:700}.rec-down{color:var(--down);font-weight:700}.rec-flat{color:#7a6f5d;font-weight:700}
.archive{max-width:860px;margin:0 auto}.archive h2{font-size:16px}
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


# The site is one project with three tabs. Screener tables and History are
# still published, linked from inside the tabs rather than from the bar.
NAV = [('dashboard', 'index.html', 'Dashboard'), ('commentary', 'commentary/index.html', 'Market Commentary'),
       ('screeners', 'screener-reports/index.html', 'Screener Reports')]
TAB_CSS = ('.tabs{background:#333232;padding:0 24px;display:flex;align-items:flex-end;gap:4px;flex-wrap:wrap;'
           'font:15px -apple-system,Segoe UI,Arial,sans-serif;position:sticky;top:0;z-index:1000}'
           '.tabs .brand{color:#fff;font-weight:700;font-size:18px;margin-right:20px;padding:14px 0}'
           '.tabs a.tab{color:#ddd;text-decoration:none;padding:10px 16px;border-radius:6px 6px 0 0;margin-top:8px}'
           '.tabs a.tab:hover{color:#fff;background:#4a4848}'
           '.tabs a.tab.on{background:#f7f7f7;color:#222;font-weight:600}')

# write-ups committed by the scheduled Claude sessions: research/<kind>/YYYY-MM-DD.md
RESEARCH = {
    'commentary': dict(src='commentary', site='commentary', title='Market Commentary',
                       blurb='A daily read of the dashboard: what moved, why, and what it means for positioning.'),
    'screeners': dict(src='screeners', site='screener-reports', title='Screener Reports',
                      blurb="The day's screener names, researched: what's driving each move and a call on it."),
}
RESEARCH_DIR = settings.REPO_ROOT / 'research'


def _nav(prefix='', active=None):
    links = ''.join(f'<a class="tab{" on" if key == active else ""}" href="{prefix}{href}">{label}</a>'
                    for key, href, label in NAV)
    return f'<nav class="tabs"><span class="brand">Market Research</span>{links}</nav>'


def _page(title, body, prefix='', active=None):
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title><style>{CSS}{TAB_CSS}</style></head><body>{_nav(prefix, active)}<main>{body}</main></body></html>')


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
    return _page(f'Screeners {date}', body, prefix, 'screeners')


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


def _slug(folder):
    return re.sub(r'^\d+\.\s*', '', folder).replace(' & ', '-').replace(' ', '-').lower()


def _archived_files(date):
    """{screener folder: [csv paths]} from reports/<date>/screeners/."""
    base = settings.REPORTS_DIR / date / 'screeners'
    return {folder: sorted((base / _slug(folder)).glob('*.csv')) for folder, _ in settings.SCREENERS
            if (base / _slug(folder)).exists()}


def archive(date):
    """Copy today's outputs into reports/<date>/ (the committed history)."""
    folder_files, dashboard = collect_today(date)
    out = settings.REPORTS_DIR / date
    out.mkdir(parents=True, exist_ok=True)
    copied = {}
    for folder, files in folder_files.items():
        if not files:
            continue
        dst = out / 'screeners' / _slug(folder)
        dst.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copy2(f, dst / f.name)
        copied[folder] = sorted(dst / f.name for f in files)
    (out / 'screeners.html').write_text(screeners_html(date, copied, prefix='../../'), encoding='utf-8')
    if dashboard is not None:
        with open(dashboard, 'rb') as src, gzip.open(out / 'dashboard.html.gz', 'wb', compresslevel=9) as dst:
            shutil.copyfileobj(src, dst)
    data_dir = settings.OUTPUTS_DIR / 'E. Research Data'
    if data_dir.exists():   # inputs for the scheduled write-ups (cloud/research_data.py)
        (out / 'data').mkdir(exist_ok=True)
        for f in data_dir.glob('*.json'):
            shutil.copy2(f, out / 'data' / f.name)
    for f in settings.OUTPUTS_DIR.glob('_run_summary_*.json'):
        (out / 'data').mkdir(exist_ok=True)
        shutil.copy2(f, out / 'data' / f.name.lstrip('_'))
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


def _inject_nav(page, prefix=''):
    bar = f'<style>{TAB_CSS}</style>' + _nav(prefix, 'dashboard')
    return re.sub(r'(<body[^>]*>)', lambda m: m.group(1) + bar, page, count=1) if '<body' in page else bar + page


_REC = {'bullish': 'rec-up', 'follow the trend': 'rec-up', 'bearish': 'rec-down',
        'fade the move': 'rec-down', 'watch & hold': 'rec-flat', 'watch &amp; hold': 'rec-flat'}


def _md(text):
    import markdown
    out = markdown.markdown(text, extensions=['tables', 'sane_lists', 'toc'])

    def rec(mt):
        word = mt.group(2).strip()
        cls = _REC.get(word.lower().rstrip('.'))
        return f'{mt.group(1)}<span class="{cls}">{word}</span>' if cls else mt.group(0)
    # colour the call: green = Bullish / Follow the Trend, red = Bearish / Fade the Move
    out = re.sub(r'(<strong>Recommendation:?</strong>:?\s*)([A-Za-z &;]+?)(?=[.<]|$)', rec, out)
    out = re.sub(r'(<td>)(Bullish|Bearish|Fade the Move|Follow the Trend|Watch &amp; Hold)(?=</td>)', rec, out)
    return out


def research_reports():
    """{kind: [(date, path), ...] newest first} for every committed write-up."""
    found = {}
    for kind, spec in RESEARCH.items():
        d = RESEARCH_DIR / spec['src']
        files = sorted(d.glob('????-??-??.md'), reverse=True) if d.exists() else []
        found[kind] = [(f.stem, f) for f in files]
    return found


def build_research(site, reports):
    for kind, spec in RESEARCH.items():
        out = site / spec['site']
        out.mkdir(parents=True, exist_ok=True)
        items = reports.get(kind, [])
        archive_list = ''.join(f'<li><a href="{date}.html">{date}</a></li>' for date, _ in items)
        archive_html = (f'<div class="archive"><h2>All {spec["title"].lower()}</h2><ul class="dates">{archive_list}</ul>'
                        '<p class="note">Past dashboards and the raw screener tables are in the '
                        '<a href="../history/index.html">archive</a>.</p></div>' if items else '')
        for date, path in items:
            body = f'<article>{_md(path.read_text(encoding="utf-8"))}</article>' + archive_html
            (out / f'{date}.html').write_text(_page(f'{spec["title"]} {date}', body, '../', kind), encoding='utf-8')
        if items:
            latest = (out / f'{items[0][0]}.html').read_text(encoding='utf-8')
            (out / 'index.html').write_text(latest, encoding='utf-8')
        else:
            body = (f'<article><h1>{spec["title"]}</h1><p>{html.escape(spec["blurb"])}</p>'
                    '<p class="note">The first one is published after the next daily run.</p></article>')
            (out / 'index.html').write_text(_page(spec['title'], body, '../', kind), encoding='utf-8')
    return {k: [d for d, _ in v] for k, v in reports.items()}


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
        # rebuilt from the archived CSVs so every page carries the current tabs
        page = screeners_html(latest_scr, _archived_files(latest_scr), prefix='../')
        (site / 'screeners' / 'index.html').write_text(page, encoding='utf-8')

    reports = research_reports()
    written = {k: {date for date, _ in v} for k, v in reports.items()}
    items = []
    for i, d in enumerate(days):
        day_dir = site / 'history' / d['date']
        day_dir.mkdir(parents=True)
        src = settings.REPORTS_DIR / d['date']
        links = []
        if (src / 'screeners').exists():
            (day_dir / 'screeners.html').write_text(
                screeners_html(d['date'], _archived_files(d['date']), prefix='../../'), encoding='utf-8')
            links.append(f'<a href="{d["date"]}/screeners.html">screeners</a>')
        if (src / 'screeners').exists():
            shutil.copytree(src / 'screeners', day_dir / 'screeners')
        if d['dashboard'] and i < KEEP_DASHBOARDS:
            page = gzip.open(src / 'dashboard.html.gz', 'rt', encoding='utf-8').read()
            (day_dir / 'dashboard.html').write_text(_inject_nav(page, '../../'), encoding='utf-8')
            links.insert(0, f'<a href="{d["date"]}/dashboard.html">dashboard</a>')
        elif d['dashboard']:
            links.insert(0, f'<span class="note">dashboard in repo: reports/{d["date"]}/dashboard.html.gz</span>')
        if d['date'] in written.get('commentary', ()):
            links.append(f'<a href="../commentary/{d["date"]}.html">commentary</a>')
        if d['date'] in written.get('screeners', ()):
            links.append(f'<a href="../screener-reports/{d["date"]}.html">screener report</a>')
        items.append(f'<li><b>{d["date"]}</b> - {" · ".join(links)}</li>')
    body = ('<h2 style="margin-top:0">History</h2><p class="note">Dashboards for the last '
            f'{KEEP_DASHBOARDS} days open here; older ones are kept (gzipped) in the repo under reports/.</p>'
            f'<ul class="dates" style="columns:2">{"".join(items)}</ul>')
    (site / 'history' / 'index.html').write_text(_page('History', body, '../'), encoding='utf-8')

    research = build_research(site, reports)
    site_m = dict(m, research=research, latest_dashboard=f'index.html' if latest_dash else None,
                  dashboard_date=latest_dash, screeners_date=latest_scr,
                  latest_screeners='screeners/index.html' if latest_scr else None)
    (site / 'manifest.json').write_text(json.dumps(site_m, indent=2), encoding='utf-8')
    (site / 'latest.json').write_text(json.dumps(dict(dashboard_date=latest_dash, screeners_date=latest_scr,
                                                      commentary_date=(research.get('commentary') or [None])[0],
                                                      screener_report_date=(research.get('screeners') or [None])[0],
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
