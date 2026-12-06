/* bk.js (market-research site): dependency-free SVG charts in the Bklit style (area, line, sparkline,
   bar, heatmap, gauge, ring). Each chart is a <div class="bk" data-i="N">;
   its spec is BK[N]. Charts redraw at their real pixel size. */
{
const NS = 'http://www.w3.org/2000/svg';
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const PAL = () => [1, 2, 3, 4, 5].map(i => css('--chart-' + i));
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const fmt = v => v == null || isNaN(v) ? '–' : Math.abs(v) >= 1e5 ? v.toLocaleString('en-US', {maximumFractionDigits: 0})
  : Math.abs(v) >= 100 ? v.toLocaleString('en-US', {maximumFractionDigits: 1}) : v.toLocaleString('en-US', {maximumFractionDigits: 2});
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const pd = s => { const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(s); return m ? Date.UTC(+m[1], m[2] - 1, +m[3]) : NaN; };
const dlab = t => { const d = new Date(t); return `${MON[d.getUTCMonth()]} ${d.getUTCDate()}, ${d.getUTCFullYear()}`; };

function ticks(lo, hi, n) {
  if (!(hi > lo)) { hi = lo + 1; lo = lo - 1; }
  const step0 = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(step0)), e = step0 / p;
  const step = (e >= 5 ? 10 : e >= 2 ? 5 : e >= 1 ? 2 : 1) * p;
  const out = []; for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toPrecision(12));
  return out;
}
// monotone cubic interpolation (same shape as d3.curveMonotoneX)
function smooth(pts) {
  const n = pts.length; if (n < 3) return pts.map((p, i) => (i ? 'L' : 'M') + p[0].toFixed(1) + ',' + p[1].toFixed(1)).join('');
  const dx = [], m = [], t = [];
  for (let i = 0; i < n - 1; i++) { dx[i] = pts[i + 1][0] - pts[i][0]; m[i] = (pts[i + 1][1] - pts[i][1]) / (dx[i] || 1); }
  t[0] = m[0]; t[n - 1] = m[n - 2];
  for (let i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : 3 * (dx[i - 1] + dx[i]) / ((2 * dx[i] + dx[i - 1]) / m[i - 1] + (dx[i] + 2 * dx[i - 1]) / m[i]);
  let d = `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
  for (let i = 0; i < n - 1; i++) {
    const h = dx[i] / 3;
    d += `C${(pts[i][0] + h).toFixed(1)},${(pts[i][1] + t[i] * h).toFixed(1)} ${(pts[i + 1][0] - h).toFixed(1)},${(pts[i + 1][1] - t[i + 1] * h).toFixed(1)} ${pts[i + 1][0].toFixed(1)},${pts[i + 1][1].toFixed(1)}`;
  }
  return d;
}
// split a series at gaps (null values) into runs of [x, y] pixel points
function runs(xs, ys, sx, sy) {
  const out = []; let cur = [];
  xs.forEach((x, i) => { const y = ys[i]; if (y == null || isNaN(y) || isNaN(x)) { if (cur.length) out.push(cur); cur = []; } else cur.push([sx(x), sy(y)]); });
  if (cur.length) out.push(cur);
  return out;
}
let gid = 0;
const tip = document.createElement('div'); tip.className = 'bk-tip'; document.body.appendChild(tip);
function showTip(html, ev) {
  tip.innerHTML = html; tip.style.opacity = 1;
  const r = tip.getBoundingClientRect(); let x = ev.clientX + 14, y = ev.clientY + 14;
  if (x + r.width > innerWidth - 8) x = ev.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = ev.clientY - r.height - 14;
  tip.style.transform = `translate(${x}px,${y}px)`;
}
const hideTip = () => { tip.style.opacity = 0; };

// Legend text for a chart's band lines: σ bands, or a named range ("2021-2025 max (band)" -> "2021-2025 range").
const bandLabel = series => { const b = series.filter(s => s.band);
  if (b.some(s => /σ/.test(s.name))) return '±1/2/3σ bands';
  const n = (b[0].name || '').replace(/\s*(max|min)?\s*\(band\)\s*$/i, '').trim();
  return n ? esc(n) + ' range' : 'range'; };
/* ── time-series / category line & area ─────────────────────────────── */
function line(el, sp, spark) {
  const legendN = spark ? 0 : sp.traces.filter(t => !t.band).length;
  const W = el.clientWidth, H = el.clientHeight - (legendN > 1 ? 30 : 0); if (!W || !H) return;
  const cat = sp.xcat, pal = PAL();
  const series = sp.traces.map((t, k) => ({...t, xs: cat ? t.x.map((_, i) => i) : t.x.map(pd),
    color: (c => c && c[0] === '@' ? css(c.slice(1)) : c)(t.color || (spark ? sp.color : pal[k % pal.length]))}));
  const main = series.filter(s => !s.band);
  const two = series.some(s => s.axis === 'y2');
  const m = spark ? {l: 2, r: 2, t: 6, b: 2} : {l: W < 520 ? 8 : 52, r: two ? 52 : 14, t: 10, b: 26};
  const xsAll = series.flatMap(s => s.xs.filter(x => !isNaN(x)));
  const x0 = Math.min(...xsAll), x1 = Math.max(...xsAll);
  const ext = ax => { const v = series.filter(s => (s.axis || 'y') === ax).flatMap(s => s.y.filter(y => y != null && !isNaN(y)));
    if (!v.length) return [0, 1]; let lo = Math.min(...v), hi = Math.max(...v), pad = (hi - lo) * 0.08 || Math.abs(hi) * 0.05 || 1;
    if (sp.zero && lo >= 0) return [0, hi + pad]; return [lo - pad, hi + pad]; };
  const [a0, a1] = ext('y'), [b0, b1] = two ? ext('y2') : [0, 1];
  const sx = x => m.l + (x - x0) / ((x1 - x0) || 1) * (W - m.l - m.r);
  const syA = y => H - m.b - (y - a0) / (a1 - a0) * (H - m.t - m.b);
  const syB = y => H - m.b - (y - b0) / (b1 - b0) * (H - m.t - m.b);
  let g = '';
  if (!spark) {
    ticks(a0, a1, H < 200 ? 3 : 4).forEach(v => { const y = syA(v); if (y < m.t - 1 || y > H - m.b + 1) return;
      g += `<line x1="${m.l}" x2="${W - m.r}" y1="${y}" y2="${y}" class="bk-grid"/>`;
      if (W >= 520) g += `<text x="${m.l - 8}" y="${y + 4}" text-anchor="end" class="bk-ax">${esc(fmt(v))}</text>`; });
    if (two && W >= 520) ticks(b0, b1, 4).forEach(v => { const y = syB(v); if (y < m.t - 1 || y > H - m.b + 1) return;
      g += `<text x="${W - m.r + 8}" y="${y + 4}" class="bk-ax">${esc(fmt(v))}</text>`; });
    // x labels
    if (cat) { const lab = sp.traces[0].x, every = Math.ceil(lab.length / Math.max(2, Math.floor((W - m.l - m.r) / 64)));
      lab.forEach((l, i) => { if (i % every === 0) g += `<text x="${sx(i)}" y="${H - 6}" text-anchor="middle" class="bk-ax">${esc(l)}</text>`; }); }
    else { const n = Math.max(2, Math.floor((W - m.l - m.r) / 90)), span = x1 - x0;
      for (let k = 0; k <= n; k++) { const t = x0 + span * k / n, d = new Date(t);
        const lab = span > 400 * 864e5 ? `${MON[d.getUTCMonth()]} '${String(d.getUTCFullYear()).slice(2)}` : `${MON[d.getUTCMonth()]} ${d.getUTCDate()}`;
        g += `<text x="${sx(t)}" y="${H - 6}" text-anchor="${k === 0 ? 'start' : k === n ? 'end' : 'middle'}" class="bk-ax">${lab}</text>`; } }
  }
  let defs = '', paths = '';
  const byName = Object.fromEntries(series.map(s => [s.name, s]));
  [3, 2, 1].forEach(k => { const up = byName['+' + k + 'σ'], dn = byName['-' + k + 'σ']; if (!up || !dn) return;
    const ru = runs(up.xs, up.y, sx, syA), rd = runs(dn.xs, dn.y, sx, syA);
    ru.forEach((r, j) => { const d = rd[j]; if (!d) return;
      paths += `<path d="${smooth(r)}L${[...d].reverse().map(p => p.join(',')).join('L')}Z" fill="${main[0].color}" fill-opacity="${[0, .13, .09, .05][k]}" class="bk-area"/>`; }); });
  series.forEach(s => {
    const sy = s.axis === 'y2' ? syB : syA, rs = runs(s.xs, s.y, sx, sy);
    if (s.band) { if (!/^[+-]\dσ$/.test(s.name)) rs.forEach(r => paths += `<path d="${smooth(r)}" class="bk-band" stroke="${s.color}"/>`); return; }
    const fill = spark || s.fill || main.length === 1;
    if (fill) { const id = 'g' + (++gid);
      defs += `<linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${s.color}" stop-opacity="${spark ? .32 : .26}"/><stop offset="1" stop-color="${s.color}" stop-opacity="0"/></linearGradient>`;
      rs.forEach(r => paths += `<path d="${smooth(r)}L${r[r.length - 1][0]},${H - m.b}L${r[0][0]},${H - m.b}Z" fill="url(#${id})" class="bk-area"/>`); }
    rs.forEach(r => paths += `<path d="${smooth(r)}" class="bk-line${s.dash ? ' dash' : ''}" stroke="${s.color}" pathLength="1"/>`);
    if (s.markers) rs.forEach(r => r.forEach(p => paths += `<circle cx="${p[0]}" cy="${p[1]}" r="2.6" fill="${s.color}"/>`));
  });
  // last-point dot
  main.forEach(s => { const sy = s.axis === 'y2' ? syB : syA; for (let i = s.y.length - 1; i >= 0; i--) if (s.y[i] != null && !isNaN(s.xs[i])) {
    paths += `<circle cx="${sx(s.xs[i])}" cy="${sy(s.y[i])}" r="3" fill="${s.color}" class="bk-end"/>`; break; } });
  const leg = legendN > 1 ? `<div class="bk-chips">${main.map(s => `<span><i style="background:${s.color}"></i>${esc(s.name)}${s.axis === 'y2' ? ' <em>right axis</em>' : ''}</span>`).join('')}${series.some(s => s.band) ? '<span><i class="rib" style="background:' + main[0].color + '"></i>' + bandLabel(series) + '</span>' : ''}</div>` : '';
  el.innerHTML = leg + `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}"><defs>${defs}</defs>${g}${paths}
    <line class="bk-cross" y1="${m.t}" y2="${H - m.b}" x1="-9" x2="-9"/><g class="bk-dots"></g>
    <rect x="${m.l}" y="0" width="${W - m.l - m.r}" height="${H}" fill="transparent" class="bk-hit"/></svg>`;
  const svg = el.querySelector('svg'), cross = svg.querySelector('.bk-cross'), dots = svg.querySelector('.bk-dots');
  const base = main[0];
  svg.querySelector('.bk-hit').addEventListener('pointermove', ev => {
    const bx = svg.getBoundingClientRect(), px = ev.clientX - bx.left;
    const xv = x0 + (px - m.l) / (W - m.l - m.r) * (x1 - x0);
    let bi = 0, bd = Infinity; base.xs.forEach((x, i) => { const d = Math.abs(x - xv); if (d < bd && base.y[i] != null) { bd = d; bi = i; } });
    const X = sx(base.xs[bi]); cross.setAttribute('x1', X); cross.setAttribute('x2', X);
    let rows = '', dd = '';
    main.forEach(s => { let j = cat ? bi : s.xs.indexOf(base.xs[bi]); if (j < 0) return; const v = s.y[j]; if (v == null) return;
      const sy = s.axis === 'y2' ? syB : syA; dd += `<circle cx="${X}" cy="${sy(v)}" r="4" fill="${s.color}" class="bk-dot"/>`;
      rows += `<div class="r"><i style="background:${s.color}"></i><span>${esc(s.name || sp.label || '')}</span><b>${esc(fmt(v))}</b></div>`; });
    dots.innerHTML = dd; cross.style.opacity = 1;
    showTip(`<div class="d">${esc(cat ? sp.traces[0].x[bi] : dlab(base.xs[bi]))}</div>${rows}`, ev);
  });
  svg.querySelector('.bk-hit').addEventListener('pointerleave', () => { hideTip(); dots.innerHTML = ''; cross.style.opacity = 0; });
  if (!el.dataset.drawn && !reduce) { el.dataset.drawn = 1; svg.classList.add('anim'); }
}

