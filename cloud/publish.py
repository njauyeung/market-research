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
  index.html                 the tab shell: Dashboard / Market Commentary / Screener Reports
  dashboard.html             latest dashboard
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

from . import restyle, settings

KEEP_DASHBOARDS = 30          # dashboards kept uncompressed on the site (6 MB each)
DATE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})_')

# The site: a landing hero (Kokonut UI Background Paths) with three tabs, Dashboard,
# Commentary and Screeners, that fade between panels on one page (index.html).
# Screener tables, History and dated write-ups are inner pages sharing the bar.
# Styles, scripts and fonts live in cloud/site_assets/ and are copied to assets/.
ASSETS = Path(__file__).parent / 'site_assets'
TABS = [('dashboard', 'Dashboard'), ('commentary', 'Commentary'), ('screeners', 'Screeners')]
LEDE = 'Daily market dashboard, commentary and screener research, refreshed automatically every weekday.'
THEME_INIT = ("<script>try{document.documentElement.dataset.theme=localStorage.getItem('mr-theme')||'dark'}"
              "catch(e){document.documentElement.dataset.theme='dark'}</script>")
THEME_BTN = ('<button class="theme-btn" id="theme" type="button" aria-label="Switch light or dark mode">'
             '<svg class="moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
             'stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>'
             '<svg class="sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">'
             '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg></button>')


def _head(title, prefix=''):
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title>{THEME_INIT}'
            f'<link rel="preload" href="{prefix}assets/fonts/Satoshi-Variable.woff2" as="font" type="font/woff2" crossorigin>'
            f'<link rel="stylesheet" href="{prefix}assets/site.css"></head>')


def _seg(prefix='', active=None, home=False, shadow=False):
    links = ''.join(f'<a href="{"#" + key if home else prefix + "index.html#" + key}"{" data-tab=" + chr(34) + key + chr(34) if home else ""}'
                    f' role="tab" class="{"on" if key == active else ""}">{label}</a>' for key, label in TABS)
    return f'<nav class="seg" role="tablist"{" data-shadow=" + chr(34) + "box" + chr(34) if shadow else ""}><span class="ind"></span>{links}</nav>'


def _topbar(prefix='', active=None, home=False):
    return f'<header class="topbar"><a class="brand" href="{prefix}index.html">Market Research</a>{_seg(prefix, active, home)}</header>'


def _page(title, body, prefix='', active=None, extra=''):
    return (_head(f'{title} · Market Research', prefix) + f'<body class="page">{THEME_BTN}{_topbar(prefix, active)}'
            f'<main>{body}</main>{extra}<script src="{prefix}assets/site.js"></script></body></html>')


def _dashboard_page(page, prefix, title):
    """A dated dashboard as an inner page, with charts redrawn by bk.js."""
    markup, specs = restyle.convert(page)
    extra = restyle.specs_script(specs) + f'<script src="{prefix}assets/bk.js"></script>'
    return _page(title, f'<div class="dash">{markup}</div>', prefix, 'dashboard', extra)


def _root_links(fragment, folder):
    """Rewrite relative links in a write-up from its folder (commentary/...) to the site root."""
    import posixpath

    def fix(mt):
        href = mt.group(2)
        if re.match(r'^(?:[a-z]+:|#|/)', href):
            return mt.group(0)
        return mt.group(1) + posixpath.normpath(posixpath.join(folder, href)) + mt.group(3)
    return re.sub(r'(href=")([^"]+)(")', fix, fragment)


def home_page(dash_date, dash, panels, latest):
    """index.html: hero, then the three panels. dash = (markup, specs) or None."""
    words = ''.join(f'<span data-shadow="text">{w}</span>{" " if i == 0 else ""}' for i, w in enumerate(('Market', 'Research')))
    eyebrow = f'Data as of {dash_date}' if dash_date else 'Daily research'
    if dash:
        dash_panel = f'<div class="dash">{dash[0]}</div>'
        charts = restyle.specs_script(dash[1]) + '<script src="assets/bk.js"></script>'
    else:
        dash_panel, charts = '<div class="prose"><article><h1>Dashboard</h1><p>No dashboard yet.</p></article></div>', ''
    return (_head('Market Research') +
            f'<body class="home" data-commentary="{latest.get("commentary") or ""}" data-screeners="{latest.get("screeners") or ""}">'
            f'{THEME_BTN}{_topbar("", "dashboard", home=True)}'
            '<section class="hero" data-paths><div class="paths" aria-hidden="true"><canvas></canvas></div><div class="hero-in">'
            f'<div class="eyebrow">{html.escape(eyebrow)}</div><h1>{words}</h1><p class="lede">{LEDE}</p>'
            f'{_seg("", "dashboard", home=True)}</div><a class="hint" href="#content">Scroll down</a></section>'
            '<div class="band" aria-hidden="true"></div><main id="content">'
            f'<section class="panel on" id="p-dashboard" role="tabpanel">{dash_panel}</section>'
            f'<section class="panel" id="p-commentary" role="tabpanel"><div class="prose commentary">{panels["commentary"]}</div></section>'
            f'<section class="panel" id="p-screeners" role="tabpanel"><div class="prose screeners">{panels["screeners"]}</div></section>'
            f'</main>{charts}<script src="assets/paths.js"></script><script src="assets/site.js"></script></body></html>')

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


