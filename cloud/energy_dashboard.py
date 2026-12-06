"""Energy section of the daily dashboard (runs right after the `dashboard` step).

The dashboard itself is written by 03. Automation/a0_dashboard.py, which stays
unchanged. This module builds an "Energy" section from the `energy` table
(cloud/energy.py) with that script's own helpers (kpi_tile, subsection_html,
section_html, featured_chart_html), so the tiles and charts match the rest of
the page, and inserts it into the finished HTML before Screener highlights,
with a nav entry. restyle.py and dashboard_digest.py then pick it up like any
other section.

Tile colours follow the price read: a stock draw (or a demand rise) is green
because it is supportive for prices; a build is red.
"""
import importlib.util
import re
import sys

import pandas as pd
import plotly.graph_objects as go

from . import settings

SECTION_ID = 'energy'
TITLE = 'Energy'
DESC = ('Weekly EIA inventories (crude by hub and region, gasoline incl. RBOB, distillate incl. ULSD, '
        'natural gas storage) and monthly JODI stocks for the Black Sea and North Sea. Green = draw or '
        'stronger demand (supportive for prices); red = build.')

MBBL = 'million bbl'
# (series_id, label, favorable, scale, decimals, suffix, units_label)
SUBSECTIONS = [
    ('energy-crude', 'Crude Oil', [
        ('WCESTUS1', 'US Commercial Crude (ex-SPR)', 'down', 1e-3, 1, '', MBBL),
        ('W_EPC0_SAX_YCUOK_MBBL', 'Cushing, OK', 'down', 1e-3, 1, '', MBBL),
        ('WCESTP31', 'Gulf Coast (PADD 3) Crude', 'down', 1e-3, 1, '', MBBL),
        ('WCSSTUS1', 'Strategic Petroleum Reserve', None, 1e-3, 1, '', MBBL),
        ('WPULEUS3', 'Refinery Utilization', None, 1, 1, '%', ''),
        ('W_EPC0_VSD_NUS_DAYS', 'Crude Days of Supply', 'down', 1, 1, '', 'days'),
    ], [('WCESTUS1', 'US Commercial Crude (ex-SPR)'), ('W_EPC0_SAX_YCUOK_MBBL', 'Cushing, OK Crude')]),
    ('energy-gasoline', 'Gasoline (RBOB)', [
        ('WGTSTUS1', 'Total Motor Gasoline', 'down', 1e-3, 1, '', MBBL),
        ('W_EPOBGRR_SAE_NUS_MBBL', 'RBOB Blending Components', 'down', 1e-3, 1, '', MBBL),
        ('WGFUPUS2', 'Gasoline Demand (Product Supplied)', 'up', 1, 0, '', 'thousand b/d'),
        ('W_EPM0_VSD_NUS_DAYS', 'Gasoline Days of Supply', 'down', 1, 1, '', 'days'),
    ], [('WGTSTUS1', 'US Motor Gasoline Stocks')]),
    ('energy-distillate', 'Distillate (Diesel / Heating Oil)', [
        ('WDISTUS1', 'Total Distillate', 'down', 1e-3, 1, '', MBBL),
        ('WD0ST_NUS_1', 'ULSD (15 ppm and under)', 'down', 1e-3, 1, '', MBBL),
        ('WDISTP11', 'East Coast (PADD 1) Distillate', 'down', 1e-3, 1, '', MBBL),
        ('WDIUPUS2', 'Distillate Demand (Product Supplied)', 'up', 1, 0, '', 'thousand b/d'),
    ], [('WDISTUS1', 'US Distillate Stocks')]),
    ('energy-natgas', 'Natural Gas Storage', [
        ('NW2_EPG0_SWO_R48_BCF', 'Lower 48 Working Gas', 'down', 1, 0, '', 'Bcf'),
        ('NW2_EPG0_SSO_R33_BCF', 'South Central Salt', 'down', 1, 0, '', 'Bcf'),
        ('NW2_EPG0_SWO_R31_BCF', 'East', 'down', 1, 0, '', 'Bcf'),
        ('NW2_EPG0_SWO_R32_BCF', 'Midwest', 'down', 1, 0, '', 'Bcf'),
    ], [('NW2_EPG0_SWO_R48_BCF', 'Lower 48 Working Gas')]),
    ('energy-brent', 'Black Sea / North Sea (JODI, monthly)', [
        ('JODI_RU_CRUDEOIL', 'Russia Crude', 'down', 1e-3, 1, '', MBBL),
        ('JODI_KZ_CRUDEOIL', 'Kazakhstan Crude', 'down', 1e-3, 1, '', MBBL),
        ('JODI_TR_CRUDEOIL', 'Turkey Crude', 'down', 1e-3, 1, '', MBBL),
        ('JODI_NO_CRUDEOIL', 'Norway Crude', 'down', 1e-3, 1, '', MBBL),
        ('JODI_NL_GASDIES', 'Netherlands Gasoil/Diesel', 'down', 1e-3, 1, '', MBBL),
        ('JODI_NL_GASOLINE', 'Netherlands Gasoline', 'down', 1e-3, 1, '', MBBL),
    ], []),
]
NAV = [(t, a) for a, t, _, _ in SUBSECTIONS]


def _dashboard_module():
    """a0_dashboard.py's helpers, loaded as a library (its main() doesn't run)."""
    name = '_a0_dashboard_lib'
    if name in sys.modules:
        return sys.modules[name]
    path = settings.AUTOMATION_DIR / 'a0_dashboard.py'
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load(store):
    store.ensure_table('energy')
    if not store.local_exists('energy'):
        return {}
    df = store.cursor().execute('SELECT series_id, date, value FROM energy ORDER BY series_id, date').df()
    df['date'] = pd.to_datetime(df['date'])
    return {sid: g.set_index('date')['value'] for sid, g in df.groupby('series_id')}