/* ── bars (vertical or horizontal) ──────────────────────────────────── */
function bars(el, sp) {
  const W = el.clientWidth, H = el.clientHeight; if (!W || !H) return;
  const t = sp.traces[0], hor = sp.horizontal, cats = hor ? t.y : t.x, vals = hor ? t.x : t.y;
  const max = Math.max(...vals.map(Math.abs)) || 1, pal = PAL();
  if (hor) {
    const m = {l: 70, r: 44, t: 6, b: 6}, bh = (H - m.t - m.b) / cats.length;
    el.innerHTML = `<svg width="${W}" height="${H}">${cats.map((c, i) => { const w = Math.abs(vals[i]) / max * (W - m.l - m.r), y = m.t + i * bh;
      return `<g class="bk-bar" data-k="${esc(c)}" data-v="${esc(fmt(vals[i]))}"><text x="${m.l - 8}" y="${y + bh / 2 + 4}" text-anchor="end" class="bk-ax">${esc(c)}</text>
      <rect x="${m.l}" y="${y + bh * .18}" width="${w}" height="${bh * .64}" rx="4" fill="${pal[0]}"/><text x="${m.l + w + 6}" y="${y + bh / 2 + 4}" class="bk-ax">${esc(fmt(vals[i]))}</text></g>`; }).join('')}</svg>`;
  } else {
    const m = {l: 10, r: 10, t: 18, b: 26}, bw = (W - m.l - m.r) / cats.length;
    el.innerHTML = `<svg width="${W}" height="${H}">${cats.map((c, i) => { const h = Math.abs(vals[i]) / max * (H - m.t - m.b), x = m.l + i * bw;
      return `<g class="bk-bar" data-k="${esc(c)}" data-v="${esc(fmt(vals[i]))}"><rect x="${x + bw * .2}" y="${H - m.b - h}" width="${bw * .6}" height="${h}" rx="5" fill="${pal[0]}"/>
      <text x="${x + bw / 2}" y="${H - m.b - h - 6}" text-anchor="middle" class="bk-ax">${esc(fmt(vals[i]))}</text>
      <text x="${x + bw / 2}" y="${H - 8}" text-anchor="middle" class="bk-ax">${esc(W < 520 ? String(c).slice(0, 8) : c)}</text></g>`; }).join('')}</svg>`;
  }
  el.querySelectorAll('.bk-bar').forEach(b => { b.addEventListener('pointermove', ev => showTip(`<div class="d">${b.dataset.k}</div><div class="r"><b>${b.dataset.v}</b></div>`, ev)); b.addEventListener('pointerleave', hideTip); });
}

