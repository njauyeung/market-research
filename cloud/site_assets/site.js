/* market-research site: light/dark switch, and on the home page the three
   tabs (Dashboard, Commentary, Screeners) that fade between panels and keep
   each panel's scroll position. */
(function () {
  const root = document.documentElement, body = document.body;

  const btn = document.getElementById('theme');
  if (btn) btn.addEventListener('click', () => {
    const t = root.dataset.theme === 'light' ? 'dark' : 'light';
    root.dataset.theme = t;
    try { localStorage.setItem('mr-theme', t); } catch (e) {}
    btn.setAttribute('aria-label', t === 'light' ? 'Switch to dark mode' : 'Switch to light mode');
    document.dispatchEvent(new Event('mr-theme'));
  });

  // sliding pill under the active tab
  const place = () => document.querySelectorAll('.seg').forEach(seg => {
    const on = seg.querySelector('a.on'), ind = seg.querySelector('.ind');
    if (!on || !ind || !on.offsetWidth) return;
    ind.style.width = on.offsetWidth + 'px'; ind.style.transform = `translateX(${on.offsetLeft}px)`;
  });
  addEventListener('resize', place);
  document.fonts && document.fonts.ready.then(place);
  place();

  if (!body.classList.contains('home')) return;

  const TABS = ['dashboard', 'commentary', 'screeners'];
  const content = document.getElementById('content');
  const bar = () => parseFloat(getComputedStyle(root).getPropertyValue('--bar')) || 56;
  const top = () => content.getBoundingClientRect().top + scrollY - bar() + 1;
  const pos = {};
  let cur = null;

  function show(tab, how) {
    if (!TABS.includes(tab)) tab = 'dashboard';
    const past = scrollY >= top() - 4;
    if (cur && cur !== tab && past) pos[cur] = scrollY - top();
    if (cur !== tab) {
      document.querySelectorAll('.panel').forEach(p => p.classList.toggle('on', p.id === 'p-' + tab));
      document.querySelectorAll('[data-tab]').forEach(a => { const on = a.dataset.tab === tab; a.classList.toggle('on', on); a.setAttribute('aria-selected', on); });
      place();
    }
    if (how === 'hero') scrollTo({top: top(), behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
    else if (how === 'jump' || (how === 'bar' && past)) scrollTo({top: top() + (pos[tab] || 0), behavior: 'instant'});
    if (cur !== tab) history.replaceState(null, '', '#' + tab);
    cur = tab;
  }

  // the bar slides in once the hero tabs scroll out of view
  const heroTabs = document.querySelector('.hero .seg');
  new IntersectionObserver(([e]) => body.classList.toggle('scrolled', !e.isIntersecting && e.boundingClientRect.top < 0))
    .observe(heroTabs);

  document.addEventListener('click', e => {
    const a = e.target.closest('a[href]');
    if (!a || a.target === '_blank' || e.metaKey || e.ctrlKey || e.shiftKey) return;
    if (a.dataset.tab) { e.preventDefault(); show(a.dataset.tab, a.closest('.hero') ? 'hero' : 'bar'); return; }
    if (a.classList.contains('hint')) { e.preventDefault(); show(cur, 'hero'); return; }
    const u = new URL(a.href, location.href), base = new URL('.', location.href);
    if (u.origin !== location.origin || !u.pathname.startsWith(base.pathname)) return;
    const rel = u.pathname.slice(base.pathname.length), d = body.dataset;
    let tab = null;
    if (rel === '' || rel === 'index.html') tab = TABS.includes(u.hash.slice(1)) ? u.hash.slice(1) : (u.hash ? null : 'dashboard');
    else if (rel === 'dashboard.html') tab = 'dashboard';
    else if (rel === 'commentary/index.html' || rel === `commentary/${d.commentary}.html`) tab = 'commentary';
    else if (rel === 'screener-reports/index.html' || rel === `screener-reports/${d.screeners}.html`) tab = 'screeners';
    if (tab) { e.preventDefault(); pos[tab] = 0; show(tab, 'jump'); }
  });
  addEventListener('hashchange', () => { const t = location.hash.slice(1); if (TABS.includes(t)) show(t, 'jump'); });

  const first = location.hash.slice(1);
  show(TABS.includes(first) ? first : 'dashboard');
  if (TABS.includes(first)) requestAnimationFrame(() => scrollTo({top: top(), behavior: 'instant'}));
})();
