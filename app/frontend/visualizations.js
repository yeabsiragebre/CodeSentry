import * as THREE from 'https://cdn.jsdelivr.net/npm/three@0.187.0/build/three.module.js';
import { Reflector } from 'https://cdn.jsdelivr.net/npm/three@0.187.0/examples/jsm/objects/Reflector.js';
import { RoundedBoxGeometry } from 'https://cdn.jsdelivr.net/npm/three@0.187.0/examples/jsm/geometries/RoundedBoxGeometry.js';
import { RoomEnvironment } from 'https://cdn.jsdelivr.net/npm/three@0.187.0/examples/jsm/environments/RoomEnvironment.js';
import { toCreasedNormals } from 'https://cdn.jsdelivr.net/npm/three@0.187.0/examples/jsm/utils/BufferGeometryUtils.js';
/* WebGL views (three.js r128) */
(() => {
const $ = (id) => document.getElementById(id);
if (!THREE) { document.querySelectorAll('canvas').forEach((c) => c.replaceWith(Object.assign(document.createElement('p'), { textContent: '3D view unavailable. The numbers are in the cards and table.' }))); return; }
const T = THREE, TAU = Math.PI * 2, FLAT = Math.PI / 2;
try { document.documentElement.dataset.mode = localStorage.getItem('cs-mode') || 'dark'; } catch {}
let VOLT, CYAN, HUES, INK, DIM, TICK, PLATE, OFF, CORE, LIGHT;
const theme = () => { LIGHT = document.documentElement.dataset.mode === 'light';
  [VOLT, CYAN, INK, DIM, TICK, PLATE, OFF, CORE] = LIGHT ? [0x2148ff, 0xff5a36, '#0e1022', '#585d76', 0x3a4270, 0x7f9bff, 0xd5d9ee, 0xc9d0ff] : [0xd4ff00, 0x56d8e8, '#f5f5f0', DIM, 0xdfe8d0, PLATE, OFF, CORE];
  HUES = [VOLT, VOLT, VOLT, VOLT]; };
theme();
const num = (v) => (v >= 10 ? Math.floor(v / 10) * 10 : 0), say = (v) => (v ? v.toLocaleString() : '<10');
const std = (color, o) => new T.MeshPhysicalMaterial({ color, metalness: 0.85, roughness: 0.24, clearcoat: 1, clearcoatRoughness: 0.08, ...o });
const metal = () => std(LIGHT ? 0xaab2c8 : 0x454c55, { metalness: 1, roughness: 0.2 }), lit = (c) => std(c, { metalness: 0.3, roughness: 0.26, emissive: c, emissiveIntensity: 0.08 });
const glass = () => std(0xffffff, { metalness: 0, roughness: 0.03, clearcoat: 1, transparent: true, opacity: 0.08, depthWrite: false });
const line = (color, opacity = 0.5) => new T.LineBasicMaterial({ color, transparent: true, opacity });
const mesh = (geo, m, parent, x = 0, y = 0, z = 0) => { const o = new T.Mesh(geo, m); o.position.set(x, y, z); o.castShadow = o.receiveShadow = !m.transparent; parent.add(o); return o; };
const box = (w, h, d, m, p, x, y, z) => mesh(new RoundedBoxGeometry(w, h, d, 4, Math.min(w, h, d) * 0.28), m, p, x, y, z);
const discs = {}, disc = (r, h, seg) => { const b = Math.min(h, r) * 0.22; return discs[[r, h, seg]] ||= toCreasedNormals(new T.LatheGeometry([[0, -h / 2], [r - b, -h / 2], [r, -h / 2 + b], [r, h / 2 - b], [r - b, h / 2], [0, h / 2]].map(([x, y]) => new T.Vector2(x, y)), seg), Math.PI / 5); };
const cyl = (r, h, m, p, x, y, z, seg = 128) => mesh(disc(r, h, seg === 6 ? 6 : Math.max(seg, 64)), m, p, x, y, z);
const hoop = (R, tube, m, p, y = 0) => { const o = mesh(new T.TorusGeometry(R, tube, 32, 256), m, p, 0, y); o.rotation.x = FLAT; return o; };
const lines = (points, m, p) => { const o = new T.LineSegments(new T.BufferGeometry().setFromPoints(points), m); p.add(o); return o; };
const V = (x, y, z) => new T.Vector3(x, y, z);
const ticks = (R, n, p, y) => { const m = new T.InstancedMesh(new T.BoxGeometry(0.2, 0.03, 0.028), lit(VOLT), n), o = new T.Object3D(); for (let j = 0; j < n; j++) { const q = j / n * TAU; o.position.set(Math.cos(q) * R, y, Math.sin(q) * R); o.rotation.y = -q; o.scale.x = j % 5 ? 0.5 : 1; o.updateMatrix(); m.setMatrixAt(j, o.matrix); } p.add(m); return m; };
const text = (s, size = 46, color = INK) => {
  const c = document.createElement('canvas'); c.width = 1024; c.height = 256; const g = c.getContext('2d');
  g.font = `600 ${size * 2}px Manrope, system-ui`; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillStyle = color; g.fillText(s, 512, 128);
  const o = new T.Sprite(new T.SpriteMaterial({ map: Object.assign(new T.CanvasTexture(c), { colorSpace: T.SRGBColorSpace, anisotropy: 8 }), transparent: true, depthWrite: false })); o.scale.set(4, 1, 1); return o;
};
const chips = (id, names, fn) => { const row = document.createElement('div'); row.className = 'row chips'; names.forEach((n, i) => { const b = document.createElement('button'); b.type = 'button'; b.textContent = n; b.setAttribute('aria-pressed', !i); b.onclick = () => { [...row.children].forEach((x) => x.setAttribute('aria-pressed', x === b)); fn(i); views.forEach((v) => { v.dirty = true; }); }; row.append(b); }); $(id).before(row); };

const views = [];
const LAB_DEFAULT_ZOOM = 0.45;
function view(id, dist, phi, build, onPick) {
  const cv = $(id); let R;
  try { R = new T.WebGLRenderer({ canvas: cv, antialias: true, alpha: true }); } catch { cv.replaceWith(Object.assign(document.createElement('p'), { textContent: '3D is not supported in this browser.' })); return; }
  R.setPixelRatio(Math.min(Math.max(devicePixelRatio, 1.5), 2)); R.toneMapping = T.ACESFilmicToneMapping; R.shadowMap.enabled = true; R.shadowMap.type = T.PCFSoftShadowMap; if (id === 'galaxy') R.setPixelRatio(Math.min(devicePixelRatio, 1.5));
  const calm = id === 'galaxy' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const defaultZoom = id === 'lab-scanner' ? LAB_DEFAULT_ZOOM : 1;
  const scene = new T.Scene(), cam = new T.PerspectiveCamera(34, 1, 0.1, 200), root = new T.Group(), ray = new T.Raycaster(), studio = new T.Scene();
  studio.background = new T.Color(0x14161a); [[12, 3, 0, 10, 3, 3], [2, 12, -10, 2, 3, 5], [2, 10, 10, 2, -2, 3], [10, 0.7, 0, -3, 10, 2], [0.6, 12, 5, 4, 9, 4]].forEach(([w, h, x, y, z, k]) => mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ color: new T.Color(k, k, k), side: T.DoubleSide }), studio, x, y, z).lookAt(0, 0, 0));
  scene.environment = new T.PMREMGenerator(R).fromScene(studio, 0.02).texture;
  const key = new T.DirectionalLight(0xffffff, 2.2); key.position.set(5, 12, 9); key.castShadow = true; key.shadow.mapSize.set(2048, 2048); key.shadow.bias = -0.0005;
  Object.assign(key.shadow.camera, { left: -12, right: 12, top: 12, bottom: -12 });
  const rim = new T.DirectionalLight(0xffffff, 0.9); rim.position.set(-8, 3, -6);
  const rc = document.createElement('canvas'); rc.width = rc.height = 128; const c = rc.getContext('2d'); c.strokeStyle = '#ffffff'; c.lineWidth = 3;
  for (let i = 0; i < 4; i++) { c.beginPath(); c.arc(64, 64, 52, i * TAU / 4 + 0.25, i * TAU / 4 + 1.25); c.stroke(); }
  const aim = new T.Sprite(new T.SpriteMaterial({ map: new T.CanvasTexture(rc), transparent: true, depthTest: false })); aim.visible = false;
  scene.add(root, key, rim, aim, new T.HemisphereLight(0xffffff, 0x0c1012, 0.6));
  let theta = 0, p = phi, vel = 0, drag = null, moved = 0, seen = false, t = 0, intro = 0, anim, hot, size = '', zoom = defaultZoom, zt = defaultZoom, goal = null, burst = 0, over = 0;
  const tip = $('tip'), v = { dirty: true }, look = V(0, 0, 0), want = V(0, 0, 0), mouse = new T.Vector2(), touchPoints = new Map();
  let pinchStart = 0, pinchZoom = 1, touchGestureMoved = false;
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const aimAt = (e) => { const b = cv.getBoundingClientRect(); mouse.set((e.clientX - b.left) / b.width * 2 - 1, 1 - (e.clientY - b.top) / b.height * 2); ray.setFromCamera(mouse, cam); return ray.intersectObjects(root.children, true).find((h) => h.object.userData.tip && h.object.parent.visible)?.object; };
  const reset = () => { theta = vel = 0; p = phi; zt = defaultZoom; goal = null; v.dirty = true; };
  const cur = { look: V(0, 0, 0), az: 0, el: phi, d: dist, k: 0 }, from = { look: V(0, 0, 0), az: 0, el: phi, d: dist }, to = V(0, 0, 0);
  let last = null, t0 = -1e9, settle = 0;
  const turnTo = (a) => Math.atan2(Math.sin(a), Math.cos(a));
  const fly = (node, still, far, sway) => {
    if (node) node.getWorldPosition(to); else to.set(0, 0, 0);
    if (node !== last) { from.look.copy(cur.look); from.az = cur.az; from.el = cur.el; from.d = cur.d; t0 = performance.now(); last = node; vel = 0; settle = 2;
      if (node) { const away = Math.hypot(to.x, to.z) > 1 ? Math.atan2(to.x, to.z) : cur.az; theta = away + Math.max(-1, Math.min(1, turnTo(cur.az - away))); p = Math.PI / 4; zt = 1; } }
    const tan = Math.tan(cam.fov * Math.PI / 360), fit = node ? Math.max(2.2 / (tan * cam.aspect), 1.75 / tan) * (node.userData.ownerPortal ? 0.84 : 1) : dist * Math.max(1, 1.5 / cam.aspect);
    const k = still ? 1 : Math.min(1, (performance.now() - t0) / 1250), e = k < 0.5 ? 4 * k ** 3 : 1 - (2 - 2 * k) ** 3 / 2;
    cur.look.copy(from.look).lerp(to, e); cur.az = from.az + turnTo(theta + (node ? 0 : sway) - from.az) * e; cur.el = from.el + (p - from.el) * e;
    cur.d = from.d + (fit * zt - from.d) * e + (still ? 0 : Math.sin(Math.PI * e) * Math.min(4, from.look.distanceTo(to) * 0.35)); cur.k = node ? e : 1 - e;
    const a = cur.az + far * 1.4, d = cur.d * (1 + far);
    cam.position.set(Math.sin(a) * Math.cos(cur.el) * d, Math.sin(cur.el) * d, Math.cos(a) * Math.cos(cur.el) * d).add(cur.look); cam.lookAt(cur.look);
    return k < 1 || settle-- > 0;
  };
  cv.onpointerdown = (e) => {
    if (id === 'galaxy' && e.pointerType === 'touch') {
      touchPoints.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (touchPoints.size === 1) { drag = [e.clientX, e.clientY]; moved = vel = 0; touchGestureMoved = false; }
      else {
        touchGestureMoved = true; moved = 15; drag = null;
        if (touchPoints.size === 2) { const [a, b] = [...touchPoints.values()]; pinchStart = Math.hypot(a.x - b.x, a.y - b.y); pinchZoom = zt; }
      }
    } else { drag = [e.clientX, e.clientY]; moved = vel = 0; }
    cv.focus({ preventScroll: true }); cv.setPointerCapture(e.pointerId);
  };
  cv.onpointermove = (e) => {
    if (id === 'galaxy' && e.pointerType === 'touch' && touchPoints.has(e.pointerId)) {
      touchPoints.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (touchPoints.size > 1) {
        const [a, b] = [...touchPoints.values()], distance = Math.hypot(a.x - b.x, a.y - b.y);
        if (pinchStart > 0) zt = clamp(pinchZoom * distance / pinchStart, 0.45, 1.6);
        touchGestureMoved = true; moved = 15; tip.hidden = true; v.dirty = true; return;
      }
    }
    if (drag) { const dx = e.clientX - drag[0], dy = e.clientY - drag[1]; vel = -dx * 0.005; theta += vel; p = clamp(p + dy * 0.004, -0.3, 1.4); moved += Math.abs(dx) + Math.abs(dy); drag = [e.clientX, e.clientY]; }
    hot = aimAt(e); over = 1; tip.hidden = !hot; cv.style.cursor = drag ? 'grabbing' : hot ? 'pointer' : 'grab';
    if (hot) { tip.textContent = hot.userData.tip; tip.style.left = `${Math.min(e.clientX + 16, innerWidth - 260)}px`; tip.style.top = `${e.clientY + 16}px`; }
    v.dirty = true;
  };
  cv.onpointerup = (e) => {
    if (id === 'galaxy' && e.pointerType === 'touch' && touchPoints.has(e.pointerId)) {
      const suppressTap = touchGestureMoved || touchPoints.size > 1 || moved > 14;
      touchPoints.delete(e.pointerId); drag = null;
      if (touchPoints.size) return;
      pinchStart = 0;
      if (suppressTap) { touchGestureMoved = false; v.dirty = true; return; }
      touchGestureMoved = false;
    }
    const o = aimAt(e); drag = null; if (moved > (e.pointerType === 'touch' && id === 'galaxy' ? 14 : 6)) return; burst = 1;
    if (!o) { goal = null; zt = defaultZoom; return; }
    if (!o.userData.noFocus) { goal = o; zt = 0.62; }
    if (onPick && o.userData.key !== undefined) onPick(o.userData.key);
  };
  cv.onpointercancel = () => { drag = null; touchPoints.clear(); pinchStart = 0; touchGestureMoved = false; }; cv.onpointerleave = () => { tip.hidden = true; over = 0; hot = null; };
  cv.home = reset; cv.ondblclick = () => { if (id !== 'galaxy' || performance.now() - picked > 700) reset(); };
  cv.addEventListener('wheel', (e) => { if (!e.ctrlKey && !e.metaKey) return; e.preventDefault(); zt = clamp(zt * (1 + e.deltaY * 0.001), 0.45, 1.6); v.dirty = true; }, { passive: false });
  cv.onkeydown = (e) => { const d = { ArrowLeft: [0.15, 0], ArrowRight: [-0.15, 0], ArrowUp: [0, 0.1], ArrowDown: [0, -0.1] }[e.key]; if (e.key === 'Escape') reset(); if (d) { e.preventDefault(); theta += d[0]; p += d[1]; v.dirty = true; } };
  cv.after(Object.assign(document.createElement('p'), { className: 'hint', textContent: id === 'galaxy' ? 'Drag or pinch to explore. Tap a focused star again to zoom out. Use Zoom out or Escape to reset.' : 'Drag to spin. Click an object to focus it. Hold Ctrl and scroll to zoom. Double-click to reset.' }));
  addEventListener('resize', () => { v.dirty = true; });
  new IntersectionObserver(([e]) => { seen = e.isIntersecting; v.dirty = true; }).observe(cv);
  v.rebuild = () => { R.toneMapping = T.NeutralToneMapping; scene.background = new T.Color(LIGHT ? 0xffffff : 0x101214); scene.environmentIntensity = LIGHT ? 0.8 : 1; aim.material.color.set(VOLT); root.traverse((o) => { if (o !== root) { o.isReflector && o.dispose(); o.geometry?.dispose(); o.material?.map?.dispose(); o.material?.dispose(); } }); root.clear(); hot = goal = null; anim = build(root, cv); floor(root, id); v.dirty = true; };
  v.tick = () => {
    const paused = !!document.body.dataset.paused;
    if (!seen || (paused && !v.dirty) || document.querySelector('#boot:not(.out)')) return;
    const w = cv.clientWidth, h = cv.clientHeight;
    if (size !== `${w}x${h}`) { size = `${w}x${h}`; R.setSize(w, h, false); cam.aspect = w / h; cam.updateProjectionMatrix(); }
    if (!paused) { t += 0.016; if (!drag) { theta += vel; vel *= 0.95; } }
    intro = paused || calm ? 1 : Math.min(1, intro + 0.012); burst *= 0.93; ray.setFromCamera(mouse, cam);
    const follow = anim && anim(t, paused || calm, { ray: ray.ray, over, burst, az: cur.az, k: cur.k, hot: hot?.userData.key }), target = follow || goal;
    if (target) target.getWorldPosition(want); else want.set(0, 0, 0);
    const ease = paused || calm ? 1 : 0.07; look.lerp(want, ease); zoom += ((follow ? 0.62 * (id === 'galaxy' ? zt : 1) : zt) - zoom) * ease;
    const far = (1 - intro) ** 3, a = theta + far * 1.4 + (paused || calm ? 0 : Math.sin(t * 0.2) * 0.1 + mouse.x * over * 0.12), d = dist * zoom * Math.max(1, 1.5 / cam.aspect) * (1 + far);
    cam.position.set(Math.sin(a) * Math.cos(p) * d, Math.sin(p) * d, Math.cos(a) * Math.cos(p) * d).add(look); cam.lookAt(look);
    const k = id === 'galaxy' ? fly(follow, calm, far, a - theta - far * 1.4) : false;
    aim.visible = !!hot && !hot.userData.noFocus; if (aim.visible) { hot.getWorldPosition(aim.position); aim.scale.setScalar(1.5 + Math.sin(t * 6) * 0.12); aim.material.rotation = t; }
    R.render(scene, cam); v.dirty = k;
  };
  views.push(v); v.rebuild();
}
const data = () => window.csData;