def seasonal_chart(dm, s, label, units):
    """This year vs last year vs the prior five years' range and average, by week of year."""
    cvp = dm.cvp
    s = s.dropna()
    last = s.index[-1]
    yr = last.year
    w = pd.DataFrame({'v': s.values, 'y': s.index.year, 'wk': s.index.isocalendar().week.astype(int).clip(1, 52).values})
    piv = w.groupby(['y', 'wk'])['v'].last().unstack(0)
    prior = [y for y in range(yr - 5, yr) if y in piv.columns]
    if len(prior) < 5 or yr not in piv.columns:
        return ''
    weeks = list(range(1, 53))
    piv = piv.reindex(weeks)
    cats = [f'Wk {k}' for k in weeks]
    lo, hi, avg = piv[prior].min(axis=1), piv[prior].max(axis=1), piv[prior].mean(axis=1)

    def tr(vals, name, **kw):
        return go.Scatter(x=cats, y=[None if pd.isna(v) else round(float(v), 1) for v in vals], name=name,
                          mode='lines', **kw)
    band = dict(width=1, color=cvp.NEUTRAL, dash='dot')
    fig = go.Figure([
        tr(hi, f'{prior[0]}-{prior[-1]} max (band)', line=band, showlegend=False),
        tr(lo, f'{prior[0]}-{prior[-1]} min (band)', line=band, showlegend=False),
        tr(avg, f'5-yr avg ({prior[0]}-{prior[-1]})', line=dict(width=2, color=cvp.NEUTRAL, dash='dash')),
        tr(piv[yr - 1], str(yr - 1), line=dict(width=2, color=cvp.CATEGORICAL[1])),
        tr(piv[yr], str(yr), line=dict(width=3, color=cvp.CATEGORICAL[0])),
    ])
    fig.update_layout(title=dict(text=f'{label}: {yr} vs 5-year range'))
    fig = cvp._finalize(fig, height=380, show_legend=True, ylabel=units, has_title=True)
    note = (f'Weekly level ({units}) by week of year: {yr} and {yr - 1} against the minimum-maximum range '
            f'(dotted) and average (dashed) of {prior[0]}-{prior[-1]}. Latest week ending '
            f'{last:%Y-%m-%d}. Source: EIA.')
    return dm.featured_chart_html(fig, note=note)


def build_section(store):
    dm = _dashboard_module()
    data = _load(store)
    if not data:
        return None
    blocks = []
    for anchor, title, tiles_spec, charts in SUBSECTIONS:
        tiles = ''
        for sid, label, fav, scale, dec, suffix, units in tiles_spec:
            s = data.get(sid)
            if s is None or s.dropna().empty:
                if sid.startswith('JODI_'):
                    continue          # JODI coverage varies by country; skip rather than show a blank tile
                tiles += dm.kpi_tile(label, sid, None, sid)
                continue
            df = (s * scale).to_frame(sid)
            tiles += dm.kpi_tile(label, sid, df, sid, decimals=dec, suffix=suffix, favorable=fav,
                                 chart_points=52 if not sid.startswith('JODI_') else 24, units_label=units)
        charts_html = ''
        for sid, label in charts:
            if sid in data:
                scale = next(t[3] for t in tiles_spec if t[0] == sid)
                units = next(t[6] for t in tiles_spec if t[0] == sid)
                charts_html += seasonal_chart(dm, data[sid] * scale, label, units)
        if anchor == 'energy-brent':
            charts_html += ('<div class="chart-note">No free weekly inventory series exists for Brent or the '
                            'Black Sea. JODI is monthly and about two months behind; Brent futures (BZ=F) are '
                            'under Commodities.</div>')
        if tiles or charts_html:
            blocks.append(dm.subsection_html(title, tiles, charts_html, anchor_id=anchor))
    if not blocks:
        return None
    return f'''
    <section class="section" id="{SECTION_ID}">
      <h2>{TITLE}</h2>
      <div class="section-desc">{DESC}</div>
      {"".join(blocks)}
    </section>'''


def _nav_item():
    links = ''.join(f'<a href="#{a}">{t}</a>' for t, a in NAV)
    return (f'<div class="nav-item"><a href="#{SECTION_ID}">{TITLE}</a>'
            f'<div class="dropdown">{links}</div></div>')


def insert(html, section):
    """Put the section before Screener highlights (or at the end) and add its nav entry."""
    if f'id="{SECTION_ID}"' in html:          # already added (rerun of the step)
        return html
    m = re.search(r'<section class="section" id="screener-highlights"', html)
    if m:
        html = html[:m.start()] + section + '\n' + html[m.start():]
    else:
        html = html.replace('<footer>', section + '\n<footer>', 1)
    nav = re.search(r'<div class="nav-item"><a href="#screener-highlights">', html)
    if nav:
        html = html[:nav.start()] + _nav_item() + html[nav.start():]
    else:
        html = html.replace('</nav>', _nav_item() + '</nav>', 1)
    return html


def run(store):
    files = sorted(settings.DASHBOARD_DIR.glob('*_daily_dashboard.html'), key=lambda p: p.stat().st_mtime)
    if not files:
        print('[energy_dashboard] no dashboard file - skipped')
        return 'no dashboard'
    section = build_section(store)
    if section is None:
        print('[energy_dashboard] no energy data yet - skipped')
        return 'no data'
    path = files[-1]
    path.write_text(insert(path.read_text(encoding='utf-8'), section), encoding='utf-8')
    print(f'[energy_dashboard] added to {path.name}')
    return 'ok'
