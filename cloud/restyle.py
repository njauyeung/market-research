"""Restyle the pipeline's Plotly dashboard for the site.

The dashboard HTML comes from the original scripts in 03. Automation/ and is
left untouched in reports/. Here we take its content (tiles, notes, tables,
expanders) and swap every Plotly chart for a placeholder that
site_assets/bk.js draws as plain SVG. Returns the dashboard markup and the
chart specs (data only, no chart library).
"""
import base64
import json
import re

import numpy as np
from bs4 import BeautifulSoup

DT = {'f8': '<f8', 'f4': '<f4', 'i1': 'i1', 'i2': '<i2', 'i4': '<i4', 'u1': 'u1', 'u2': '<u2', 'u4': '<u4'}
DATE = re.compile(r'\d{4}-\d\d-\d\d')


def _clean(x):
    return None if isinstance(x, float) and x != x else x


def _arr(v):
    """Plotly arrays come as lists or as base64 typed arrays ({dtype, bdata, shape})."""
    if isinstance(v, dict) and 'bdata' in v:
        a = np.frombuffer(base64.b64decode(v['bdata']), dtype=DT[v['dtype']])
        if 'shape' in v:
            a = a.reshape([int(s) for s in str(v['shape']).split(',')])
        if a.ndim == 2:
            return [[None if np.isnan(x) else round(float(x), 4) for x in r] for r in a.tolist()]
        return [_clean(x) for x in a.tolist()]
    if isinstance(v, list):
        return [[_clean(x) for x in r] if isinstance(r, list) else _clean(r) for r in v]
    return v


def _num(v):
    return [None if x is None else round(float(x), 4) for x in _arr(v)]


def _title(layout):
    t = layout.get('title')
    t = t.get('text') if isinstance(t, dict) else t
    return re.sub(r'<[^>]+>', ' ', t).strip() if t else None


def _bar(t0):
    hor = t0.get('orientation') == 'h'
    return {'x': _num(t0['x']) if hor else _arr(t0['x']), 'y': _arr(t0['y']) if hor else _num(t0['y'])}


def _spec(traces, layout):
    t0 = traces[0]
    if t0.get('type') == 'heatmap':
        sp = {'kind': 'heat', 'traces': [{'x': _arr(t0['x']), 'y': _arr(t0['y']), 'z': _arr(t0['z'])}]}
    elif t0.get('type') == 'bar':
        sp = {'kind': 'bar', 'horizontal': t0.get('orientation') == 'h', 'traces': [_bar(t0)]}
    else:
        xs = _arr(t0.get('x', []))
        out = []
        for t in traces:
            ln = t.get('line') or {}
            name = t.get('name') or ''
            band = ln.get('dash') in ('dot', 'dash') and ('σ' in name or 'band' in name.lower()
                                                             or not t.get('showlegend', True))
            out.append({'x': _arr(t.get('x', [])), 'y': _num(t.get('y', [])), 'name': name,
                        'axis': 'y2' if t.get('yaxis') == 'y2' else 'y',
                        'dash': bool(ln.get('dash')) and not band, 'band': band,
                        'fill': bool(t.get('fill')), 'markers': 'markers' in (t.get('mode') or ''), 'color': None})
        sp = {'kind': 'line', 'traces': out,
              'xcat': bool(xs) and isinstance(xs[0], str) and not DATE.match(xs[0])}
    sp['label'] = _title(layout)
    return sp


def _parse(script):
    s = script.string or ''
    dec = json.JSONDecoder()
    i = s.find('Plotly.newPlot(')
    traces, j = dec.raw_decode(s, s.find('[', s.find(',', i)))
    layout, _ = dec.raw_decode(s, s.find('{', j))
    frames = None
    k = s.find('addFrames(')
    if k >= 0:
        frames, _ = dec.raw_decode(s, s.find('[', k))
    return traces, layout, frames