const bolts = (R, n, p, y) => { for (let i = 0; i < n; i++) { const q = i / n * TAU; cyl(0.05, 0.07, metal(), p, Math.cos(q) * R, y, Math.sin(q) * R); } };
const floor = (root, id) => {
  if (id === 'galaxy' || id === 'lab-scanner') return;
  const [y, R, S] = { skyline: [-3.4, 0, 11], galaxy: [-5.5, 5.8, 9], rings: [-5.9, 5.6, 9], pipeline: [-2.5, 0, 11] }[id];
  const mirror = new Reflector(new T.CircleGeometry(S, 96), { textureWidth: 1024, textureHeight: 1024, multisample: 4 }); mirror.rotation.x = -FLAT; mirror.position.y = y; root.add(mirror);
  const c = document.createElement('canvas'); c.width = c.height = 512; const g = c.getContext('2d'), f = g.createRadialGradient(256, 256, 0, 256, 256, 256), rgb = LIGHT ? '255,255,255' : '16,18,20';
  [[0, 0.68], [0.65, 0.9], [1, 1]].forEach(([s, a]) => f.addColorStop(s, `rgba(${rgb},${a})`)); g.fillStyle = f; g.fillRect(0, 0, 512, 512);
  mesh(new T.CircleGeometry(S * 1.01, 96), new T.MeshBasicMaterial({ map: Object.assign(new T.CanvasTexture(c), { colorSpace: T.SRGBColorSpace }), transparent: true, depthWrite: false, toneMapped: false }), root, 0, y + 0.01).rotation.x = -FLAT;
  if (R) { [R, R + 0.5].forEach((r) => hoop(r, 0.015, metal(), root, y + 0.05)); ticks(R + 0.25, 120, root, y + 0.05); }
};
/* Activity: floating stacks of plates inside glass columns */
view('skyline', 22, 0.24, (root, cv) => {
  if (!data()) return;
  const days = data().trend.slice(-7), peak = Math.max(10, ...days.map((d) => num(d.count))), towers = [];
  if (!cv.note) { cv.note = Object.assign(document.createElement('p'), { className: 'owner-help' }); cv.after(cv.note); }
  cv.note.textContent = `Each full plate step is about ${Math.max(1, Math.round(peak / 22))} candidates. The blue line is the average of the published days shown.`;
  days.forEach((d, i) => {
    const v = num(d.count), g = new T.Group(); g.position.x = (i - (days.length - 1) / 2) * 2.2; root.add(g);
    cyl(0.96, 0.3, metal(), g, 0, -3.2, 0, 6); hoop(0.98, 0.035, lit(v === peak ? VOLT : CYAN), g, -3.03); ticks(1.08, 40, g, -3.05);
    const m = v === peak ? lit(VOLT) : std(PLATE), plates = [];
    for (let j = 0; j < Math.round(v / peak * 22); j++) plates.push(cyl(0.72, 0.19, m, g, 0, -2.85 + j * 0.26, 0, 6));
    const shell = mesh(new T.CylinderGeometry(0.82, 0.82, 6, 6, 1, true), glass(), g, 0, -0.05);
    shell.userData.tip = `${String(d.day).slice(0, 10)}: ${say(v)} candidates`;
    hoop(0.82, 0.03, metal(), g, 2.95); [0, 1, 2, 3, 4, 5].forEach((j) => cyl(0.03, 6, metal(), g, Math.sin(j * TAU / 6) * 0.83, -0.05, Math.cos(j * TAU / 6) * 0.83)); [-1, 1].forEach((y) => hoop(0.85, 0.012, metal(), g, y)); bolts(0.82, 8, g, -3.02);
    const value = text(say(v), 54); value.position.y = 3.6; g.add(value);
    const day = text(String(d.day).slice(5, 10), 40, DIM); day.position.set(0, -3.05, 1.5); g.add(day);
    towers.push([g, plates]);
  });
  const w = days.length * 2.2;
  [-0.75, 0.75].forEach((z) => box(w, 0.08, 0.08, metal(), root, 0, -3.2, z));
  const pub = days.map((d) => num(d.count)).filter(Boolean);
  if (pub.length) box(w, 0.035, 0.035, lit(CYAN), root, 0, -2.9 + pub.reduce((a, b) => a + b) / pub.length / peak * 5.6, -1);
  let k = 0;
  return (t, paused) => {
    k = paused ? 9 : k + 0.016;
    towers.forEach(([g, plates], i) => { g.position.y = paused ? 0 : Math.sin(t * 0.9 + i * 0.7) * 0.07; plates.forEach((m, j) => { const e = Math.max(0, Math.min(1, (k - i * 0.1 - j * 0.035) * 2.5)); m.visible = e > 0; m.position.y = -2.85 + j * 0.26 + (1 - e) ** 3 * 2.5; m.rotation.y = (1 - e) * 2; }); });
  };
});