RESEARCH = {
    'commentary': dict(src='commentary', site='commentary', title='Market Commentary',
                       blurb='A daily read of the dashboard: what moved, why, and what it means for positioning.'),
    'screeners': dict(src='screeners', site='screener-reports', title='Screener Reports',
                      blurb="The day's screener names, researched: what's driving each move and a call on it."),
}
RESEARCH_DIR = settings.REPO_ROOT / 'research'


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
    data_dir = settings.OUTPUTS_DIR / 'E. Research Data'
    if dashboard is None and not any(folder_files.values()) and not (data_dir.exists() and any(data_dir.glob('*.json'))):
        # A run that failed before producing anything (e.g. the database was unreachable)
        # must not commit an empty reports/<date>/: it would conflict with, and block,
        # the commit of a later successful run for the same date.
        print(f'[publish] nothing produced for {date}; not archiving')
        return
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
    """Dated pages for each write-up; returns ({kind: [dates]}, {kind: latest markup for the home panel})."""
    panels = {}
    for kind, spec in RESEARCH.items():
        out = site / spec['site']
        out.mkdir(parents=True, exist_ok=True)
        items = reports.get(kind, [])
        archive_list = ''.join(f'<li><a href="{date}.html">{date}</a></li>' for date, _ in items)
        archive_html = (f'<div class="archive"><h2>All {spec["title"].lower()}</h2><ul class="dates">{archive_list}</ul>'
                        '<p class="note">Past dashboards and the raw screener tables are in the '
                        '<a href="../history/index.html">archive</a>.</p></div>' if items else '')
        wrap = 'prose commentary' if kind == 'commentary' else 'prose'
        for date, path in items:
            body = f'<div class="{wrap}"><article>{_md(path.read_text(encoding="utf-8"))}</article>{archive_html}</div>'
            (out / f'{date}.html').write_text(_page(f'{spec["title"]} {date}', body, '../', kind), encoding='utf-8')
        if items:
            latest = f'<article>{_md(items[0][1].read_text(encoding="utf-8"))}</article>{archive_html}'
            (out / 'index.html').write_text((out / f'{items[0][0]}.html').read_text(encoding='utf-8'), encoding='utf-8')
        else:
            latest = (f'<article><h1>{spec["title"]}</h1><p>{html.escape(spec["blurb"])}</p>'
                      '<p class="note">The first one is published after the next daily run.</p></article>')
            (out / 'index.html').write_text(_page(spec['title'], f'<div class="{wrap}">{latest}</div>', '../', kind),
                                            encoding='utf-8')
        panels[kind] = _root_links(latest, spec['site'])
    return {k: [d for d, _ in v] for k, v in reports.items()}, panels


def build_site(m):
    site = settings.SITE_DIR
    if site.exists():
        shutil.rmtree(site)
    (site / 'screeners').mkdir(parents=True)
    (site / 'history').mkdir()
    days = m['days']

    shutil.copytree(ASSETS, site / 'assets')
    latest_dash = next((d['date'] for d in days if d['dashboard']), None)
    dash = None
    if latest_dash:
        page = gzip.open(settings.REPORTS_DIR / latest_dash / 'dashboard.html.gz', 'rt', encoding='utf-8').read()
        dash = restyle.convert(page)
    # old links to dashboard.html land on the Dashboard tab
    (site / 'dashboard.html').write_text('<!doctype html><meta charset="utf-8"><title>Market Research</title>'
                                         '<meta http-equiv="refresh" content="0; url=index.html#dashboard">'
                                         '<a href="index.html#dashboard">Dashboard</a>', encoding='utf-8')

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
            (day_dir / 'dashboard.html').write_text(_dashboard_page(page, '../../', f'Dashboard {d["date"]}'), encoding='utf-8')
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

    research, panels = build_research(site, reports)
    latest = {k: (v or [None])[0] for k, v in research.items()}
    (site / 'index.html').write_text(home_page(latest_dash, dash, panels, latest), encoding='utf-8')
    site_m = dict(m, research=research, latest_dashboard='dashboard.html' if latest_dash else None,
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