def convert(page):
    """(dashboard markup, chart specs) from the pipeline's dashboard HTML."""
    soup = BeautifulSoup(page, 'html.parser')
    specs = []
    for div in soup.select('div.plotly-graph-div'):
        wrap, script = div.parent, div.find_next('script')
        try:
            traces, layout, frames = _parse(script)
        except Exception as e:  # keep the rest of the page if one chart can't be read
            print(f'[restyle] chart skipped ({e})')
            continue
        sp = _spec(traces, layout)
        m = re.search(r'height:\s*(\d+)px', wrap.get('style', ''))
        h = int(m.group(1)) if m else 300
        tile = wrap.find_parent(class_='tile')
        if tile is not None and sp['kind'] == 'line':
            sp['kind'] = 'spark'
            delta = tile.select_one('.tile-delta')
            cls = delta.get('class', []) if delta else []
            sp['color'] = '@--up' if 'bullish' in cls else '@--down' if 'bearish' in cls else '@--chart-1'
            h = 64
        else:
            card = wrap.find_parent(class_='featured-chart')
            if card is not None and card.find('h3') is None and sp.get('label'):
                t = soup.new_tag('h3')
                t.string = sp['label']
                wrap.insert_before(t)
            if sp['kind'] == 'line' and len([t for t in sp['traces'] if not t['band']]) > 1:
                h += 30                                  # legend row
        if frames and sp['kind'] in ('line', 'bar'):     # snapshot slider (yield curve, forward curves...)
            sl = (layout.get('sliders') or [{}])[0]
            sp['frames'] = [{'name': f.get('name'), 'traces': [_bar(f['data'][0])] if sp['kind'] == 'bar' else
                             [{'x': _arr(t.get('x', [])), 'y': _num(t.get('y', []))} for t in f['data']]}
                            for f in frames]
            sp['active'] = sl.get('active', len(frames) - 1)
            sp['prefix'] = (sl.get('currentvalue') or {}).get('prefix', '')
            h += 44
        wrap.replace_with(soup.new_tag('div', attrs={'class': 'bk', 'data-i': str(len(specs)),
                                                     'style': f'height:{h}px'}))
        specs.append(sp)
        if script is not None and script.parent is not None:
            script.decompose()

    for s in soup.find_all(['script', 'style']):
        s.decompose()
    body = soup.body or soup
    for ln in body.find_all('link'):           # "Details" cells are written as <link>; keep them as text
        ln.name = 'span'
        ln.attrs = {'class': 'details'}
    for ln in (soup.head.find_all('link') if soup.head else []):
        ln.decompose()
    foot = body.find('footer')
    if foot is not None:                        # Plotly zoom/drag no longer applies
        txt = re.sub(r'Charts are interactive \(.*?\)\.', 'Hover a chart for exact values.', foot.get_text(' ', strip=True), flags=re.S)
        foot.string = txt
    _extras(soup, specs)
    return ''.join(str(c) for c in body.contents), specs


def _extras(soup, specs):
    """Two summary charts built only from figures already on the page."""
    vix = None
    for t in soup.select('.tile'):
        label = t.select_one('.tile-label')     # placeholder tiles (".tile-missing") have no label
        if label is not None and label.get_text(strip=True).upper().startswith('VIX'):
            try:
                vix = float(t.select_one('.tile-value').find(string=True, recursive=False).replace(',', ''))
            except Exception:
                pass
    eq = soup.find(id='equities')
    if vix is not None and eq is not None and eq.select_one('.tile-grid') is not None:
        specs.append({'kind': 'gauge', 'value': vix, 'min': 10, 'max': 50, 'bands': [
            {'from': 10, 'to': 20, 'label': 'calm', 'color': '--up'},
            {'from': 20, 'to': 36, 'label': 'elevated', 'color': '--chart-3'},
            {'from': 36, 'to': 50, 'label': 'stress', 'color': '--down'}]})
        eq.select_one('.tile-grid').insert_after(BeautifulSoup(
            f'<div class="featured-chart"><h3>Volatility regime</h3><div class="chart-note">Today\'s VIX against '
            f'the 20 and 36 regime lines.</div><div class="bk" data-i="{len(specs) - 1}" style="height:200px"></div></div>',
            'html.parser'))
    sh = soup.find(id='screener-highlights')
    if sh is not None:
        items = []
        for h3 in sh.select('h3'):
            tbl = h3.find_next('table')
            n = len(tbl.select('tbody tr')) or max(0, len(tbl.select('tr')) - 1) if tbl is not None else 0
            if n:
                items.append({'label': re.sub(r'\s*\(.*?\)\s*$', '', h3.get_text(strip=True))[:30], 'value': n})
        if items:
            specs.append({'kind': 'ring', 'items': items[:5]})
            anchor = sh.select_one('.section-desc') or sh.find('h2')
            anchor.insert_after(BeautifulSoup(
                f'<div class="featured-chart"><h3>Names per screen</h3><div class="chart-note">Rows in each '
                f'screener table below.</div><div class="bk" data-i="{len(specs) - 1}" style="height:190px"></div></div>',
                'html.parser'))


def specs_script(specs):
    return '<script>const BK=' + json.dumps(specs, separators=(',', ':')).replace('</', '<\\/') + ';</script>'