/* ── heatmap (correlation matrix) ───────────────────────────────────── */
function heat(el, sp) {
  const W = el.clientWidth, H = el.clientHeight; if (!W || !H) return;
  const t = sp.traces[0], xs = t.x, ys = t.y, z = t.z, m = {l: 48, t: 8, r: 8, b: 40};
  const cw = (W - m.l - m.r) / xs.length, ch = (H - m.t - m.b) / ys.length, pos = css('--chart-1'), neg = css('--chart-5');
  let g = '';
  ys.forEach((yl, r) => xs.forEach((xl, c) => { const v = z[r][c]; if (v == null) return;
    g += `<rect class="bk-cell" x="${m.l + c * cw + 1}" y="${m.t + r * ch + 1}" width="${cw - 2}" height="${ch - 2}" rx="3" fill="${v >= 0 ? pos : neg}" fill-opacity="${(0.08 + 0.92 * Math.min(1, Math.abs(v))).toFixed(2)}" data-t="${esc(yl)} × ${esc(xl)}" data-v="${v.toFixed(2)}"/>`; }));
  ys.forEach((l, r) => g += `<text x="${m.l - 6}" y="${m.t + r * ch + ch / 2 + 4}" text-anchor="end" class="bk-ax">${esc(l)}</text>`);
  xs.forEach((l, c) => g += `<text x="${m.l + c * cw + cw / 2}" y="${H - m.b + 16}" text-anchor="middle" class="bk-ax">${esc(l)}</text>`);
  el.innerHTML = `<svg width="${W}" height="${H}">${g}</svg>`;
  el.querySelectorAll('.bk-cell').forEach(c => { c.addEventListener('pointermove', ev => showTip(`<div class="d">${c.dataset.t}</div><div class="r"><span>correlation</span><b>${c.dataset.v}</b></div>`, ev)); c.addEventListener('pointerleave', hideTip); });
}

