/* Caustics background for the landing hero.
   Ported to plain JS from Kokonut UI's "Caustics Background"
   (https://kokonutui.com, @dorianbaffier, MIT licence), as kept in
   njauyeung/ui-ux-library. Light from a pool floor, ripples on click and on a
   quick pointer pass, and a soft floor shadow under anything marked
   data-shadow ("text" for words, "box" for shapes). Colours come from the CSS
   variables --water and --caustic, so the light/dark switch follows. */
(function () {
  const root = document.querySelector('[data-caustics]');
  if (!root) return;
  const canvas = root.querySelector('canvas');
  const gl = canvas.getContext('webgl2', {alpha: false, antialias: false, depth: false});
  if (!gl) return;                               // no WebGL2: the plain --water background stays

  const RIPPLES = 12, CELL = 150, SHADOW_X = 16, SHADOW_Y = 30, SHADOW_BLUR = 7, WAKE_SPEED = 0.25, WAKE_EVERY = 70;
  const VERTEX = `#version 300 es
in vec2 aPos;out vec2 vUv;void main(){vUv=aPos*0.5+0.5;gl_Position=vec4(aPos,0.0,1.0);}`;
  const FRAGMENT = `#version 300 es
precision highp float;in vec2 vUv;out vec4 o;
uniform vec2 uRes;uniform float uTime;uniform vec4 uRipples[${RIPPLES}];uniform sampler2D uMask;
uniform vec3 uWater;uniform vec3 uLight;uniform vec2 uShadow;
const float TAU=6.28318530718;
vec2 hash(vec2 p){p=vec2(dot(p,vec2(127.1,311.7)),dot(p,vec2(269.5,183.3)));return fract(sin(p)*43758.5453);}
float caustic(vec2 p,float t){vec2 q=p;
  p+=0.34*vec2(sin(p.y*1.3+t*0.9),cos(p.x*1.1-t*0.7));
  p+=0.12*vec2(sin(p.y*3.1-t),cos(p.x*2.7+t*1.2));
  vec2 n=floor(p);vec2 f=fract(p);float f1=8.0;float f2=8.0;
  for(int j=-1;j<=1;j++){for(int i=-1;i<=1;i++){vec2 g=vec2(float(i),float(j));
    vec2 o=0.5+0.42*sin(t+TAU*hash(n+g));vec2 r=g+o-f;float d=dot(r,r);
    if(d<f1){f2=f1;f1=d;}else if(d<f2){f2=d;}}}
  float edge=sqrt(f2)-sqrt(f1);
  float line=pow(1.0-smoothstep(0.0,0.14,edge),2.0);float halo=1.0-smoothstep(0.0,0.32,edge);
  float glint=0.6+0.4*sin(q.x*0.55+t*0.6)*cos(q.y*0.45-t*0.5);
  return (line*0.85+halo*0.18)*glint;}
void main(){vec2 px=vec2(vUv.x,1.0-vUv.y)*uRes;vec2 bend=vec2(0.0);float focus=0.0;
  for(int k=0;k<${RIPPLES};k++){vec4 r=uRipples[k];float age=uTime-r.z;
    if(r.w<=0.0||age<0.0||age>4.0){continue;}
    vec2 d=px-r.xy;float dist=length(d);float x=dist-age*240.0;
    float env=r.w*exp(-age*0.8)*exp(-x*x/2600.0)/(1.0+dist*0.002);
    bend+=(d/max(dist,1.0))*sin(x*0.085)*env*26.0;focus+=cos(x*0.085)*env;}
  vec2 uv=(px+bend)/${CELL}.0;float t=uTime*0.5;float c=caustic(uv,t);
  c=max(c,caustic(uv*1.9+7.3,t*0.8+3.0)*0.22);
  c=clamp(c*(1.0+focus*1.2)+focus*0.4,0.0,1.0);
  vec2 sway=vec2(sin(uTime*0.7),cos(uTime*0.55))*2.5;
  vec2 s=(px-uShadow-bend*1.4-sway)/uRes;float shade=texture(uMask,s).r;
  vec3 fl=uWater*(1.0-shade*0.08);vec3 col=mix(fl,uLight,c*(1.0-shade*0.9));o=vec4(col,1.0);}`;

  function compile(type, src) { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    return gl.getShaderParameter(s, gl.COMPILE_STATUS) ? s : null; }
  const vs = compile(gl.VERTEX_SHADER, VERTEX), fs = compile(gl.FRAGMENT_SHADER, FRAGMENT), prog = gl.createProgram();
  if (!vs || !fs) return;
  gl.attachShader(prog, vs); gl.attachShader(prog, fs); gl.bindAttribLocation(prog, 0, 'aPos'); gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;
  const at = n => gl.getUniformLocation(prog, n);
  const u = {res: at('uRes'), time: at('uTime'), ripples: at('uRipples'), mask: at('uMask'), water: at('uWater'), light: at('uLight'), shadow: at('uShadow')};
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  const tex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tex);
  [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]
    .forEach(([k, v]) => gl.texParameteri(gl.TEXTURE_2D, k, v));
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, 1, 1, 0, gl.RED, gl.UNSIGNED_BYTE, new Uint8Array([0]));
  gl.useProgram(prog); gl.uniform1i(u.mask, 0); gl.uniform2f(u.shadow, SHADOW_X, SHADOW_Y);

  const probe = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const rgb = c => { probe.clearRect(0, 0, 1, 1); probe.fillStyle = c; probe.fillRect(0, 0, 1, 1); const d = probe.getImageData(0, 0, 1, 1).data; return [d[0] / 255, d[1] / 255, d[2] / 255]; };
  const colors = () => { const cs = getComputedStyle(root); gl.uniform3fv(u.water, rgb(cs.getPropertyValue('--water').trim())); gl.uniform3fv(u.light, rgb(cs.getPropertyValue('--caustic').trim())); };

  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const maskCanvas = document.createElement('canvas'), ripples = new Float32Array(RIPPLES * 4);
  const born = performance.now(), clock = () => (performance.now() - born) / 1000;
  let next = 0, raf = 0, visible = true, onScreen = true, W = 0, H = 0;
  const draw = t => { gl.uniform1f(u.time, t); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4); };
  const drop = (x, y, s) => { ripples.set([x, y, clock(), s], next * 4); next = (next + 1) % RIPPLES; gl.uniform4fv(u.ripples, ripples); };

  function mask() {
    const r = root.getBoundingClientRect();
    maskCanvas.width = Math.max(1, Math.round(r.width)); maskCanvas.height = Math.max(1, Math.round(r.height));
    const c = maskCanvas.getContext('2d'); c.fillStyle = '#000'; c.fillRect(0, 0, maskCanvas.width, maskCanvas.height);
    c.filter = `blur(${SHADOW_BLUR}px)`; c.fillStyle = '#fff';
    root.querySelectorAll('[data-shadow]').forEach(el => {
      const b = el.getBoundingClientRect(), x = b.left - r.left, y = b.top - r.top;
      if (el.dataset.shadow === 'text') {
        const st = getComputedStyle(el); c.font = `${st.fontWeight} ${st.fontSize} ${st.fontFamily}`; c.letterSpacing = st.letterSpacing;
        c.textBaseline = 'alphabetic'; const m = c.measureText(el.textContent);
        c.fillText(el.textContent, x, y + (b.height + m.fontBoundingBoxAscent - m.fontBoundingBoxDescent) / 2);
      } else { c.beginPath(); c.roundRect(x, y, b.width, b.height, parseFloat(getComputedStyle(el).borderRadius) || 0); c.fill(); }
    });
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, maskCanvas);
  }
  function build() {
    const r = root.getBoundingClientRect(); W = r.width; H = r.height; if (W < 2 || H < 2) return;
    const dpr = Math.min(devicePixelRatio || 1, 1.5);
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    gl.viewport(0, 0, canvas.width, canvas.height); gl.uniform2f(u.res, W, H);
    mask(); draw(reduce ? 8 : clock());
  }
  const frame = () => { raf = 0; if (!visible) return; draw(clock()); raf = requestAnimationFrame(frame); };
  const start = () => { if (!raf && visible && !reduce) raf = requestAnimationFrame(frame); };

  colors(); gl.uniform4fv(u.ripples, ripples); build(); canvas.style.opacity = 1; start();
  setTimeout(() => { if (!reduce) drop(W * 0.68, H * 0.3, 1.1); }, 500);
  document.fonts && document.fonts.ready.then(build);
  // only re-measure on a real width change, not the phone address bar showing/hiding
  let lastW = 0; new ResizeObserver(() => { const w = Math.round(root.getBoundingClientRect().width); if (w !== lastW) { lastW = w; build(); } }).observe(root);
  new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; visible = onScreen && document.visibilityState === 'visible'; start(); }).observe(root);
  document.addEventListener('visibilitychange', () => { visible = onScreen && document.visibilityState === 'visible'; start(); });
  document.addEventListener('mr-theme', () => { colors(); if (reduce) draw(8); });

  const local = e => { const r = root.getBoundingClientRect(); return {x: e.clientX - r.left, y: e.clientY - r.top}; };
  const hand = {x: 0, y: 0, t: 0, wake: 0};
  if (!reduce) {
    root.addEventListener('pointermove', e => { const p = local(e), now = e.timeStamp, dt = Math.max(1, now - hand.t);
      const sp = Math.hypot(p.x - hand.x, p.y - hand.y) / dt;
      if (hand.t && sp > WAKE_SPEED && now - hand.wake > WAKE_EVERY) { drop(p.x, p.y, Math.min(0.45, sp * 0.25)); hand.wake = now; }
      hand.x = p.x; hand.y = p.y; hand.t = now; });
    root.addEventListener('pointerleave', () => { hand.t = 0; });
    root.addEventListener('pointerdown', e => { if (e.target.closest('a,button,input')) return; const p = local(e); drop(p.x, p.y, 1.4); });
  }
})();
