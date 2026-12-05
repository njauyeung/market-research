/* Background Paths for the landing hero ("Calm by default").
   Ported to plain JS from Kokonut UI's "Background Paths" v2
   (https://kokonutui.com/docs/backgrounds/background-paths, @dorianbaffier,
   MIT licence), as kept in njauyeung/ui-ux-library. A ribbon of lines in
   three depth layers that keeps flowing in one colour; the cursor parts the
   lines around it. The colour is the hero's text colour (--hero-ink), so the
   light/dark switch follows. */
(function () {
  const root = document.querySelector('[data-paths]');
  if (!root) return;
  const canvas = root.querySelector('canvas');
  const ctx = canvas && canvas.getContext('2d');
  if (!ctx) return;

  const COUNT = 42, SPREAD = 1, ANGLE = -8, SPEED = 1;
  const SAMPLES = 64, OVERSCAN = 0.06, DRAW_MS = 1400, DRAW_STAGGER_MS = 40, PART_RADIUS = 150, PART_PUSH = 56;
  const LAYERS = [
    {width: 1, opacity: 0.16, phase: 0.6, pace: 0.7, part: 0.45},
    {width: 1.25, opacity: 0.26, phase: 0.3, pace: 0.85, part: 0.75},
    {width: 1.5, opacity: 0.4, phase: 0, pace: 1, part: 1},
  ];
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const slope = Math.tan(ANGLE * Math.PI / 180);
  const interactive = !reduceMotion;
  const perLayer = Math.max(1, Math.round(COUNT / LAYERS.length));
  const frame = {width: 0, height: 0, time: 40, drawn: new Array(perLayer * LAYERS.length).fill(reduceMotion ? 1 : 0),
                 pointer: {x: 0, y: 0, amount: 0, on: false}};
  const xs = new Float32Array(SAMPLES + 1), ys = new Float32Array(SAMPLES + 1);
  const EASE_OUT = t => 1 - (1 - t) ** 3;
  let color = getComputedStyle(canvas).color;

  function lineY(s, u, layer, band) {
    const t = frame.time * layer.pace, x = u * frame.width;
    const center = frame.height * 0.5 + slope * (x - frame.width / 2) +
      band * 0.1 * Math.sin(Math.PI * 2 * (0.75 * u + 0.1) + layer.phase + t * 0.35);
    const turn = 0.22 + 0.09 * Math.sin(t * 0.21 + layer.phase);
    const breathe = 0.3 * Math.sin(t * 0.5 + s * 4 + layer.phase);
    const twist = Math.cos(Math.PI * (u - turn) + s * (0.6 + breathe) + layer.phase);
    return center + s * SPREAD * band * twist;
  }

  function part(x, y, strength) {
    const p = frame.pointer;
    if (p.amount < 0.001) return y;
    const dx = x - p.x, dy = y - p.y;
    const falloff = Math.exp(-(dx * dx + dy * dy) / (PART_RADIUS * PART_RADIUS));
    const side = dy / (Math.abs(dy) + 24);
    return y + side * falloff * PART_PUSH * strength * p.amount;
  }

  function paint() {
    const {width, height} = frame;
    ctx.clearRect(0, 0, width, height);
    ctx.strokeStyle = color;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    const band = Math.min(height, width * 1.1);
    LAYERS.forEach((layer, li) => {
      ctx.lineWidth = layer.width;
      for (let i = 0; i < perLayer; i++) {
        const drawn = frame.drawn[li * perLayer + i] ?? 1;
        if (drawn <= 0) continue;
        const s = perLayer === 1 ? 0 : i / (perLayer - 1) - 0.5;
        const last = Math.max(1, Math.ceil(SAMPLES * drawn));
        for (let k = 0; k <= last; k++) {
          const u = -OVERSCAN + (k / SAMPLES) * (1 + OVERSCAN * 2);
          const x = u * width, y = lineY(s, u, layer, band);
          xs[k] = x;
          ys[k] = interactive ? part(x, y, layer.part) : y;
        }
        ctx.globalAlpha = layer.opacity * (0.45 + 0.55 * (1 - Math.abs(s) * 2));
        ctx.beginPath();
        ctx.moveTo(xs[0], ys[0]);
        for (let k = 1; k < last; k++) ctx.quadraticCurveTo(xs[k], ys[k], (xs[k] + xs[k + 1]) / 2, (ys[k] + ys[k + 1]) / 2);
        ctx.lineTo(xs[last], ys[last]);
        ctx.stroke();
      }
    });
    ctx.globalAlpha = 1;
  }

  function resize() {
    const r = canvas.getBoundingClientRect(), dpr = Math.min(devicePixelRatio || 1, 2);
    frame.width = r.width; frame.height = r.height;
    canvas.width = Math.round(r.width * dpr); canvas.height = Math.round(r.height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    paint();
  }

  let start = 0, last = 0, raf = 0, visible = true, onScreen = true;
  function loop(now) {
    raf = 0;
    if (!start) { start = now; last = now; }
    const dt = Math.min((now - last) / 1000, 0.05);
    last = now;
    frame.time += dt * SPEED;
    const elapsed = now - start;
    for (let i = 0; i < frame.drawn.length; i++) {
      if (frame.drawn[i] < 1) {
        const local = (elapsed - (i % perLayer) * DRAW_STAGGER_MS) / DRAW_MS;
        frame.drawn[i] = EASE_OUT(Math.min(Math.max(local, 0), 1));
      }
    }
    const p = frame.pointer;
    p.amount += ((p.on ? 1 : 0) - p.amount) * 0.08;
    paint();
    if (visible) raf = requestAnimationFrame(loop);
  }
  function play() {
    if (!raf && visible && !reduceMotion) { last = performance.now(); raf = requestAnimationFrame(loop); }
  }

  resize();
  canvas.style.opacity = '1';
  new ResizeObserver(resize).observe(canvas);
  new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; visible = onScreen && !document.hidden; if (visible) play(); }).observe(root);
  document.addEventListener('visibilitychange', () => { visible = onScreen && !document.hidden; if (visible) play(); });
  // the theme switch only changes the inherited text colour
  new MutationObserver(() => { color = getComputedStyle(canvas).color; paint(); })
    .observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
  root.addEventListener('pointermove', e => {
    if (e.pointerType !== 'mouse' || !interactive) return;
    const r = canvas.getBoundingClientRect();
    frame.pointer.x = e.clientX - r.left; frame.pointer.y = e.clientY - r.top; frame.pointer.on = true; play();
  });
  root.addEventListener('pointerleave', () => { frame.pointer.on = false; play(); });
  play();
})();