/* Explorer: stars orbiting a black hole */
const CATS = ['Discovery', 'Detection', 'Local review', 'Storage and limits', 'Disclosure', 'Owner portal', 'Operations'];
const LINKS = ['how', 'lab', 'how', 'faq', 'respond', 'owner-portal', 'api'];
const FEATS = `Commit search~The primary way CodeSentry discovers potential exposures.~Keywords|A configurable set of credential-related phrases is matched against public commit messages.~Time range|The one-shot local default is 9 hours; the hosted Actions workflow uses a 4-hour window.~Pages|Default is pages 1 to 10 at 100 results, at most 1,000 results per query.
Recent repositories~A separate discovery mode that does not replace commit search.~Script|scripts/scan_recent.py runs this mode.~Purpose|It looks at recently active repositories instead of commit messages.~Primary route|Commit-message search remains the main public discovery path.
Rate control~Keeps requests inside GitHub's limits.~Shared pool|Workers share a pool and a rate controller.~Token rotation|Requests can move between your own accounts. It does not bypass GitHub limits.~Throttling|Rate-limit and coverage fields are recorded with each scan.
Patch inspection~Matching commits are opened and their patches analyzed locally.~Fetch|Commit details are fetched for eligible matches.~Local analysis|Returned patch content is examined on the scanner itself.~Gaps|Unavailable commit details can leave parts unchecked.
Patterns and signals~Patterns and context produce candidates, not verdicts.~Provider shapes|Known formats help find likely credential values.~Generic signals|Assignments and surrounding context catch less specific secrets.~Next gate|Every candidate continues to precision filtering and local review.
Precision filter~Common non-secrets are removed before disclosure review.~Source references|Environment lookups and URLs are not credentials by themselves.~Public identifiers|AWS access-key IDs and Firebase web config keys are filtered in their identified contexts.~Empty values|Blank or unassigned values cannot become notices.
Review outcomes~Versioned rules assign PASS, FAIL, UNSURE, or ERROR.~PASS|Credential-like evidence. It does not prove the value works.~FAIL|A recognized placeholder, mask, dummy, or repeated pattern.~UNSURE / ERROR|Ambiguous evidence or a review failure. Neither is an automatic-send approval.
Offline rules~Local rules run without external model or provider requests.~Rule version|Decisions carry a rules version and reason code.~Stale review|A prior PASS does not count after the active rules version changes.~Cautious|Length or randomness alone never earns a PASS.
Synthetic corpus~A repeatable offline test of the filters.~500 rows|250 placeholder cases and 250 credential-shaped cases.~Safe|Every value is synthetic and nonfunctional.~Follow-up|A complete evaluation harness is still to be built.
Scan records~The configured store persists scan state and findings.~Local|SQLite is the default for local development.~Hosted|The current Actions scan and Vercel dashboard share Neon PostgreSQL.~Hybrid option|A persistent worker can batch SQLite results to Neon; its disk must be durable.
Raw values~Secrets are never written to the database.~Transient|Values exist only in scanner memory during review.~Fingerprint|An optional keyed fingerprint can identify a value without storing it.~Logs|Raw values stay out of ordinary logs, exports and notices.
Coverage limits~A finished scan is not complete coverage.~Ceiling|A scan stops after 7,200 seconds by default.~PARTIAL|Used when tasks were deferred, pages incomplete or time ran out.~Clean result|No findings does not prove there is no exposure.
Contacts~Where a disclosure notice can be sent.~Preferred|Contacts in SECURITY.md or security.txt.~Fallback|The owner's public profile email.~Never|Commit-author emails or addresses from unrelated repositories.
Disclosure gate~A detector match alone cannot authorize an automatic notice.~Current PASS|The active review version must mark the candidate PASS.~Policy checks|Provenance, published contact, repository policy, deduplication, and cooldown must pass.~Current workflow|Email and automatic delivery are enabled; all gates still apply.~Human approval|Deployments can require a person with CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED=true.
Delivery~Eligible notices are submitted over SMTP.~No raw value|Notice content and ordinary delivery logs omit credential material.~SUBMITTED|The server accepted the message. Inbox delivery is not proven.~Audit|Delivery states are recorded for follow-up and deduplication.
Ownership proof~Owners only see their own repositories.~Sign-in|GitHub sign-in identifies the owner.~Claim|Only public personal repositories whose owner name matches yours.~Not supported|Organization-owned repositories.
Provider check~An optional, per-finding test by the owner.~Two consents|Confirm authority, then consent to the provider request.~Read-only|The value is re-fetched, verified and sent to a fixed endpoint, never saved.~Providers|13 of 21 listed providers have approved checks today.
Activity and email~A safe record of what happened.~Timeline|Sign-ins, authorizations, checks, consent changes and email requests.~Excluded|No credential material, IP addresses or browser strings.~Result email|Optional, to your verified address, without the credential.
Python worker~Run one scan with python main.py scan.~Hosted path|GitHub Actions runs the configured bounded scan and post-scan stages.~Workers|16 concurrent tasks by default; account count is separate.~Exit code 3|A persisted scan finished but a later stage failed.
Scheduling~The hosted workflow can continue after each cycle.~Cadence|Waits 30 minutes after scan and post-scan work finish, then queues the next run.~Lock|A workflow concurrency group prevents overlapping scan chains.~Local loop|python main.py schedule is also available for a persistent local or worker process.
Deployment~The dashboard and long scanner run in separate services.~Vercel|Serves the FastAPI public dashboard and owner portal using Neon for shared scan data.~GitHub Actions|Runs the long scan and writes directly to Neon in the current workflow.~Operations|Platform secrets stay outside the repository; monitor both services and rerun smoke checks after configuration changes.`.split('\n').map((l) => l.split('~'));
const MORE = `I~Every public exposure review starts here.~Search indexing and page limits leave commits unseen.
I~A second way in that does not replace commit search.~The README gives little detail on this mode's bounds.
I~Keeps a scan within GitHub's rules.~More tokens do not guarantee throughput; search and secondary limits still apply.
I~The evidence is in the patch, not the message.~Only returned patch content of eligible commits is examined.
I~Covers known formats and unfamiliar secrets.~Heuristics miss some secrets and flag some harmless text.
I~Less noise for reviewers and owners.~A real value resembling a sample could be dropped.
I~Separates likely candidates from noise and doubt.~Credential-shaped is not active. The scanner never tests discovered credentials.
I~Traceable decisions with no value sent to a model.~Fixed rules cannot judge every context.
H~A repeatable baseline for the filters.~The full evaluation harness is not built.
I~Runs can be audited and reported later.~A local file: protect it and its exports.
I~Storing secrets would create a second leak.~Values still exist in memory during review.
I~Shows what a scan may not have seen.~Zero findings does not prove a repository is clean.
I~A notice should reach someone responsible.~Some owners publish no usable contact.
I~A pattern match alone does not authorize a notice.~Automatic sends require a current PASS plus provenance, contact, deduplication, and policy checks.
I~Owners need to hear about a possible exposure.~SMTP acceptance does not prove inbox delivery.
I~Findings open only for the repository's owner.~The portal supports public personal repositories; organization repositories are not supported.
I~An authorized owner can check one finding.~Requires identity, credential-authority, and provider-request confirmation; a result may be inconclusive.
I~Owners can review account activity and request safe result emails.~Audit entries omit credential material.
I~One command runs a scan; a local scheduler can repeat it.~SQLite is the local default; the hosted Actions job writes to Neon.
I~The hosted workflow can chain scans after completion.~A persisted run ID is required; the next run waits 30 minutes and concurrency prevents overlap.
I~The dashboard/API and scan worker are deployed separately.~Vercel serves the public and owner dashboards; GitHub Actions scans and writes to Neon. Keep platform secrets private and monitor each service.`.split('\n').map((l) => l.split('~'));
`0.1~Search scope|The one-shot local default lookback is 9 hours; the hosted Actions workflow uses 4 hours. Both default to pages 1 to 10, 100 results each: at most 1,000 requested per query. Requested results are not inspected commits.
0.2~Discovery process|A matching message makes a commit a candidate. Eligible commits move on to patch inspection.
1.0~Discovery method|scripts/scan_recent.py discovers through recently active repositories.
1.1~Purpose|It starts from repository activity, where commit search starts from message text.
1.2~Relationship|A separate mode. Commit-message search remains the primary public route.
2.2~Throttling|Rate limits are monitored and request budgets applied. Rate-limit and coverage fields are recorded per scan.
3.2~Coverage gaps|Unavailable details or incomplete pages leave commits uninspected. Later configured pages are still not to be skipped.
4.2~Evidence and scoring|Format matches and surrounding context become scored evidence that identifies candidates (app/detection).
7.0~No external requests|Deterministic review runs locally, with no model or provider requests.
7.1~Reason codes|Templates, masks, repeats, sequences, dummy words and token-edge dummy text get explicit codes.
7.2~Rule versions|Each outcome is stored with its rules version, so it can be traced and reproduced.
8.0~Dataset|scripts/generate_synthetic_eval.py produces 500 labeled cases.
8.1~Composition|250 placeholder and 250 credential-shaped format fixtures. None are usable.
8.2~Limitations|Synthetic examples are not a complete benchmark. The evaluation harness is a follow-up.
10.2~Data exclusions|Raw values are kept out of the database, ordinary logs, exports and notices.
12.1~Fallback|The owner's public profile email can supplement security files, or stand in when they list none.
13.1~Configuration|The hosted workflow enables email and auto-send. Each notice still needs current local PASS, provenance, an approved contact, and policy checks. Human approval can be required by configuration.
14.0~SMTP submission|Approved notices go to an SMTP server. SUBMITTED means it accepted the message.
16.1~Read-only verification|The backend re-fetches the exact public commit, matches coordinates and verifies the HMAC, then calls a fixed read-only endpoint. The value is never returned or saved.
16.2~Supported providers|13 of 21 listed: Anthropic, Cloudflare, DeepSeek, Google, GitHub, Groq, Hugging Face, Mistral, OpenAI, OpenRouter, Replicate, Stripe, Together AI.
18.2~Post-scan workflow|Disclosure needs both email switches; the operator report needs its own. Exit code 3: a later stage failed, scan data is saved.
19.0~Local loop|python main.py schedule runs a scan and enabled post-scan work, waits 30 minutes, then starts another local cycle.
19.1~Hosted chain|Start the workflow with continue_scanning enabled. After scan and post-scan work finish, it waits 30 minutes and queues the next run when a persisted run ID exists.
20.2~Deployment shape|Vercel hosts the public and owner dashboards; GitHub Actions runs scans against Neon. Keep platform secrets and operational checks current.`.split('\n').forEach((l) => { const [k, v] = l.split('~'), [i, j] = k.split('.'); FEATS[i][2 + +j] = v; });
const SEQ = [[18,0],[0,3],[3,4],[4,5],[5,6],[6,9],[12,13],[13,14],[15,16]];
const ALT = [[1,0],[2,0],[2,3],[7,6],[8,5],[8,7],[10,9],[11,9],[6,13],[14,15],[15,17],[16,17],[19,18],[20,18]];
const REL = [...SEQ, ...ALT];
const STATUS = { I: 'Implemented', P: 'Prototype', H: 'Partially implemented', N: 'Planned' };
const CAPS = { 8: [['Corpus generator', 'I'], ['Evaluation harness', 'N']], 19: [['Windows Task Scheduler', 'I'], ['Completion-driven loop', 'I'], ['GitHub Actions scan chain', 'I']], 20: [['FastAPI public dashboard', 'I'], ['GitHub owner portal', 'I'], ['Vercel deployment', 'I']] };
const TONES = ['#c9e86a', '#79cfe0', '#9fe0bd', '#b8aceb', '#eab676', '#e893ab', '#e4e8e2'];
let shape = 0, cat = 0, chosen = 0, part = 0, turn = false, near = false;
chips('galaxy', ['Spiral galaxy', 'Globe', 'Double helix', 'Knot'], (i) => { shape = i; });
chips('galaxy', ['All', ...CATS], (i) => { cat = i; near = false; $('galaxy')?.home?.(); if (i) { show((i - 1) * 3); turn = true; } });
const panel = Object.assign(document.createElement('aside'), { id: 'explorer' }), wrap = Object.assign(document.createElement('div'), { className: 'explore' });
$('galaxy').before(wrap); const stage = Object.assign(document.createElement('div'), { className: 'stage' }), out = Object.assign(document.createElement('button'), { type: 'button', className: 'zoomout', hidden: true, innerHTML: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M8 11h6M21 21l-4.5-4.5"/></svg>Zoom out' });
wrap.append(stage, panel); stage.append($('galaxy'), out); out.onclick = () => { overview(); $('galaxy').focus({ preventScroll: true }); };
const press = () => [...wrap.previousElementSibling.children].forEach((b, j) => b.setAttribute('aria-pressed', j === cat));
const dirty = () => views.forEach((v) => { v.dirty = true; });
let picked = 0;
const overview = () => { near = turn = false; cat = 0; show(-1); $('galaxy')?.home?.(); dirty(); };
function show(i, s = 0) {
  const keep = panel.contains(document.activeElement) && document.activeElement.dataset.k;
  const refocus = () => { if (keep) (panel.querySelector(`[data-k="${keep}"]`) || panel.querySelector('button'))?.focus({ preventScroll: true }); };
  chosen = i; part = s; panel.scrollTop = 0;
  if (i < 0) { press(); panel.innerHTML = `<h3>Galaxy overview</h3><p>21 parts of CodeSentry in seven areas. Choose a star in the scene or a name here.</p>${CATS.map((name, k) => `<div class="area" style="--c:${TONES[k]}"><h4><i></i>${name}</h4><div class="flow">${[0, 1, 2].map((j) => `<button type="button" data-i="${k * 3 + j}" data-k="a${k * 3 + j}">${FEATS[k * 3 + j][0]}</button>`).join('')}</div></div>`).join('')}`; refocus(); return; }
  const f = FEATS[i], n = FEATS.length, c = Math.floor(i / 3), [st, why, lim] = MORE[i], [head, body] = f[2 + s].split('|');
  if (cat && cat !== c + 1) cat = c + 1; press();
  const go = (j, label, k) => `<button type="button" data-i="${j}" data-k="${k}">${label}</button>`;
  const flow = (label, list) => list.length ? `<div class="flow"><span>${label}</span>${list.map((j) => go(j, FEATS[j][0], `r${j}`)).join('')}</div>` : '';
  panel.style.setProperty('--c', TONES[c]);
  panel.innerHTML = `<p class="tag"><i></i>${CATS[c]}<span class="st">${STATUS[st]}</span><span>${i + 1} of ${n}</span></p><h3>${f[0]}</h3><p>${f[1]}</p>${(CAPS[i] || []).map(([a, b]) => `<p class="cap">${a}<span class="st">${STATUS[b]}</span></p>`).join('')}<div class="subs" role="group" aria-label="Sections, matching satellites 1 to 3">${[0, 1, 2].map((j) => `<button type="button" data-s="${j}" data-k="s${j}" aria-pressed="${j === s}"><b>${j + 1}</b> ${f[2 + j].split('|')[0]}</button>`).join('')}</div><div class="body" aria-live="polite"><h4>${head}</h4><p>${body}</p></div><dl><dt>Why it matters</dt><dd>${why}</dd><dt>Limitations</dt><dd>${lim}</dd></dl>${flow('Before', SEQ.filter((e) => e[1] === i).map((e) => e[0]))}${flow('After', SEQ.filter((e) => e[0] === i).map((e) => e[1]))}${flow('Related', ALT.filter((e) => e.includes(i)).map((e) => e[0] === i ? e[1] : e[0]))}<div class="row">${go((i + n - 1) % n, 'Previous', 'p')}${go((i + 1) % n, 'Next', 'n')}<button type="button" data-o="1" data-k="o">Overview</button><a href="#${LINKS[c]}">Open section</a></div><div class="all">${FEATS.map((x, j) => `<button type="button" data-i="${j}" data-k="a${j}" aria-pressed="${j === i}" style="--c:${TONES[Math.floor(j / 3)]}"><i></i>${x[0]}</button>`).join('')}</div>`;
  refocus();
}
show(-1);
panel.onclick = (e) => { const b = e.target.closest('button'); if (!b) return; if (b.dataset.o) overview(); else if (b.dataset.s) show(chosen, +b.dataset.s); else { show(+b.dataset.i); turn = near = true; } dirty(); };
const NOISE = `float H(vec3 p){ p = fract(p*.3183099+.1); p *= 17.; return fract(p.x*p.y*p.z*(p.x+p.y+p.z)); }
float N(vec3 p){ vec3 i=floor(p), f=fract(p); f=f*f*(3.-2.*f); return mix(mix(mix(H(i),H(i+vec3(1,0,0)),f.x),mix(H(i+vec3(0,1,0)),H(i+vec3(1,1,0)),f.x),f.y),mix(mix(H(i+vec3(0,0,1)),H(i+vec3(1,0,1)),f.x),mix(H(i+vec3(0,1,1)),H(i+1.),f.x),f.y),f.z); }
`;
const HOLE = NOISE + `uniform float t; varying vec3 w;
vec3 tilt(vec3 a){ return vec3(a.x, .974*a.y - .228*a.z, .228*a.y + .974*a.z); }
float streak(float an, float d){ vec2 q = vec2(cos(an), sin(an)); d += (N(vec3(q*2.2, d*1.6)) - .5)*.3; return N(vec3(q*1.4, d*3.5))*.47 + N(vec3(q*3.5, d*8.))*.33 + N(vec3(q*9., d*13.))*.15 + N(vec3(q*24., d*13.))*.05; }
vec4 march(vec3 o, vec3 v){
  float B = dot(o, v), D = B*B - dot(o, o) + 81.; if (D < 0.) return vec4(0.);
  vec3 p = o + v*max(-B - sqrt(D), 0.), c = vec3(0.), L = cross(p, v); float a = 0., h2 = dot(L, L); bool gone = false; float glow = 0.;
  for (int i = 0; i < 210; i++) {
    float r = length(p);
    if (r < 1.) { gone = true; break; }
    if (r > 9.05 && dot(p, v) > 0.) break;
    float dt = clamp(r*.055, .03, .6);
    glow += exp(-abs(p.y)*5. - abs(length(p.xz) - 3.4)*.9)*dt;
    v -= 1.5*h2*p/pow(r, 5.)*dt;
    vec3 q = p + v*dt;
    for (int k = -2; k <= 2; k++) {
      float y = float(k)*.065;
      if ((p.y - y)*(q.y - y) >= 0.) continue;
      vec3 x = mix(p, q, (p.y - y)/(p.y - q.y)); float d = length(x.xz);
      if (d < 2.4 || d > 8.8) continue;
      float an = atan(x.z, x.x), om = 3.2/pow(d, 1.5), f = fract(t/14.), g = fract(t/14. + .5);
      float s = mix(streak(an + om*f*14., d), streak(an + om*g*14. + 2.1, d + 3.7), abs(2.*f - 1.));
      s = smoothstep(.22, .8, s);
      float heat = pow(2.6/d, .85);
      vec3 col = mix(mix(vec3(.2,.008,.002), vec3(.9,.11,.008), smoothstep(.32,.68,heat)), vec3(1.,.54,.24), smoothstep(.72,1.05,heat));
      float beta = sqrt(.5/(d - 1.)), dop = sqrt(1. - beta*beta)/(1. - beta*dot(normalize(vec3(x.z, 0., -x.x)), -normalize(v)));
      float gas = smoothstep(2.4, 2.9, d)*(1. - smoothstep(5.2, 8.8, d))*(1. - .55*(1. - smoothstep(0., .3, abs(d - 4.4))));
      float al = clamp(gas*(.1 + 1.25*s*s), 0., 1.)*(k == 0 ? .8 : abs(k) == 1 ? .34 : .14);
      c += (1. - a)*al*col*(.12 + 2.3*s*s)*pow(dop, 3.2)*sqrt(1. - 1./d)*(.5 + 1.6*heat*heat); a += (1. - a)*al;
    }
    p = q;
  }
  float b = sqrt(h2), e = (b - 2.66)*15.;
  if (!gone) {
    vec3 sd = normalize(v)*70.; float star = step(.982, H(floor(sd)))*(1. - smoothstep(0., .4, length(fract(sd) - .5)))*exp(-max(b - 2.6, 0.)*.35);
    c += (1. - a)*star*vec3(.55,.65,.9); a += (1. - a)*star;
  }
  float ring = exp(-e*e)*.16; c += (1. - a)*ring*vec3(1.,.55,.22);
  c += (1. - a)*glow*vec3(1.,.4,.1)*.03;
  c = pow(1. - exp(-c*1.15), vec3(.4545));
  return vec4(c, gone ? 1. : clamp(max(a + ring, max(c.r, c.b)), 0., 1.));
}
void main(){
  vec3 o = tilt(cameraPosition / .5), v = tilt(normalize(w - cameraPosition)), dx = dFdx(v), dy = dFdy(v);
  vec4 s = vec4(0.);
  if (abs(length(cross(o, v)) - 2.7) > .45) s = march(o, v);
  else {
    for (int i = 0; i < 4; i++) {
      vec2 j = i == 0 ? vec2(-.125, -.375) : i == 1 ? vec2(.375, -.125) : i == 2 ? vec2(.125, .375) : vec2(-.375, .125);
      vec4 x = march(o, normalize(v + dx*j.x + dy*j.y)); s += vec4(x.rgb*x.a, x.a)*.25;
    }
    s.rgb /= max(s.a, .0001);
  }
  if (s.a <= 0.) discard;
  s.rgb += (H(vec3(gl_FragCoord.xy, 1.)) - .5)/255.;
  gl_FragColor = s;
}
`;
const STARV = 'varying vec3 p, n, e; void main(){ p = normalize(position); n = normalize(normalMatrix*normal); vec4 m = modelViewMatrix*vec4(position,1.); e = -m.xyz; gl_Position = projectionMatrix*m; }';
const STARF = NOISE + `uniform vec3 k; uniform float t, o, s; varying vec3 p, n, e;
void main(){
  vec3 q = p + s + vec3(0., t*.025, 0.);
  float warp = N(q*2.5), g = N(q*9. + warp*3.)*.55 + N(q*21.)*.3 + N(q*45.)*.15;
  float spot = smoothstep(.6, .82, N(q*3.2 + 9.)), mu = max(dot(normalize(n), normalize(e)), 0.);
  vec3 c = k*(.2 + 2.6*g*g*g + .2*warp)*(.04 + .96*pow(mu, 1.3));
  c = mix(c, c*.35, spot) + vec3(1.,.95,.88)*(pow(g, 4.)*mu*.8 + pow(mu, 4.)*.16) + k*pow(1. - mu, 4.)*.4;
  gl_FragColor = vec4(c, o);
  #include <colorspace_fragment>
}
`;
view('galaxy', 20, 0.36, (root) => {
  root.parent.background = null;
  const tones = TONES, total = FEATS.length, glint = LIGHT ? 0x8fa8ff : 0xd4ff00;
  const at = (s, i, n, ph = 0) => { const u = (i + 0.5) / n, R = 5.2 + 2.8 * u, arm = (i % 3) * TAU / 3 + R * 1.15 + ph, y = 1 - 2 * u, r = Math.sqrt(1 - y * y), a = i * 2.39996, q = u * TAU, h = u * 11 + (i % 2) * Math.PI, k = 5.6 + Math.cos(3 * q) * 1.1;
    return [[R * Math.cos(arm), Math.sin(i * 1.7) * 0.3, R * Math.sin(arm)], [r * Math.cos(a) * 5.4, y * 5.4, r * Math.sin(a) * 5.4], [Math.cos(h) * 5.3, (u - 0.5) * 10, Math.sin(h) * 5.3], [k * Math.cos(2 * q), Math.sin(3 * q) * 2.2, k * Math.sin(2 * q)]][s]; };
  const time = { value: 0 }, hole = mesh(new T.SphereGeometry(4.5, 64, 48), new T.ShaderMaterial({ uniforms: { t: time }, transparent: true, premultipliedAlpha: true, depthWrite: false, fragmentShader: HOLE, side: T.BackSide, vertexShader: 'varying vec3 w; void main(){ w = (modelMatrix*vec4(position,1.)).xyz; gl_Position = projectionMatrix*viewMatrix*vec4(w,1.); }' }), root);
  hole.renderOrder = 1;
  const points = (data, color, size, opacity, parent) => { const o = new T.Points(new T.BufferGeometry().setAttribute('position', new T.BufferAttribute(data, 3)), new T.PointsMaterial({ map: dot, color, size, depthWrite: false, transparent: true, opacity })); o.frustumCulled = false; parent.add(o); return o; };
  let rs = 1981; const rnd = () => (rs = rs * 16807 % 2147483647) / 2147483647;
  const dc = document.createElement('canvas'); dc.width = dc.height = 64; const dx = dc.getContext('2d'), dg = dx.createRadialGradient(32, 32, 0, 32, 32, 32);
  [[0, 1], [0.3, 0.8], [1, 0]].forEach(([x, o]) => dg.addColorStop(x, `rgba(255,255,255,${o})`)); dx.fillStyle = dg; dx.fillRect(0, 0, 64, 64); const dot = new T.CanvasTexture(dc);
  const sky = (n, band) => { const a = new Float32Array(n * 3); for (let i = 0; i < n; i++) { const q = rnd() * TAU, y = band ? (rnd() + rnd() + rnd() - 1.5) * 0.14 : rnd() * 2 - 1, r = Math.sqrt(1 - y * y), d = 34 + rnd() * 40; a.set([Math.cos(q) * r * d, (y + (band ? Math.cos(q) * 0.35 : 0)) * d, Math.sin(q) * r * d], i * 3); } return a; };
  [[1300, '#aebbd6', 0.17, 0.55], [240, '#fff1dc', 0.36, 0.75], [40, '#dbe7ff', 0.7, 0.9], [2600, '#8f93b8', 0.15, 0.3, true]].forEach(([n, c, z, o, band]) => points(sky(n, band), c, z, o, root));
  const fc = document.createElement('canvas'); fc.width = fc.height = 128; const fx = fc.getContext('2d'), fall = fx.createRadialGradient(64, 64, 0, 64, 64, 64);
  [[0, 0.5], [0.35, 0.12], [1, 0]].forEach(([x, o]) => fall.addColorStop(x, `rgba(255,255,255,${o})`)); fx.fillStyle = fall; fx.fillRect(0, 0, 128, 128); const glow = new T.CanvasTexture(fc);
  const g = new T.Group(), hidden = new T.MeshBasicMaterial({ visible: false }); root.add(g);
  const nodes = FEATS.map(([title], i) => {
    const c = Math.floor(i / 3), n = new T.Group(), m = new T.ShaderMaterial({ uniforms: { k: { value: new T.Color(tones[c]) }, t: time, o: { value: 1 }, s: { value: i * 7.31 } }, vertexShader: STARV, fragmentShader: STARF, transparent: true }), aura = new T.Sprite(new T.SpriteMaterial({ map: glow, color: tones[c], transparent: true, depthWrite: false, blending: T.AdditiveBlending })); n.userData.ownerPortal = c === 5; n.add(aura); g.add(n); n.position.set(...at(shape, i, total));
    mesh(new T.SphereGeometry(0.23, 48, 48), m, n); const halo = mesh(new T.TorusGeometry(0.36, 0.008, 8, 80), new T.MeshBasicMaterial({ color: tones[c] }), n);
    mesh(new T.SphereGeometry(0.5), hidden, n).userData = { tip: title, key: i, noFocus: true };
    const label = text(title, 40, '#f4f6fa'); label.scale.set(3.4, 0.85, 1); label.position.y = 0.66; label.renderOrder = 2; n.add(label);
    const [x, y, z] = at(0, i, total), R = Math.hypot(x, z), path = new T.LineLoop(new T.BufferGeometry().setFromPoints([...Array(160)].map((_, j) => V(Math.cos(j / 160 * TAU) * R, y, Math.sin(j / 160 * TAU) * R))), line(tones[c], 0.13)); g.add(path);
    return { n, m, aura, halo, label, path, c, ph: 0, speed: 0.0011 };
  });
  const N = 3200, seed = [...Array(N * 3)].map(() => (rnd() - 0.5) * 0.5), goals = [0, 1, 2, 3].map((s) => Float32Array.from(seed, (j, k) => at(s, Math.floor(k / 3), N)[k % 3] + j));
  const cloud = points(goals[shape].slice(), glint, 0.042, 0.55, g), dust = cloud.geometry;
  const links = new T.LineSegments(new T.BufferGeometry().setAttribute('position', new T.Float32BufferAttribute(REL.length * 6, 3)), line(0xffffff, 0.38)); links.frustumCulled = false; g.add(links);
  const orbit = new T.Group(); g.add(orbit); const ring = mesh(new T.TorusGeometry(1, 0.008, 8, 96), metal(), orbit);
  orbit.scale.setScalar(1.35); let named = -1;
  const satMetal = std(0x9ba9b8, { metalness: 0.82, roughness: 0.24 }), satPanel = std(0x31506d, { metalness: 0.72, roughness: 0.3 }), satBright = std(0xd7e0e8, { metalness: 0.9, roughness: 0.18 });
  const satCores = [new T.SphereGeometry(0.1, 20, 16), new T.IcosahedronGeometry(0.105, 0), new T.OctahedronGeometry(0.11), new T.DodecahedronGeometry(0.1, 0), new RoundedBoxGeometry(0.17, 0.13, 0.12, 2, 0.025), new T.CylinderGeometry(0.075, 0.09, 0.16, 12)];
  const satGeo = { panel: new T.BoxGeometry(0.22, 0.08, 0.014), smallPanel: new T.BoxGeometry(0.13, 0.055, 0.012), beam: new T.BoxGeometry(0.25, 0.014, 0.014), mast: new T.CylinderGeometry(0.008, 0.012, 0.2, 8), node: new T.SphereGeometry(0.035, 12, 10), ring: new T.TorusGeometry(0.15, 0.008, 8, 40), dish: new T.TorusGeometry(0.09, 0.012, 8, 32), cone: new T.ConeGeometry(0.075, 0.17, 10), pod: new T.SphereGeometry(0.055, 12, 10) };
  const addSatPart = (geo, material, parent, x = 0, y = 0, z = 0, rx = 0, ry = 0, rz = 0) => { const o = mesh(geo, material, parent, x, y, z); o.rotation.set(rx, ry, rz); return o; };
  const dressSatellite = (feature, section, decoration, body) => {
    decoration.clear();
    const base = feature % 12, variation = feature % 5, kind = [base, (base + 1 + variation) % 12, (base + 6 + variation) % 12][section], phase = feature * 0.371 + section * 1.13;
    body.geometry = satCores[kind % satCores.length]; body.scale.setScalar(0.88 + (feature % 5) * 0.055);
    decoration.rotation.set(Math.sin(phase) * 0.24, phase, Math.cos(phase * 0.7) * 0.2);
    switch (kind) {
      case 0: addSatPart(satGeo.beam, satBright, decoration); [-1, 1].forEach((side) => { addSatPart(satGeo.panel, satPanel, decoration, side * 0.19, 0, 0); addSatPart(satGeo.mast, satBright, decoration, side * 0.11, 0, 0, 0, 0, Math.PI / 2); }); break;
      case 1: addSatPart(satGeo.ring, satBright, decoration, 0, 0, 0, 0.75, phase, 0.35); addSatPart(satGeo.dish, satPanel, decoration, 0.13, 0.1, 0, 1.1, 0.4, 0); addSatPart(satGeo.mast, satBright, decoration, -0.02, 0.16, 0); break;
      case 2: addSatPart(satGeo.mast, satBright, decoration, 0, 0.16, 0); addSatPart(satGeo.dish, satPanel, decoration, 0.08, 0.12, 0, 0.4, 0.2, 0.3); [-1, 1].forEach((side) => addSatPart(satGeo.node, satBright, decoration, side * 0.14, -0.04, 0)); break;
      case 3: addSatPart(satGeo.beam, satMetal, decoration, 0, 0, 0, 0, 0, Math.PI / 2); addSatPart(satGeo.beam, satMetal, decoration, 0, 0, 0, 0, Math.PI / 2, Math.PI / 2); [-1, 1].forEach((side) => { addSatPart(satGeo.node, satBright, decoration, side * 0.17, 0, 0); addSatPart(satGeo.node, satPanel, decoration, 0, side * 0.17, 0); }); break;
      case 4: [-1, 1].forEach((side) => { addSatPart(satGeo.pod, side < 0 ? satPanel : satBright, decoration, side * 0.16, 0.04, 0); addSatPart(satGeo.beam, satMetal, decoration, side * 0.08, 0.04, 0, 0, 0, Math.PI / 2); }); break;
      case 5: addSatPart(satGeo.ring, satBright, decoration, 0, 0, 0, 0, phase, 0.2); addSatPart(satGeo.ring, satPanel, decoration, 0, 0, 0, phase * 0.4, 0.2, Math.PI / 2); break;
      case 6: addSatPart(satGeo.cone, satBright, decoration, 0, 0.12, 0); [-1, 1].forEach((side) => addSatPart(satGeo.smallPanel, satPanel, decoration, side * 0.11, -0.04, 0, 0, 0, side * 0.42)); break;
      case 7: [-1, 1].forEach((side) => { addSatPart(satGeo.panel, satPanel, decoration, side * 0.2, 0, 0, 0, 0, side * 0.12); addSatPart(satGeo.smallPanel, satBright, decoration, 0, side * 0.18, 0, 0, 0, Math.PI / 2); }); addSatPart(satGeo.mast, satBright, decoration, 0, 0.15, 0); break;
      case 8: addSatPart(satGeo.mast, satMetal, decoration, 0, 0.13, 0); addSatPart(satGeo.dish, satBright, decoration, 0, 0.22, 0, 0, 0, 0); addSatPart(satGeo.node, satPanel, decoration, 0, -0.12, 0); break;
      case 9: [-1, 1].forEach((side) => { addSatPart(satGeo.pod, satPanel, decoration, side * 0.16, side * 0.06, 0); addSatPart(satGeo.node, satBright, decoration, side * 0.26, side * 0.08, 0.02); }); break;
      case 10: addSatPart(satGeo.panel, satPanel, decoration, 0, 0, 0.15, 0.3, phase * 0.2, 0); addSatPart(satGeo.panel, satBright, decoration, 0, 0, -0.15, -0.3, phase * 0.2, 0); addSatPart(satGeo.beam, satMetal, decoration, 0, 0, 0, Math.PI / 2, 0, 0); break;
      default: addSatPart(satGeo.ring, satBright, decoration, 0, 0, 0, phase * 0.25, 0, 0.55); addSatPart(satGeo.mast, satMetal, decoration, 0.14, 0.1, 0, 0, 0, Math.PI / 2); addSatPart(satGeo.node, satPanel, decoration, 0.23, 0.1, 0);
    }
  };
  const sats = [0, 1, 2].map((j) => { const s = new T.Group(); orbit.add(s); const decoration = new T.Group(); s.add(decoration); const skin = std(0x8f99a6, { metalness: 0.65, roughness: 0.35 }), body = mesh(satCores[0], skin, s);
    const hit = mesh(new T.SphereGeometry(0.3), hidden, s); hit.userData = { tip: '', key: `s${j}`, noFocus: true }; const tag = new T.Group(); tag.position.y = -0.27; s.add(tag); return { s, hit, body, tag, decoration }; });
  const tether = new T.LineSegments(new T.BufferGeometry().setAttribute('position', new T.Float32BufferAttribute(18, 3)), line(0xffffff, 0.22)); tether.frustumCulled = false; orbit.add(tether);
  let spin = 0; const tmp = V(0, 0, 0), wrapA = (a) => Math.atan2(Math.sin(a), Math.cos(a));
  return (t, paused, m) => {
    const still = paused || m.over || near, ease = paused ? 1 : 0.06, p = dust.attributes.position.array, to = goals[shape];
    if (!paused) time.value = t;
    for (let i = 0; i < p.length; i++) p[i] += (to[i] - p[i]) * ease; dust.attributes.position.needsUpdate = true;
    if (shape) cloud.rotation.y *= 0.92; else if (!still) cloud.rotation.y -= 0.0011;
    out.hidden = !near;
    const gap = near ? nodes[chosen].n.getWorldPosition(tmp).distanceTo(m.ray.origin) : 0;
    nodes.forEach((o, i) => { const on = i === chosen, dim = near ? !on : cat && o.c !== cat - 1; if (!still) o.ph += o.speed; o.n.position.lerp(V(...at(shape, i, total, o.ph)), ease); o.m.uniforms.o.value = dim ? 0.15 : 1; o.aura.material.opacity = dim ? 0.08 : on ? Math.min(1, 0.78 + m.burst * 0.22) : 0.6; o.aura.scale.setScalar(on ? 1.3 + m.burst * 0.24 : 0.95); o.n.scale.setScalar((on ? (near ? 1.7 : 1.4) : m.hot === i ? 1.15 : 1) * (on ? 1 + m.burst * 0.18 : 1) * (o.n.userData.ownerPortal ? 1.18 : 1)); o.n.visible = !near || on || o.n.getWorldPosition(tmp).distanceTo(m.ray.origin) > gap + 0.5; o.halo.visible = on; o.halo.rotation.y = t * 2; o.halo.scale.setScalar(1 + m.burst * 0.32); o.label.visible = near ? on : on || cat === o.c + 1; const f = on && near ? 0.42 : 1; o.label.scale.set(3.4 * f, 0.85 * f, 1); o.label.position.y = on && near ? 0.52 : 0.66; o.path.visible = !near && !shape && !!cat && !dim; });
    const lp = links.geometry.attributes.position;
    REL.forEach(([x, y], i) => { const a = nodes[x].n.position, b = x === chosen || y === chosen ? nodes[y].n.position : a; lp.setXYZ(i * 2, a.x, a.y, a.z); lp.setXYZ(i * 2 + 1, b.x, b.y, b.z); }); lp.needsUpdate = true;
    if (!still) { spin += 0.008; if (turn) { const q = nodes[chosen].n.position, d = Math.atan2(m.ray.origin.x, m.ray.origin.z) - Math.atan2(q.x, q.z) - g.rotation.y; g.rotation.y += Math.atan2(Math.sin(d), Math.cos(d)) * 0.05; } else if (shape) g.rotation.y += 0.002; }
    orbit.visible = chosen >= 0; if (chosen < 0) { sats.forEach(({ hit }) => { hit.userData.tip = ''; }); return null; }
    orbit.position.copy(nodes[chosen].n.position);
    const eccentricity = ((chosen % 6) - 2.5) * 0.028, orbitTilt = ((chosen % 7) - 3) * 0.035;
    const ownerPortalScale = nodes[chosen].n.userData.ownerPortal ? 1.2 : 1;
    orbit.scale.set(1.35 * ownerPortalScale * (1 + eccentricity), 1.35 * ownerPortalScale, 1.35 * ownerPortalScale * (1 - eccentricity));
    links.visible = !near; orbit.rotation.y = wrapA(m.az - g.rotation.y) * m.k; orbit.rotation.z = Math.sin(chosen * 1.618) * 0.12; ring.rotation.x = FLAT - 0.45 * (1 - m.k) + orbitTilt;
    if (named !== chosen) { named = chosen; sats.forEach(({ tag, body, decoration }, j) => { dressSatellite(chosen, j, decoration, body); tag.children.forEach((l) => { l.material.map.dispose(); l.material.dispose(); }); tag.clear(); const l = text(`${j + 1}  ${FEATS[chosen][2 + j].split('|')[0]}`, 34, '#f4f6fa'); l.scale.set(2, 0.5, 1); l.renderOrder = 3; l.material.depthTest = false; tag.add(l); }); }
    const tone = tones[Math.floor(chosen / 3)], tp = tether.geometry.attributes.position;
    sats.forEach(({ s, hit, body }, j) => { const a = spin * (1 + j * 0.035) + j * TAU / 3 + chosen * 0.12, on = j === part, radius = [0.72, 0.9, 1.08][j] * (0.98 + (chosen % 4) * 0.025), incline = 0.28 + ((chosen + j) % 5) * 0.045; const free = Math.atan2(Math.cos(a), Math.sin(a) * 0.9), set = [-2.094, 2.094, 0][j] + (paused ? 0 : Math.sin(t * 0.4 + chosen * 0.31) * 0.07), q = free + wrapA(set - free) * m.k; s.position.set(Math.sin(q) * radius, Math.sin(a) * incline * (1 - m.k), Math.cos(q) * radius * (1 - 0.1 * (1 - m.k))); s.scale.setScalar(on ? 1.35 * (1 + m.burst * 0.16) : 1); body.material.color.set(on ? tone : 0x9aa3ad); body.material.emissive.set(on ? tone : 0x000000); body.material.emissiveIntensity = on ? 0.7 : 0.18; body.rotation.y = spin * 2; tp.setXYZ(j * 2 + 1, s.position.x, s.position.y, s.position.z); hit.userData.tip = FEATS[chosen][2 + j].split('|')[0]; }); tp.needsUpdate = true;
    return near ? nodes[chosen].n : null;
  };
}, (k) => { if (typeof k === 'string') show(chosen, +k[1]); else if (near && k === chosen) { overview(); dirty(); return; } else { picked = performance.now(); show(k); turn = near = true; } dirty(); });
$('galaxy')?.addEventListener('dblclick', () => { if (performance.now() - picked > 700) overview(); });
$('galaxy')?.addEventListener('keydown', (e) => { if (e.key === 'Escape') overview(); });

/* Pattern lab: synthetic evidence through local-review gates */
view('lab-scanner', 15, 0.34, (root, cv) => {
  const ink = new T.MeshBasicMaterial({ color: LIGHT ? 0x101522 : 0x080b0c });
  const rim = new T.MeshBasicMaterial({ color: LIGHT ? 0x596889 : 0x374047, metalness: 0.82, roughness: 0.22 });
  const codeCanvas = document.createElement('canvas'); codeCanvas.width = 1024; codeCanvas.height = 512;
  const ctx = codeCanvas.getContext('2d'); ctx.fillStyle = '#0b1014'; ctx.fillRect(0, 0, 1024, 512);
  ctx.fillStyle = '#d4ff00'; ctx.font = '600 28px Manrope, sans-serif'; ctx.fillText('SYNTHETIC SAMPLE · MASKED', 54, 76);
  ctx.fillStyle = '#91a0ad'; ctx.font = '26px ui-monospace, Consolas, monospace';
  ['const config = {', '  token: "example••••••",', '  source: process.env.KEY', '};'].forEach((row, i) => ctx.fillText(row, 64, 158 + i * 70));
  const codeTexture = new T.CanvasTexture(codeCanvas); codeTexture.colorSpace = T.SRGBColorSpace;
  const board = new T.Group(); board.position.set(-4.25, 0.7, 0); root.add(board);
  box(3.4, 2.1, 0.16, rim, board, 0, 0, 0);
  mesh(new T.PlaneGeometry(3.22, 1.92), new T.MeshBasicMaterial({ map: codeTexture, toneMapped: false }), board, 0, 0, 0.1);
  const lens = new T.Group(); lens.position.set(-3.65, 0.58, 0.42); root.add(lens);
  const lensRing = mesh(new T.TorusGeometry(0.5, 0.035, 12, 64), lit(CYAN), lens); lensRing.rotation.y = FLAT;
  mesh(new T.CircleGeometry(0.46, 48), new T.MeshBasicMaterial({ color: 0x56d8e8, transparent: true, opacity: 0.1, side: T.DoubleSide, depthWrite: false }), lens, 0, 0, 0.01);
  const stageNames = ['PATTERN', 'CONTEXT', 'LOCAL RULES', 'OUTCOME'];
  const stageColors = [CYAN, VOLT, 0x9fe0bd, 0xb8aceb];
  const xs = [-2.35, -0.8, 0.75, 2.3];
  const pipePoints = [V(-2.55, 0, 0), V(-1.8, 0, 0), V(-0.8, 0, 0), V(0.75, 0, 0), V(2.3, 0, 0)];
  const path = new T.CatmullRomCurve3(pipePoints);
  mesh(new T.TubeGeometry(path, 120, 0.075, 12, false), new T.MeshBasicMaterial({ color: 0x26343b, transparent: true, opacity: 0.8 }), root);
  mesh(new T.TubeGeometry(path, 120, 0.018, 8, false), lit(CYAN), root);
  const gates = xs.map((x, i) => {
    const frame = new T.Group(); frame.position.set(x, 0, 0); root.add(frame);
    const arch = mesh(new T.TorusGeometry(0.38, 0.025, 8, 48), lit(stageColors[i]), frame); arch.rotation.y = FLAT;
    const core = mesh(new T.SphereGeometry(0.11, 16, 12), lit(stageColors[i]), frame);
    const label = text(stageNames[i], 30, LIGHT ? '#22283a' : '#e8eee8'); label.scale.set(2.2, 0.42, 1); label.position.y = 0.72; frame.add(label);
    return { arch, core, label };
  });
  const routes = [-1.1, 0, 1.1].map((y) => new T.CatmullRomCurve3([V(2.3, 0, 0), V(3.15, y * 0.35, 0), V(3.9, y, 0)]));
  const outcomes = [
    ['PASS', 'Credential-like, not proof it works', VOLT],
    ['FAIL', 'Recognized placeholder', 0xff6a6a],
    ['UNSURE', 'Ambiguous evidence', 0xeab676],
  ].map(([label, caption, color], i) => {
    const route = routes[i]; mesh(new T.TubeGeometry(route, 48, 0.018, 8, false), new T.MeshBasicMaterial({ color, transparent: true, opacity: 0.62 }), root);
    const terminal = new T.Group(); terminal.position.set(3.95, [-1.1, 0, 1.1][i], 0); root.add(terminal);
    const halo = mesh(new T.TorusGeometry(0.2, 0.012, 8, 48), new T.MeshBasicMaterial({ color, transparent: true, opacity: 0.7 }), terminal); halo.rotation.y = FLAT;
    mesh(new T.SphereGeometry(0.12, 20, 16), lit(color), terminal);
    const title = text(label, 35, `#${color.toString(16).padStart(6, '0')}`); title.scale.set(1.45, 0.4, 1); title.position.set(0.94, 0.15, 0); terminal.add(title);
    const detail = text(caption, 22, LIGHT ? '#394057' : '#aab5bd'); detail.scale.set(2.15, 0.34, 1); detail.position.set(1.12, -0.23, 0); terminal.add(detail);
    return { route, halo, color };
  });
  const packetGeo = new T.OctahedronGeometry(0.085), packets = [0, 1, 2].map((i) => mesh(packetGeo, lit(CYAN), root));
  const badge = text('ILLUSTRATIVE OUTCOMES · NOT A LIVE VERDICT', 27, LIGHT ? '#22283a' : '#dfe8d0'); badge.scale.set(5.6, 0.52, 1); badge.position.set(0.3, -1.82, 0); root.add(badge);
  const halfView = 15 * LAB_DEFAULT_ZOOM * Math.tan(34 * Math.PI / 360);
  let layoutScale = 0;
  const fitScene = () => {
    const aspect = Math.max(1, cv.clientWidth / Math.max(1, cv.clientHeight));
    const scale = Math.min(1, halfView * 2 * aspect * 0.9 / 12.2, halfView * 2 * 0.9 / 3.9);
    if (Math.abs(scale - layoutScale) > 0.005) { root.scale.setScalar(scale); layoutScale = scale; }
  };
  fitScene();
  return (t, paused) => {
    fitScene();
    lens.rotation.z = paused ? 0 : Math.sin(t * 0.34) * 0.06; lensRing.material.opacity = 0.75 + Math.sin(t * 1.1) * 0.15;
    gates.forEach(({ arch, core }, i) => { arch.rotation.z = paused ? 0 : t * (i % 2 ? -0.18 : 0.18); core.scale.setScalar(1 + (paused ? 0 : Math.sin(t * 1.3 + i) * 0.12)); });
    packets.forEach((packet, i) => { packet.position.copy(path.getPoint((t * 0.11 + i / packets.length) % 1)); packet.rotation.set(t * (i + 1), t * 0.8, t * 0.45); });
    outcomes.forEach(({ halo }, i) => { halo.scale.setScalar(1 + (paused ? 0 : Math.sin(t * 1.5 + i * 1.4) * 0.12)); });
    badge.material.opacity = 0.72 + (paused ? 0 : Math.sin(t * 0.55) * 0.1);
    return null;
  };
});

/* Milestones: segmented gyroscope */
const KEYS = [['total_scans', 'Scan runs'], ['total_findings', 'Candidate findings'], ['recent_scans', 'Scans, last 24h'], ['recent_findings', 'Candidates, last 24h']];
let focus = 0, level = false;
chips('rings', ['All', ...KEYS.map((k) => k[1])], (i) => { focus = i; });
chips('rings', ['Gyroscope', 'Level'], (i) => { level = !!i; });
view('rings', 19, 0.75, (root) => {
  const legend = [];
  const latest = data()?.stats?.latest_scan || null;
  const items = KEYS.map(([k, name], i) => {
    const v = data() ? num(data().stats[k]) : 0, goal = [50, 100, 500, 1000, 5000, 10000, 50000, 100000, 1e6].find((x) => x > v) || v * 2, R = 5.3 - i * 1.1;
    const pivot = new T.Group(), disc = new T.Group(); pivot.add(disc); root.add(pivot);
    const on = lit(HUES[i]), off = std(OFF), rail = metal(); [on, off, rail].forEach((m) => { m.transparent = true; });
    hoop(R - 0.27, 0.035, rail, disc); hoop(R + 0.27, 0.035, rail, disc);
    const target = Math.max(0, Math.min(1, v / goal)), fill = { value: 0, target, last: -1 }, segments = [];
    for (let j = 0; j < 72; j++) { const q = j / 72 * TAU, s = box(R * TAU / 72 * 0.68, 0.2, 0.36, off, disc, Math.cos(q) * R, 0, Math.sin(q) * R); s.rotation.y = -q - FLAT; segments.push(s); }
    [-1, 1].forEach((s) => { cyl(0.1, 0.5, rail, disc, s * (R + 0.45), 0, 0, 24).rotation.z = FLAT; });
    hoop(R, 0.28, new T.MeshBasicMaterial({ visible: false }), disc).userData = { tip: `${name}: ${say(v)} of ${goal.toLocaleString()}. Click to isolate.`, key: i + 1, noFocus: true };
    const big = text(v ? `about ${Math.round(v / goal * 100)}%` : say(v), 72, `#${HUES[i].toString(16).padStart(6, '0')}`); big.scale.set(6, 1.5, 1); big.visible = false; root.add(big);
    legend.push(`<li><i style="background:#${HUES[i].toString(16).padStart(6, '0')}"></i>${name}<b>${say(v)} / ${goal.toLocaleString()}${v ? ` (about ${Math.round(v / goal * 100)}%)` : ''}</b></li>`);
    return { pivot, disc, mats: [on, off, rail], big, fill, segments };
  });
  const coverageKinds = [['completed', 'Completed', VOLT], ['incomplete', 'Incomplete', 0xeab676], ['deferred', 'Deferred', CYAN], ['failed', 'Failed', 0xff6a6a]];
  const pageCounts = coverageKinds.map(([key, label, color]) => ({ key, label, color, value: Number(latest?.pages?.[key]) || 0 }));
  const pageTotal = pageCounts.reduce((sum, item) => sum + item.value, 0);
  const state = String(latest?.status || '').toUpperCase();
  const finishedAt = Date.parse(latest?.finished_at || '');
  const stateColor = state.includes('PARTIAL') ? 0xeab676 : /FAIL|ERROR/.test(state) ? 0xff6a6a : latest ? VOLT : DIM;
  const statusHalo = mesh(new T.TorusGeometry(1.08, 0.014, 8, 96), new T.MeshBasicMaterial({ color: stateColor, transparent: true, opacity: latest ? 0.68 : 0.12, depthWrite: false }), root); statusHalo.rotation.x = FLAT;
  const coverageBands = pageCounts.map(({ value, color }, i) => {
    const radius = 1.3 + i * 0.17, track = mesh(new T.TorusGeometry(radius, 0.006, 6, 96), new T.MeshBasicMaterial({ color, transparent: true, opacity: 0.12, depthWrite: false }), root);
    track.rotation.x = FLAT;
    const fraction = pageTotal ? value / pageTotal : 0;
    const arc = fraction ? mesh(new T.TorusGeometry(radius, 0.018, 8, 96, Math.max(0.045, fraction * TAU)), new T.MeshBasicMaterial({ color, transparent: true, opacity: 0.78, depthWrite: false }), root) : null;
    if (arc) arc.rotation.x = FLAT;
    return { track, arc };
  });
  const ageRing = mesh(new T.TorusGeometry(2.08, 0.004, 6, 120), new T.MeshBasicMaterial({ color: DIM, transparent: true, opacity: 0.24, depthWrite: false }), root); ageRing.rotation.x = FLAT; ageRing.visible = Number.isFinite(finishedAt);
  const ageMarkerMaterial = lit(VOLT), ageMarker = mesh(new T.SphereGeometry(0.075, 18, 14), ageMarkerMaterial, root); ageMarker.visible = Number.isFinite(finishedAt);
  if (ageMarker.visible) ageMarker.userData.tip = `Latest scan finished ${new Date(finishedAt).toLocaleString()}. Marker color changes with age.`;
  const ageMarkerHalo = mesh(new T.TorusGeometry(0.13, 0.006, 6, 36), new T.MeshBasicMaterial({ color: VOLT, transparent: true, opacity: 0.72, depthWrite: false }), root); ageMarkerHalo.visible = ageMarker.visible;
  const coverageNote = $('coverage-note');
  if (coverageNote) coverageNote.textContent = latest
    ? `Latest run: ${latest.status}${Number.isFinite(finishedAt) ? ` · finished ${new Date(finishedAt).toLocaleString()}` : ''}. Page rings are rounded down to tens; “<10 / none” means a group was hidden or empty. Outer marker: volt under 6 hours, cyan under 24, amber older.`
    : 'No finished scan summary is available for the coverage halo yet.';
  for (const item of pageCounts) legend.push(`<li><i style="background:#${item.color.toString(16).padStart(6, '0')}"></i>${item.label} pages<b>${item.value ? item.value.toLocaleString() : '&lt;10 / none'}</b></li>`);
  $('ring-legend').innerHTML = legend.join('');
  const gem = mesh(new T.OctahedronGeometry(0.62), lit(VOLT), root), cage = new T.LineSegments(new T.EdgesGeometry(new T.IcosahedronGeometry(1)), line(CYAN, 0.8)); root.add(cage); ticks(5.8, 120, root, 0);
  return (t, paused, m) => {
    gem.rotation.y = t; cage.rotation.set(t * 0.4, -t * 0.6, 0);
    gem.visible = cage.visible = !focus;
    items.forEach(({ pivot, disc, mats, big, fill, segments }, i) => { const hover = m.hot === i + 1; big.visible = focus === i + 1 || hover;
      fill.value = paused ? fill.target : fill.value + (fill.target - fill.value) * 0.055;
      const active = Math.round(fill.value * segments.length);
      if (active !== fill.last) { segments.forEach((segment, j) => { segment.material = j < active ? mats[0] : mats[1]; }); fill.last = active; }
      const k = level ? 0 : 0.6;
      pivot.rotation.x += (Math.sin(t * 0.45 + i) * k - pivot.rotation.x) * 0.06; pivot.rotation.z += (Math.cos(t * 0.35 + i * 2) * k - pivot.rotation.z) * 0.06;
      disc.rotation.y = t * (0.2 + i * 0.1) * (i % 2 ? -1 : 1);
      mats.forEach((material) => { material.opacity = focus ? focus === i + 1 ? 1 : 0.12 : m.hot ? hover ? 1 : 0.12 : 1; });
    });
    coverageBands.forEach(({ track, arc }, i) => { track.rotation.z = paused ? 0 : (i % 2 ? -1 : 1) * t * 0.025; if (arc) arc.rotation.z = track.rotation.z; });
    statusHalo.material.opacity = latest ? 0.52 + (paused ? 0 : Math.sin(t * 1.2) * 0.12) : 0.12;
    if (ageMarker.visible) {
      const ageHours = Math.max(0, (Date.now() - finishedAt) / 3600000), angle = -FLAT + (ageHours % 24) / 24 * TAU, markerColor = ageHours < 6 ? VOLT : ageHours < 24 ? CYAN : 0xeab676;
      ageMarker.position.set(Math.cos(angle) * 2.08, 0, Math.sin(angle) * 2.08); ageMarker.scale.setScalar(paused ? 1 : 1 + Math.sin(t * 2.2) * 0.12); ageMarkerMaterial.color.set(markerColor); ageMarkerMaterial.emissive.set(markerColor); ageMarkerHalo.position.copy(ageMarker.position); ageMarkerHalo.material.color.set(markerColor);
    }
  };
}, (k) => $('rings').parentElement.querySelectorAll('.chips button')[k].click());

/* Pipeline: one model per stage on a glass conduit */
let selected = 0, tour = 0;
chips('pipeline', ['Manual', 'Auto tour'], (i) => { clearInterval(tour); tour = i ? setInterval(() => window.csPick((selected + 1) % 6), 2600) : 0; });
const ext = (shape, d, m, p, x = 0, y = 0, z = 0) => { const geo = new T.ExtrudeGeometry(shape, { depth: d, bevelSize: 0.025, bevelThickness: 0.035, bevelSegments: 8, curveSegments: 48 }); geo.translate(0, 0, -d / 2); return mesh(geo, m, p, x, y, z); };
const slab = (w, h, d, r, m, p, x, y, z) => { const s = new T.Shape(), a = w / 2, b = h / 2; s.moveTo(r - a, -b); s.lineTo(a - r, -b); s.quadraticCurveTo(a, -b, a, r - b); s.lineTo(a, b - r); s.quadraticCurveTo(a, b, a - r, b); s.lineTo(r - a, b); s.quadraticCurveTo(-a, b, -a, b - r); s.lineTo(-a, r - b); s.quadraticCurveTo(-a, -b, r - a, -b); return ext(s, d, m, p, x, y, z); };
const shield = (k) => { const s = new T.Shape(); s.moveTo(0, 0.72 * k); s.quadraticCurveTo(0.3 * k, 0.52 * k, 0.62 * k, 0.5 * k); s.quadraticCurveTo(0.62 * k, -0.35 * k, 0, -0.72 * k); s.quadraticCurveTo(-0.62 * k, -0.35 * k, -0.62 * k, 0.5 * k); s.quadraticCurveTo(-0.3 * k, 0.52 * k, 0, 0.72 * k); return s; };
const ring = (R, t, m, p, x = 0, y = 0, z = 0) => mesh(new T.TorusGeometry(R, t, 32, 128), m, p, x, y, z);
const MODELS = [
  (g, a, b) => { ring(0.48, 0.1, b, g, -0.12, 0.14); ring(0.36, 0.025, a, g, -0.12, 0.14, 0.08); mesh(new T.CircleGeometry(0.42, 64), glass(), g, -0.12, 0.14); cyl(0.08, 0.65, b, g, 0.4, -0.38, 0).rotation.z = 0.78; cyl(0.13, 0.38, a, g, 0.52, -0.5, 0).rotation.z = 0.78; },
  (g, a, b) => [-0.38, 0, 0.38].forEach((y) => { slab(1.1, 0.27, 0.6, 0.08, b, g, 0, y); [-0.4, -0.27, -0.14].forEach((x) => mesh(new T.SphereGeometry(0.038, 16, 16), a, g, x, y, 0.35)); slab(0.42, 0.05, 0.02, 0.02, a, g, 0.24, y, 0.34); }),
  (g, a, b) => { slab(0.66, 0.66, 0.2, 0.1, b, g); slab(0.32, 0.32, 0.06, 0.06, a, g, 0, 0, 0.15); [-0.2, 0, 0.2].forEach((q) => [-1, 1].forEach((s) => { cyl(0.025, 0.2, a, g, q, s * 0.45, 0); cyl(0.025, 0.2, a, g, s * 0.45, q, 0).rotation.z = FLAT; })); ring(0.72, 0.014, a, g); g.userData.scan = box(1.1, 0.025, 0.5, a, g); },
  (g, a, b) => { slab(0.86, 1.14, 0.1, 0.1, b, g); [0.34, 0.14, -0.06].forEach((y, i) => slab(0.58 - i * 0.09, 0.065, 0.03, 0.025, a, g, -i * 0.045, y, 0.1)); ring(0.23, 0.04, a, g, 0.28, -0.36, 0.17); box(0.06, 0.15, 0.06, a, g, 0.22, -0.38, 0.17).rotation.z = 0.8; box(0.06, 0.25, 0.06, a, g, 0.32, -0.35, 0.17).rotation.z = -0.7; },
  (g, a, b) => { ext(shield(1), 0.2, b, g); ext(shield(0.72), 0.08, a, g, 0, 0, 0.14); cyl(0.11, 0.08, b, g, 0, 0.08, 0.23).rotation.x = FLAT; slab(0.09, 0.26, 0.05, 0.03, b, g, 0, -0.1, 0.23); },
  (g, a, b) => { slab(1.18, 0.8, 0.14, 0.09, b, g); [-1, 1].forEach((s) => { box(0.7, 0.045, 0.04, a, g, s * 0.27, 0.12, 0.13).rotation.z = s * 0.55; box(0.48, 0.03, 0.03, a, g, s * 0.36, -0.2, 0.13).rotation.z = -s * 0.55; }); mesh(new T.SphereGeometry(0.15, 32, 32), a, g, 0.57, 0.4, 0.1); ring(0.23, 0.015, a, g, 0.57, 0.4, 0.1); },
];
view('pipeline', 22, 0.3, (root) => {
  const names = ['Search', 'Fetch', 'Detect', 'Review', 'Protect', 'Notify'];
  const at = names.map((_, i) => V((i - 2.5) * 2.8, Math.sin(i * 1.15) * 0.6, Math.sin(i * 1.25) * 1.5)), curve = new T.CatmullRomCurve3(at);
  mesh(new T.TubeGeometry(curve, 400, 0.2, 48), glass(), root, 0, -1.3); mesh(new T.TubeGeometry(curve, 400, 0.03, 24), lit(CYAN), root, 0, -1.3);
  const stations = names.map((name, i) => {
    const g = new T.Group(), model = new T.Group(); g.position.copy(at[i]); root.add(g); g.add(model); model.position.y = 0.3;
    MODELS[i](model, lit(VOLT), metal());
    cyl(0.95, 0.22, metal(), g, 0, -1.3, 0, 6); cyl(1.14, 0.08, metal(), g, 0, -1.47, 0, 6); bolts(0.99, 12, g, -1.41); ticks(1.18, 50, g, -1.42); const collar = hoop(1.05, 0.03, lit(VOLT), g, -1.3);
    mesh(new T.SphereGeometry(1.1), new T.MeshBasicMaterial({ visible: false }), g, 0, 0.3).userData = { tip: `${name}: click for details`, key: i };
    const label = text(name, 52); label.position.y = 2; g.add(label);
    const beacon = new T.Group(), accent = lit([CYAN, VOLT, 0x9fe0bd, 0xb8aceb, 0xeab676, 0x79cfe0][i]); beacon.position.set(0, 2.62, 0); g.add(beacon);
    if (i === 0) { hoop(0.22, 0.018, accent, beacon); const sweep = box(0.35, 0.018, 0.018, accent, beacon); sweep.position.x = 0.13; }
    else if (i === 1) [-1, 0, 1].forEach((side) => { const packet = mesh(new T.OctahedronGeometry(0.075), accent, beacon, side * 0.18, Math.abs(side) * 0.08); packet.rotation.z = side * 0.3; });
    else if (i === 2) { const cage = new T.LineSegments(new T.EdgesGeometry(new T.IcosahedronGeometry(0.24, 1)), line(0x9fe0bd, 0.9)); beacon.add(cage); mesh(new T.SphereGeometry(0.065, 16, 12), accent, beacon); }
    else if (i === 3) { hoop(0.18, 0.014, accent, beacon).rotation.x = FLAT; hoop(0.27, 0.01, accent, beacon).rotation.y = FLAT; }
    else if (i === 4) { ext(shield(0.27), 0.06, accent, beacon); mesh(new T.SphereGeometry(0.055, 16, 12), accent, beacon, 0, 0.02, 0.08); }
    else [0.12, 0.22, 0.32].forEach((radius) => { const ping = hoop(radius, 0.009, accent, beacon); ping.rotation.x = FLAT; });
    return { model, collar, beacon };
  });
  const packet = new T.OctahedronGeometry(0.13), skin = lit(VOLT), packets = [...Array(10)].map(() => mesh(packet, skin, root));
  return (t, paused) => {
    const phase = paused ? 0 : t;
    packets.forEach((m, i) => { m.position.copy(curve.getPoint(((paused ? 0 : t * 0.07) + i / 10) % 1)); m.position.y -= 1.3; m.rotation.y = phase * 2; });
    stations.forEach(({ model, collar, beacon }, i) => { const on = i === selected; collar.visible = on; model.scale.setScalar(on ? 1.3 : 0.95); model.rotation.y = on ? phase * 0.9 : Math.sin(phase * 0.5 + i) * 0.35; model.position.y = 0.3 + Math.sin(phase * 1.2 + i) * 0.08; beacon.rotation.y = phase * (on ? 0.42 : 0.16) * (i % 2 ? -1 : 1); beacon.scale.setScalar(on ? 1.16 + (paused ? 0 : Math.sin(phase * 1.8) * 0.08) : 0.86); const s = model.userData.scan; if (s) s.position.y = Math.sin(phase * 2) * 0.5; });
    return tour ? stations[selected].model : null;
  };
}, (i) => window.csPick(i));

document.addEventListener('cs-theme', () => { theme(); views.forEach((v) => v.rebuild()); });
let shown = '';
document.addEventListener('cs-data', () => { const k = JSON.stringify([window.csData.trend, KEYS.map(([n]) => window.csData.stats[n]), window.csData.stats.latest_scan]); if (k !== shown) { shown = k; views.forEach((v) => v.rebuild()); } });
document.addEventListener('cs-step', (e) => { selected = e.detail; views.forEach((v) => { v.dirty = true; }); });
(function loop() { views.forEach((v) => v.tick()); requestAnimationFrame(loop); })();
})();