/* ── gauge (semicircle with regime bands) ───────────────────────────── */
function gauge(el, sp) {
  const W = el.clientWidth, H = el.clientHeight; if (!W || !H) return;
  const r = Math.min(W / 2 - 60, H - 74), cx = W / 2, cy = H - 52, lo = sp.min, hi = sp.max;
  const ang = v => Math.PI * (1 - (Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo));
  const pt = (a, rr) => [cx + rr * Math.cos(a), cy - rr * Math.sin(a)];
  const arc = (v0, v1, rr) => { const [x0, y0] = pt(ang(v0), rr), [x1, y1] = pt(ang(v1), rr); return `M${x0},${y0}A${rr},${rr} 0 0 1 ${x1},${y1}`; };
  let g = sp.bands.map(b => `<path d="${arc(b.from, b.to, r)}" stroke="${css(b.color)}" stroke-width="14" fill="none" stroke-opacity=".9"/>`).join('');
  sp.bands.forEach(b => { const [x, y] = pt(ang((b.from + b.to) / 2), r + 24); g += `<text x="${x}" y="${y + 4}" text-anchor="${x < cx - 5 ? 'end' : x > cx + 5 ? 'start' : 'middle'}" class="bk-ax">${esc(b.label)}</text>`; });
  const [nx, ny] = pt(ang(sp.value), r - 22);
  g += `<line class="bk-needle" x1="${cx}" y1="${cy}" x2="${nx}" y2="${ny}" style="--a:${(90 - ang(sp.value) * 180 / Math.PI).toFixed(1)}deg"/><circle cx="${cx}" cy="${cy}" r="6" class="bk-hub"/>`;
  g += `<text x="${cx}" y="${cy + 40}" text-anchor="middle" class="bk-big">${esc(fmt(sp.value))}</text>`;
  el.innerHTML = `<svg width="${W}" height="${H}">${g}</svg>`;
}

/* ── ring (concentric progress rings) ───────────────────────────────── */
function ring(el, sp) {
  const W = el.clientWidth, H = el.clientHeight; if (!W || !H) return;
  const cx = Math.min(W, H) / 2 + 6, cy = H / 2, R = Math.min(W, H) / 2 - 10, max = Math.max(...sp.items.map(i => i.value)) || 1, pal = PAL();
  let g = '';
  sp.items.forEach((it, k) => { const rr = R - k * 16, c = 2 * Math.PI * rr, f = it.value / max;
    g += `<circle cx="${cx}" cy="${cy}" r="${rr}" class="bk-track"/><circle cx="${cx}" cy="${cy}" r="${rr}" stroke="${pal[k]}" class="bk-ring"
      stroke-dasharray="${(c * f).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 ${cx} ${cy})" style="--c:${c.toFixed(1)}"/>`; });
  const leg = sp.items.map((it, k) => `<div class="r"><i style="background:${pal[k]}"></i><span>${esc(it.label)}</span><b>${esc(fmt(it.value))}</b></div>`).join('');
  el.innerHTML = `<svg width="${Math.min(W, H) + 12}" height="${H}">${g}</svg><div class="bk-leg">${leg}</div>`;
}

/* frame slider: swaps x/y from the chosen snapshot, then redraws */
function framed(el, sp, fn) {
  let bar = el.querySelector(':scope > .bk-slide'), box = el.querySelector(':scope > .bk-body');
  if (!bar) {
    el.innerHTML = `<div class="bk-body"></div><div class="bk-slide"><span class="v"></span><input type="range" min="0" max="${sp.frames.length - 1}" value="${sp.active}" aria-label="snapshot"><button aria-label="play">▶</button></div>`;
    bar = el.querySelector('.bk-slide'); box = el.querySelector('.bk-body');
    const inp = bar.querySelector('input'), btn = bar.querySelector('button'); let timer = null;
    inp.oninput = () => { sp.active = +inp.value; framed(el, sp, fn); };
    btn.onclick = () => { if (timer) { clearInterval(timer); timer = null; btn.textContent = '▶'; return; }
      if (+inp.value === sp.frames.length - 1) inp.value = 0; btn.textContent = '❚❚';
      timer = setInterval(() => { if (+inp.value >= sp.frames.length - 1) { btn.click(); return; } inp.value = +inp.value + 1; inp.oninput(); }, 350); };
  }
  const f = sp.frames[sp.active];
  f.traces.forEach((t, i) => { if (sp.traces[i]) { sp.traces[i].x = t.x; sp.traces[i].y = t.y; } });
  const h3 = el.closest('.featured-chart')?.querySelector('h3');
  if (h3 && /\d{4}-\d\d-\d\d$/.test(h3.dataset.t ??= h3.textContent) && /^\d{4}-\d\d-\d\d$/.test(f.name || '')) h3.textContent = h3.dataset.t.replace(/\d{4}-\d\d-\d\d$/, f.name);
  bar.querySelector('.v').textContent = (sp.prefix || '') + (f.name || '');
  box.style.height = (el.clientHeight - 44) + 'px';
  el.dataset.drawn = 1; fn(box, sp);
}
const KIND = {line: (e, s) => line(e, s, false), spark: (e, s) => line(e, s, true), bar: bars, heat, gauge, ring};
const draw = el => { try { const sp = BK[+el.dataset.i]; sp.frames ? framed(el, sp, KIND[sp.kind]) : KIND[sp.kind](el, sp); } catch (e) { el.textContent = 'chart error: ' + e.message; } };
const seen = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { draw(e.target); seen.unobserve(e.target); sized.observe(e.target); } }), {rootMargin: '200px'});
let lastW = new WeakMap();
const sized = new ResizeObserver(es => es.forEach(e => { const w = Math.round(e.contentRect.width); if (lastW.get(e.target) !== w) { lastW.set(e.target, w); draw(e.target); } }));
document.querySelectorAll('.bk').forEach(el => seen.observe(el));
window.bkRedraw = () => document.querySelectorAll('.bk').forEach(el => { if (el.firstChild) draw(el); });
document.addEventListener('mr-theme', () => requestAnimationFrame(window.bkRedraw));
}
