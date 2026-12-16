// The mock-up as built, in 3D, driven live by the simulation (flockguard/mockup/state).
// Geometry comes from the mock-up design page (hardware/mockup/index.html, PR #83): same sizes in mm,
// same parts. What moves here comes from the simulated nodes: curtains, fans, stove, mist, alarm,
// node status, sensor faults, wet litter, the one tank and its drip, the chicks, and the worker.
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const canvas = document.getElementById("mk3d");
const card = document.getElementById("mk3dCard");
const tagsBox = document.getElementById("mk3dTags");

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
const scene = new THREE.Scene();
scene.background = new THREE.Color("#e9eeeb");
const camera = new THREE.PerspectiveCamera(35, 1, 5, 8000);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.maxPolarAngle = Math.PI * 0.49;
scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8a7a, 0.9));
const sun = new THREE.DirectionalLight(0xffffff, 0.7); sun.position.set(-600, 900, 700); scene.add(sun);
const fill = new THREE.DirectionalLight(0xffffff, 0.3); fill.position.set(700, 400, -600); scene.add(fill);

// design coordinates (mm): x along the house (west->east), y from the base's front edge, z up
const P = (x, y, z) => new THREE.Vector3(x - 500, z, 275 - y);
const M = (c, o = {}) => new THREE.MeshStandardMaterial({ color: c, roughness: 0.8, metalness: 0, ...o });
const mat = {
  base: M(0xc49a6c), wall: M(0xb9b6ae), plaster: M(0xf1efe8), roof: M(0xc9ced4, { metalness: 0.15, roughness: 0.5 }),
  clear: M(0xbfe0ff, { transparent: true, opacity: 0.18, roughness: 0.1, depthWrite: false }),
  curtain: M(0x2f6fb0, { roughness: 0.6 }), litter: M(0xb08d57), wood: M(0x9b7148), black: M(0x2a2d31),
  fan: M(0x30343a), blade: M(0x51565e), pcbG: M(0x1f7a4a), pcbB: M(0x1d4f91), metal: M(0xb7bcc2, { metalness: 0.15, roughness: 0.45 }),
  box: M(0x3a4a5c), red: M(0xc0392b), chick: M(0xf6c544), cup: M(0xe8e8e8), stove: M(0x26282b, { roughness: 0.6 }),
  pipe: M(0x8f9499, { roughness: 0.5 }), tankBlack: M(0x1c1d1f, { roughness: 0.55 }), feeder: M(0xd9622b),
  frame: M(0x6b6b6b), tile: M(0xa0522d), water: M(0x4aa3df, { transparent: true, opacity: 0.8 }),
  glass: M(0xdff1ff, { transparent: true, opacity: 0.3, depthWrite: false }), wet: M(0x5a4426, { roughness: 1 }),
  person: M(0x2e7d6b), skin: M(0xe0b48a),
};
function box(x, y, z, dx, dy, dz, mt) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(dx, dz, dy), mt);
  m.position.copy(P(x + dx / 2, y + dy / 2, z + dz / 2)); scene.add(m); return m;
}
function cyl(x, y, z, r, h, mt, axis) {
  const m = new THREE.Mesh(new THREE.CylinderGeometry(r, r, h, 24), mt);
  m.position.copy(P(x, y, z));
  if (axis === "x") m.rotation.z = Math.PI / 2;
  if (axis === "y") m.rotation.x = Math.PI / 2;
  scene.add(m); return m;
}

// ---------- base and house shell ----------
box(0, 0, -9, 1000, 550, 9, mat.base);
const X0 = 40, X1 = 840, Y0 = 130, Y1 = 430, T = 5, WH = 200, RH = 290, YC = 280;
const CX = [241, 639];
box(X0, Y1 - T, 0, 800, T, WH, mat.wall);
box(X0, Y0, 0, 800, T, 40, mat.wall);
box(X0, Y0, 150, 800, T, 50, mat.wall);
[[X0, CX[0] - 170], [CX[0] + 170, CX[1] - 170], [CX[1] + 170, X1]].forEach(([a, b]) => box(a, Y0, 40, b - a, T, 110, mat.wall));
function gable(x, hole, door) {
  const s = new THREE.Shape(), h = 150;
  s.moveTo(-h, 0); s.lineTo(h, 0); s.lineTo(h, WH); s.lineTo(0, RH); s.lineTo(-h, WH); s.lineTo(-h, 0);
  const w = new THREE.Path(); w.moveTo(hole[0], 40); w.lineTo(hole[1], 40); w.lineTo(hole[1], 150); w.lineTo(hole[0], 150); w.lineTo(hole[0], 40); s.holes.push(w);
  if (door) { const d = new THREE.Path(); d.moveTo(door[0], 0); d.lineTo(door[0], door[2]); d.lineTo(door[1], door[2]); d.lineTo(door[1], 0); d.lineTo(door[0], 0); s.holes.push(d); }
  const m = new THREE.Mesh(new THREE.ExtrudeGeometry(s, { depth: T, bevelEnabled: false }), mat.wall);
  m.rotation.y = Math.PI / 2; const p = P(x, YC, 0); m.position.set(p.x, 0, p.z); scene.add(m);
}
gable(X0, [-75, 75]);
gable(X1 - T, [-115, 35], [55, 125, 140]);
box(X0 + T, YC - 5, RH - 12, 790, 10, 10, mat.wood);                      // ridge beam
box(X0 + T, Y0 + T, 0, 790, 290, 4, mat.litter);                         // litter, one space

// roof: front panels are sheet, back panels clear (as in the design, so you can see inside)
const roof = new THREE.Group(); scene.add(roof);
const ang = Math.atan2(RH - WH, YC - Y0), L = 195;
CX.forEach((cx) => [true, false].forEach((south) => {
  const thick = south ? 5 : 2;
  const m = new THREE.Mesh(new THREE.BoxGeometry(400, thick, L), south ? mat.roof : mat.clear);
  const dir = south ? new THREE.Vector3(0, -Math.sin(ang), Math.cos(ang)) : new THREE.Vector3(0, -Math.sin(ang), -Math.cos(ang));
  m.position.copy(P(cx, YC, RH).add(dir.multiplyScalar(L / 2))).add(new THREE.Vector3(0, thick / 2 + 1, 0));
  m.rotation.x = south ? ang : -ang; roof.add(m);
}));

// ---------- temperature tint on the floor of each section (blue cold, clear ok, red hot) ----------
const tint = CX.map((cx) => {
  const m = new THREE.Mesh(new THREE.PlaneGeometry(390, 286), new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0, depthWrite: false }));
  m.rotation.x = -Math.PI / 2; m.position.copy(P(cx, YC, 5)); scene.add(m); return m;
});

// ---------- per-section equipment ----------
const curtains = { 1: [], 2: [] }, fans = {}, mists = {}, boards = {}, leds = {}, beacons = {}, wets = {}, chicks = [];
function rollerCurtain(sec, kind, a0, a1, face, out) {
  const front = kind === "front", w = a1 - a0, mid = (a0 + a1) / 2, off = face + out * 7, H = 112, base = 40, top = base + H;
  const at = (u, z) => (front ? P(u, off, z) : P(off, u, z));
  const cm = new THREE.Mesh(front ? new THREE.BoxGeometry(w + 4, 1, 2) : new THREE.BoxGeometry(2, 1, w + 4), mat.curtain); scene.add(cm);
  const bar = new THREE.Mesh(front ? new THREE.BoxGeometry(w + 8, 5, 5) : new THREE.BoxGeometry(5, 5, w + 8), mat.frame); scene.add(bar);
  const roll = new THREE.Mesh(new THREE.CylinderGeometry(7, 7, w + 8, 18), mat.curtain); roll.position.copy(at(mid, top + 6));
  if (front) roll.rotation.z = Math.PI / 2; else roll.rotation.x = Math.PI / 2; scene.add(roll);
  curtains[sec].push({ cm, bar, roll, at, mid, H, top, cur: 0.05 });
}
CX.forEach((cx, i) => {
  const s = String(i + 1);
  rollerCurtain(s, "front", cx - 170, cx + 170, Y0, -1);
  const west = i === 0;
  rollerCurtain(s, "end", (west ? 280 : 240) - 75, (west ? 280 : 240) + 75, west ? X0 : X1, west ? -1 : 1);
  // hanging mixing fan
  box(cx + 89, YC - 1, 215, 2, 2, 63, mat.black);
  box(cx + 70, YC - 20, 180, 40, 40, 15, mat.fan);
  const hub = new THREE.Group(); hub.position.copy(P(cx + 90, YC, 179)); scene.add(hub);
  for (let k = 0; k < 3; k++) {
    const b = new THREE.Mesh(new THREE.BoxGeometry(32, 1.5, 8), mat.blade); b.position.set(9, 0, 0);
    const a = new THREE.Group(); a.rotation.y = (k * Math.PI * 2) / 3; a.add(b); hub.add(a);
  }
  fans[s] = { hub, cur: 0 };
  // feeders
  [[cx - 10, 330], [cx + (i === 0 ? -130 : 130), 215]].forEach(([fx, fy]) => {
    const topZ = WH + (fy < YC ? fy - Y0 : Y1 - fy) * (RH - WH) / (YC - Y0) - 8;
    box(fx - 0.5, fy - 0.5, 58, 1, 1, topZ - 58, mat.black);
    cyl(fx, fy, 38, 9, 40, mat.feeder); cyl(fx, fy, 5, 20, 6, mat.feeder);
  });
  // mister on a shelf on the back wall
  box(cx - 170, Y1 - T - 45, 104, 60, 45, 4, mat.wood);
  cyl(cx - 140, Y1 - T - 22, 128, 20, 40, mat.cup);
  const N = 90, arr = new Float32Array(N * 3), seeds = Array.from({ length: N }, () => Math.random());
  const geo = new THREE.BufferGeometry(); geo.setAttribute("position", new THREE.BufferAttribute(arr, 3));
  const pts = new THREE.Points(geo, new THREE.PointsMaterial({ color: 0xcfe9ff, size: 6, transparent: true, opacity: 0.8, depthWrite: false }));
  pts.visible = false; scene.add(pts);
  mists[s] = { pts, seeds, origin: P(cx - 140, Y1 - T - 22, 150) };
  // sensor post: SCD41 board turns red on a sensor fault
  box(cx + 55, YC + 15, 0, 10, 10, 90, mat.wood);
  boards[s] = box(cx + 52, YC + 12, 45, 16, 4, 16, mat.pcbG.clone());
  cyl(cx + 60, YC + 8, 70, 10, 18, mat.metal, "y");
  // bell drinker in the middle of the section, fed from the one tank
  const bell = new THREE.Mesh(new THREE.ConeGeometry(20, 22, 20, 1, true), mat.red); bell.position.copy(P(cx, YC, 22)); scene.add(bell);
  cyl(cx, YC, 11, 22, 6, mat.red);
  box(cx - 2, YC + 22, 1, 4, 383 - (YC + 22), 4, mat.cup);
  // ESP32 box behind the house: status LED (green normal, amber fallback, grey no power) and the alarm beacon
  box(cx - 120, 450, 0, 120, 80, 45, mat.box);
  box(cx - 100, 465, 45, 50, 26, 3, mat.black);
  leds[s] = new THREE.Mesh(new THREE.SphereGeometry(5, 12, 10), new THREE.MeshStandardMaterial({ color: 0x2ecc71, emissive: 0x2ecc71, emissiveIntensity: 0.8 }));
  leds[s].position.copy(P(cx - 30, 470, 50)); scene.add(leds[s]);
  const bcn = new THREE.Mesh(new THREE.CylinderGeometry(9, 9, 14, 16), new THREE.MeshStandardMaterial({ color: 0x7a1d14, emissive: 0xff2a1a, emissiveIntensity: 0 }));
  bcn.position.copy(P(cx - 70, 490, 52)); scene.add(bcn);
  const bl = new THREE.PointLight(0xff3020, 0, 400, 2); bl.position.copy(P(cx - 70, 490, 80)); scene.add(bl);
  beacons[s] = { bcn, bl };
  // wet litter patch (hidden until the simulation has one)
  const wet = new THREE.Mesh(new THREE.CircleGeometry(60, 28), mat.wet); wet.rotation.x = -Math.PI / 2;
  wet.position.copy(P(cx + 60, YC - 40, 4.6)); wet.visible = false; scene.add(wet); wets[s] = wet;
  // chicks: spread normally, crowd at the stove when cold, move to the walls when hot
  [[-150, 180], [-120, 250], [-60, 200], [-20, 320], [30, 170], [110, 230], [140, 330], [-100, 350], [160, 190], [70, 300]].forEach(([dx, y], k) => {
    const g = new THREE.Group();
    const body = new THREE.Mesh(new THREE.SphereGeometry(9, 12, 10), mat.chick); body.position.set(0, 13, 0);
    const head = new THREE.Mesh(new THREE.SphereGeometry(5, 10, 8), mat.chick); head.position.set(7, 24, 0);
    g.add(body, head); scene.add(g);
    const home = P(cx + dx, y, 0);
    chicks.push({ g, sec: s, home, pos: home.clone(), phase: k * 1.7 + i });
  });
});

// ---------- the one stove in the middle (on section 1's relay) ----------
const SX = 440, SY = 225;
box(SX - 45, SY - 45, 0, 90, 90, 4, mat.tile);
cyl(SX, SY, 42, 30, 76, mat.stove);
const stoveWin = new THREE.Mesh(new THREE.PlaneGeometry(22, 16), new THREE.MeshStandardMaterial({ color: 0xfff1c2, emissive: 0x000000 }));
stoveWin.position.copy(P(SX, SY - 30.5, 34)); scene.add(stoveWin);
cyl(SX, SY, 205, 7, 250, mat.pipe);
const stoveLight = new THREE.PointLight(0xff9a3c, 0, 520, 2); stoveLight.position.copy(P(SX, SY - 40, 40)); scene.add(stoveLight);
const STOVE = P(SX, SY, 0);

// ---------- the one raised tank, its sight tube, and the drip ----------
const TX = 440;
[[TX - 45, 450], [TX + 45, 450], [TX - 45, 535], [TX + 45, 535]].forEach(([lx, ly]) => box(lx - 4, ly - 4, 0, 8, 8, 150, mat.wood));
box(TX - 50, 445, 150, 100, 95, 6, mat.wood);
cyl(TX, 492, 226, 48, 140, mat.tankBlack);
box(TX - 22, 482, 296, 45, 20, 3, mat.pcbB);                              // level sensor on the lid
cyl(TX - 52, 470, 226, 5, 140, mat.glass);                                // sight tube (for the viewer)
const water = cyl(TX - 52, 470, 226, 4, 140, mat.water);
box(TX - 2, Y1 + 60, 18, 4, 4, 140, mat.cup);
box(TX - 2, Y1, 18, 4, 62, 4, mat.cup);
box(TX - 2, 383, 1, 4, Y1 - T - 383, 20, mat.cup);
box(CX[0], 383, 1, CX[1] - CX[0], 4, 4, mat.cup);
box(300, 462, 0, 80, 70, 110, mat.glass);                                 // hidden bottle the drip fills
box(340, 491, 112, 98, 2, 2, mat.cup);
box(352, 486, 104, 14, 12, 22, M(0xffffff));                              // IV drip regulator
const drops = Array.from({ length: 4 }, (_, k) => {
  const d = new THREE.Mesh(new THREE.SphereGeometry(2.5, 8, 6), mat.water); scene.add(d);
  return { d, ph: k / 4 };
});
const DRIP = P(340, 497, 100);

// ---------- the worker: walks to the tank or the section of each task ----------
const worker = new THREE.Group();
const torso = new THREE.Mesh(new THREE.CylinderGeometry(9, 11, 46, 14), mat.person); torso.position.y = 48;
const legs = new THREE.Mesh(new THREE.CylinderGeometry(8, 8, 26, 12), mat.black); legs.position.y = 13;
const headW = new THREE.Mesh(new THREE.SphereGeometry(9, 14, 12), mat.skin); headW.position.y = 81;
worker.add(torso, legs, headW); scene.add(worker);
const POST = { home: P(930, 80, 0), tank: P(400, 480, 0), 1: P(CX[0], 90, 0), 2: P(CX[1], 90, 0) };
worker.position.copy(POST.home);
const JOB_AR = { fix_drip: "تنظيف التنقيط", refill: "تعبئة الخزان", replace_litter: "تبديل الفرشة الرطبة",
  fix_sensor: "فحص الحساس", fix_device: "إصلاح الجهاز", isolate: "عزل القسم", check: "تفقّد" };
let workerGoal = POST.home.clone(), workerSay = "", workerSayUntil = 0;

// ---------- live state ----------
let MK = null;
const views = { iso: [[-600, 520, 820], [0, 90, 0]], front: [[0, 260, 1250], [0, 110, 0]], top: [[0, 1350, 40], [0, 0, 0]], back: [[350, 560, -1050], [0, 110, 0]] };
function setView(v) { const c = views[v]; camera.position.set(...c[0]); controls.target.set(...c[1]); controls.update(); }
setView("iso");
document.querySelectorAll("[data-mk3d-view]").forEach((b) => b.addEventListener("click", () => setView(b.dataset.mk3dView)));
const roofBox = document.getElementById("mk3dRoof");
if (roofBox) roofBox.addEventListener("change", () => (roof.visible = roofBox.checked));

window.addEventListener("mockup-state", (e) => { MK = e.detail; card.hidden = false; resize(); });
window.addEventListener("mockup-worker", (e) => onWorker(e.detail));
function onWorker(w) {
  w = w || {}; const text = w.text || "";
  const toTank = /drip|tank|refill|water|تنقيط|خزان|مي|ماء/i.test(text);
  const spot = toTank ? POST.tank : POST[w.section] || POST[1];
  workerGoal = spot.clone();
  const job = (text.match(/task #\d+: (\w+)/) || [])[1];
  const num = (text.match(/task #(\d+)/) || [])[1];
  workerSay = / got task /.test(text) ? `مهمة #${num}: ${JOB_AR[job] || job}` :
    / on task /.test(text) ? `يعمل على: ${JOB_AR[job] || job}` : "خلّص المهمة ✓";
  workerSayUntil = performance.now() + 9000;
}
(window.MK_WORKER || []).forEach(onWorker);

// labels above each section, the tank and the worker (HTML, positioned every frame)
const tagEls = {};
function tagEl(key, cls) {
  if (!tagEls[key]) { const d = document.createElement("div"); d.className = "mk3d-tag " + (cls || ""); tagsBox.appendChild(d); tagEls[key] = d; }
  return tagEls[key];
}
function place(el, v3, show = true) {
  const p = v3.clone().project(camera);
  const vis = show && p.z < 1 && Math.abs(p.x) < 1.1 && Math.abs(p.y) < 1.1;
  el.style.display = vis ? "block" : "none";
  if (vis) { el.style.left = ((p.x + 1) / 2) * canvas.clientWidth + "px"; el.style.top = ((1 - p.y) / 2) * canvas.clientHeight + "px"; }
}
const n = (v, dp = 1) => (v === null || v === undefined ? "—" : Number(v).toFixed(dp));

function tintFor(temp, target) {
  if (temp === null || temp === undefined || !target) return [0xffffff, 0];
  const d = temp - target;
  if (Math.abs(d) < 1.5) return [0xffffff, 0];
  const k = Math.min(1, (Math.abs(d) - 1.5) / 5);
  return [d > 0 ? 0xe4572e : 0x3a7bd5, 0.12 + 0.3 * k];
}

// ---------- resize and animate ----------
function resize() {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix();
}
window.addEventListener("resize", resize);
const clock = new THREE.Clock();
function frame() {
  requestAnimationFrame(frame);
  if (card.hidden) return;
  const dt = Math.min(clock.getDelta(), 0.05), t = clock.elapsedTime, now = performance.now();
  const secs = (MK && MK.sections) || {};
  let heat = 0, anyMist = false;
  for (const s of ["1", "2"]) {
    const S = secs[s]; if (!S) continue;
    const act = (S.devices && S.devices.actual) || {}, tgt = (S.devices && S.devices.target) || {};
    const online = S.online !== false;
    // curtains: 5..100 % open, rolled up from the bottom
    const open = Math.max(0, Math.min(1, (act.curtain ?? tgt.curtain ?? 5) / 100));
    curtains[s].forEach((c) => {
      c.cur += (open - c.cur) * Math.min(1, dt * 3);
      const h = Math.max(4, c.H * (1 - c.cur));
      c.cm.scale.y = h; c.cm.position.copy(c.at(c.mid, c.top - h / 2)); c.bar.position.copy(c.at(c.mid, c.top - h));
      c.roll.scale.set(1 + 0.6 * c.cur, 1, 1 + 0.6 * c.cur);
    });
    // fans spin with their speed
    const f = fans[s]; f.cur += ((online ? (act.fan ?? tgt.fan ?? 0) : 0) / 100 - f.cur) * Math.min(1, dt * 2);
    f.hub.rotation.y += dt * 18 * f.cur;
    // stove (only the node that has it)
    if (S.has_heater && online) heat = Math.max(heat, Math.min(1, act.heater ?? tgt.heater ?? 0));   // one stove (older layout: the brightest)
    // mist cloud
    const m = mists[s], on = online && (tgt.mist || 0) > 0; m.pts.visible = on; anyMist = anyMist || on;
    if (on) {
      const a = m.pts.geometry.attributes.position;
      m.seeds.forEach((sd, k) => { const ph = (t * 0.35 + sd) % 1; a.setXYZ(k, m.origin.x + Math.sin(k * 12.9 + t) * 26 * ph, m.origin.y + ph * 110, m.origin.z + Math.cos(k * 7.1 + t) * 26 * ph + ph * 60); });
      a.needsUpdate = true;
    }
    // node LED, alarm beacon, sensor board, wet litter
    const led = leds[s].material, col = !online ? 0x555555 : S.mode === "fallback" ? 0xf0a020 : 0x2ecc71;
    led.color.setHex(col); led.emissive.setHex(col); led.emissiveIntensity = online ? 0.9 : 0;
    const alarm = online && ((tgt.alarm || 0) > 0 || S.hot);
    const blink = alarm ? (Math.sin(t * 10) > 0 ? 1 : 0.15) : 0;
    beacons[s].bcn.material.emissiveIntensity = 1.4 * blink; beacons[s].bl.intensity = 2.2 * blink;
    boards[s].material.color.setHex(Object.keys(S.sensor_faults || {}).length ? 0xd0352a : 0x1f7a4a);
    wets[s].visible = !!S.wet_spot;
    // floor tint from the section's true mean temperature vs its target
    const tr = S.true || {};
    const [tc, op] = tintFor(tr.temp, S.target_temp);
    tint[+s - 1].material.color.setHex(tc); tint[+s - 1].material.opacity += (op - tint[+s - 1].material.opacity) * Math.min(1, dt * 2);
    // label
    const r = S.reading || {};
    const status = !online ? "بلا كهرباء" : S.mode === "fallback" ? "وضع احتياطي" : Object.keys(S.sensor_faults || {}).length ? "عطل حساس" : "";
    const el = tagEl("s" + s, status ? "bad" : "");
    el.innerHTML = `<b>القسم ${s}</b> ${n(r.temp)}° · ${n(r.rh, 0)}% · NH₃ ${n(r.nh3)} · CO₂ ${n(r.co2, 0)}` +
      `<br><small>المروحة ${Math.round(act.fan ?? 0)}% · الستارة ${Math.round(act.curtain ?? 0)}%${(tgt.mist || 0) > 0 ? " · رذاذ" : ""}${status ? " · " + status : ""}</small>`;
    place(el, P(CX[+s - 1], Y0 - 20, WH + 150));
  }
  // stove glow
  stoveWin.material.emissive.setHex(heat > 0.05 ? 0xffaa33 : 0x000000); stoveWin.material.emissiveIntensity = 1.3 * heat;
  stoveLight.intensity += (1.8 * heat - stoveLight.intensity) * Math.min(1, dt * 4);
  // tank level and drip
  const tank = MK && MK.tanks ? Object.values(MK.tanks)[0] : null;
  if (tank) {
    const frac = Math.max(0.01, Math.min(1, tank.level_l / tank.capacity_l));
    water.scale.y = frac; water.position.copy(P(TX - 52, 470, 156 + 70 * frac));
    const el = tagEl("tank", frac < 0.25 ? "bad" : "");
    el.innerHTML = `<b>الخزان</b> ${n(tank.level_l, 2)} / ${n(tank.capacity_l, 1)} لتر (${Math.round(frac * 100)}%)` +
      `<br><small>التنقيط ×${n(tank.factor, 2)} · تعبئات ${tank.refills}</small>`;
    place(el, P(TX, 492, 330));
    const rate = Math.max(0, tank.factor || 0);
    drops.forEach((d) => {
      d.ph = (d.ph + dt * 0.9 * rate) % 1; d.d.visible = rate > 0.01;
      d.d.position.copy(DRIP).add(new THREE.Vector3(0, -d.ph * 80, 0));
    });
  }
  // chicks: crowd at the stove when cold, spread to the walls when hot, bob while they walk
  chicks.forEach((c) => {
    const S = secs[c.sec]; let goal = c.home;
    const tr = (S && S.true) || {};
    if (S && tr.temp !== undefined && S.target_temp) {
      const d = tr.temp - S.target_temp;
      if (d < -2) goal = c.home.clone().lerp(STOVE, Math.min(0.75, 0.25 + (-d - 2) * 0.12));
      else if (d > 3) { const away = c.home.clone().sub(STOVE).setY(0).normalize().multiplyScalar(Math.min(60, (d - 3) * 15)); goal = c.home.clone().add(away); }
    }
    c.pos.lerp(goal, Math.min(1, dt * 0.6));
    c.g.position.set(c.pos.x, Math.abs(Math.sin(t * 3 + c.phase)) * 2, c.pos.z);
  });
  // the worker
  const to = workerGoal.clone().sub(worker.position).setY(0), dist = to.length();
  if (dist > 3) { to.normalize(); worker.position.addScaledVector(to, Math.min(dist, dt * 160)); worker.rotation.y = Math.atan2(to.x, to.z); worker.position.y = Math.abs(Math.sin(t * 9)) * 3; }
  else worker.position.y = 0;
  if (now > workerSayUntil + 20000) workerGoal = POST.home.clone();
  const wel = tagEl("worker", "worker");
  wel.innerHTML = `<b>العامل</b>${now < workerSayUntil ? "<br><small>" + workerSay.replace(/</g, "&lt;") + "</small>" : ""}`;
  place(wel, worker.position.clone().add(new THREE.Vector3(0, 115, 0)));
  updateBubbles(); updateTour(dt);
  controls.update(); renderer.render(scene, camera);
}

// ---------- the agent in the 3D page: steps, actions on the devices, approvals, goals ----------
const DEV_AR = { fan: "المراوح", curtain: "الستارة", heater: "المدفأة", mist: "الرذاذ", alarm: "الإنذار",
  worker_task: "مهمة للعامل", alert: "تنبيه", set_target_temp: "الحرارة المستهدفة", notify_vet: "إبلاغ الطبيب البيطري",
  isolate_section: "عزل القسم", feed_schedule: "مواعيد العلف", set_limits: "حدود الأمان" };
const TOOL_AR = { get_readings: "قرأ الحساسات", get_history: "راجع السجل", get_guidance: "قرأ حدود مرجع Aviagen",
  get_weather_forecast: "قرأ توقعات الطقس", propose_action: "اقترح إجراء", send_alert: "أرسل تنبيهاً", write_report: "كتب تقريراً" };
const STATUS_AR = { done: "نُفّذ ✓", executing: "قيد التنفيذ", no_ack: "الجهاز لم يرد", refused: "رفضه ESP32",
  rejected_by_rules: "رفضته القواعد", waiting_approval: "ينتظر المالك", blocked: "تغيّرت الظروف فلم يُنفَّذ",
  rejected_by_owner: "رفضه المالك", expired: "انتهت المهلة", sent: "أُرسل ✓", approved: "وافق المالك" };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const val = (a) => {
  let v = a.value; try { v = JSON.parse(v); } catch (_) { /* plain text */ }
  if (a.device === "heater" || a.device === "alarm") return v ? "تشغيل" : "إطفاء";
  if (a.device === "fan" || a.device === "curtain") return `${v}%`;
  if (a.device === "mist") return `${v} ث`;
  if (a.device === "set_target_temp") return `${v}°`;
  return typeof v === "string" ? v : JSON.stringify(v);
};
function devicePos(a) {
  const s = String(a.section || "1");
  if (a.device === "curtain" && curtains[s]) return curtains[s][0].roll.position.clone().add(new THREE.Vector3(0, 30, 0));
  if (a.device === "fan" && fans[s]) return fans[s].hub.position.clone().add(new THREE.Vector3(0, 40, 0));
  if (a.device === "heater") return P(SX, SY, 140);
  if (a.device === "mist" && mists[s]) return mists[s].origin.clone().add(new THREE.Vector3(0, 60, 0));
  if (a.device === "alarm" && beacons[s]) return beacons[s].bcn.position.clone().add(new THREE.Vector3(0, 40, 0));
  return worker.position.clone().add(new THREE.Vector3(0, 150, 0));
}
const bubbles = [];                     // {el, pos, until}
let seenAct = 0, firstPoll = true;
async function gw(path, opt) {
  const r = await fetch("/gw" + path, opt);
  if (!r.ok && r.status !== 409) throw new Error(r.status);
  return r.json();
}
function caption(text, ms = 9000) {
  const c = document.getElementById("mk3dCaption");
  c.textContent = text; c.hidden = false;
  clearTimeout(caption.t); caption.t = setTimeout(() => (c.hidden = true), ms);
}
async function pollAgent() {
  try {
    const [acts, appr, ev] = await Promise.all([gw("/actions"), gw("/approvals?status=pending"), gw("/events?hours=2")]);
    // actions: newest first in the table; a bubble over the device for each new one
    document.getElementById("agentActs").innerHTML = acts.slice(0, 8).map((a) =>
      `<tr><td>${a.id}</td><td>${esc(a.section || "—")}</td><td>${esc(DEV_AR[a.device] || a.device)}: ${esc(val(a)).slice(0, 60)}</td>` +
      `<td><span class="cat ${esc(a.category)}">${esc(a.category)}</span></td><td>${esc(STATUS_AR[a.status] || a.status)}</td></tr>`).join("");
    for (const a of acts.slice().reverse()) {
      if (a.id <= seenAct) continue;
      seenAct = a.id;
      if (firstPoll) continue;
      const el = tagEl("act" + a.id, a.category === "REJECT" ? "reject" : "agent");
      el.innerHTML = `الوكيل: ${esc(DEV_AR[a.device] || a.device)} ${esc(val(a)).slice(0, 40)}<br><small>الفئة ${esc(a.category)} · ${esc(STATUS_AR[a.status] || a.status)}</small>`;
      bubbles.push({ el, pos: devicePos(a), until: performance.now() + 12000, key: "act" + a.id });
      caption(`الوكيل ${a.category === "REJECT" ? "اقترح وردّته القواعد" : "قرّر"}: ${DEV_AR[a.device] || a.device} ${val(a)}` +
        (a.section ? ` بالقسم ${a.section}` : "") + ` · الفئة ${a.category} · ${STATUS_AR[a.status] || a.status}`);
    }
    firstPoll = false;
    // approvals waiting for the owner, with the buttons right here
    const box = document.getElementById("approvals");
    box.innerHTML = appr.length ? appr.map((p) => {
      const a = p.action || {};
      const left = Math.max(0, Math.round((p.expires_at * 1000 - Date.now()) / 60000));
      return `<div class="appr"><b>طلب #${p.id}: ${esc(DEV_AR[a.device] || a.device)} ${esc(val(a))}${a.section ? " بالقسم " + esc(a.section) : ""}</b>` +
        `<br><small>${esc(a.reason || "")}</small><br><small>يبقى ${left} دقيقة</small>` +
        `<div class="btns"><button class="primary" data-appr="${p.id}" data-ok="1">موافقة</button><button data-appr="${p.id}" data-ok="0">رفض</button></div></div>`;
    }).join("") : '<p class="sub">لا طلبات معلّقة.</p>';
    // the agent's steps, newest run first
    const runs = [];
    for (const e of ev) {
      let d = e.detail; try { d = JSON.parse(d); } catch (_) { d = {}; }
      if (e.kind === "goal_received") runs.push({ goal: d.goal, source: d.source, steps: [], answer: null, ts: e.ts });
      else if (e.kind === "agent_step" && runs.length) runs[runs.length - 1].steps.push(d);
      else if ((e.kind === "goal_finished" || e.kind === "goal_step_limit") && runs.length) runs[runs.length - 1].answer = d.answer || "—";
    }
    const last = runs[runs.length - 1];
    const st = document.getElementById("agentStatus");
    if (!last) st.textContent = "لم يعمل الوكيل بعد. أرسل هدفاً، أو غيّر الظروف من الأزرار وسيكتشفها المراقب.";
    else {
      st.textContent = `${last.answer ? "آخر تشغيل" : "يعمل الآن"} · ${last.source === "monitor" ? "بدأه المراقب لحاله" : "هدف من المالك"}: ${(last.goal || "").replace(/^Monitoring alert for /, "تنبيه: ").slice(0, 140)}`;
      document.getElementById("agentSteps").innerHTML = last.steps.map((s) =>
        `<li>${esc(TOOL_AR[s.tool] || s.tool)}${s.tool === "propose_action" && s.args ? ": " + esc(DEV_AR[s.args.device] || s.args.device) + " " + esc(val({ device: s.args.device, value: JSON.stringify(s.args.value) })) + (s.args.section ? " بالقسم " + esc(s.args.section) : "") : ""}${s.status ? " → " + esc(STATUS_AR[s.status] || s.status) : ""}</li>`).join("") +
        (last.answer ? `<li class="answer">${esc(last.answer)}</li>` : "");
    }
  } catch (_) {
    document.getElementById("agentStatus").textContent = "البوابة غير متصلة بالعارض (شغّل run_local.py --mockup).";
  }
}
setInterval(pollAgent, 3000); pollAgent();
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-appr]");
  if (b) {
    b.disabled = true;
    const r = await gw(`/approvals/${b.dataset.appr}`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approve: b.dataset.ok === "1" }) }).catch(() => null);
    caption(r ? (r.message || r.detail || "تم") : "تعذّر إرسال القرار");
    pollAgent(); return;
  }
  const g = ev.target.closest("[data-goal]");
  if (g) { document.getElementById("goalIn").value = g.dataset.goal; sendGoal(); }
});
async function sendGoal() {
  const text = document.getElementById("goalIn").value.trim();
  if (!text) return;
  caption("أُرسل الهدف إلى الوكيل: " + text, 6000);
  document.getElementById("agentStatus").textContent = "يعمل الوكيل على الهدف…";
  const r = await gw("/goals", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ goal: text }) }).catch(() => null);
  if (r && /no language model/.test(r.answer || "")) caption("الوكيل متوقف: لا مفتاح نموذج لغوي (FG_LLM_API_KEY) أو شغّل run_local.py مع --agent", 12000);
  pollAgent();
}
document.getElementById("goalForm").addEventListener("submit", (e) => { e.preventDefault(); sendGoal(); });

// bubbles follow their device; called from the frame loop
function updateBubbles() {
  const now = performance.now();
  for (let i = bubbles.length - 1; i >= 0; i--) {
    const b = bubbles[i];
    if (now > b.until) { b.el.remove(); delete tagEls[b.key]; bubbles.splice(i, 1); continue; }
    place(b.el, b.pos);
  }
}

// a slow camera tour for the video: around the house, then into each section, the stove and the tank
const TOUR = [[[-600, 520, 820], [0, 90, 0]], [[0, 300, 900], [0, 100, 0]], [[700, 420, 600], [0, 90, 0]],
  [[-260, 330, 330], [-259, 60, 5]], [[140, 320, 330], [139, 60, 5]], [[-60, 200, 260], [-60, 60, 50]],
  [[200, 520, -650], [-60, 200, -217]], [[-600, 520, 820], [0, 90, 0]]];
let tour = null;
document.getElementById("tourBtn").addEventListener("click", () => {
  tour = tour ? null : { i: 0, t: 0, from: [camera.position.toArray(), controls.target.toArray()] };
});
function updateTour(dt) {
  if (!tour) return;
  tour.t += dt / 4;                          // 4 s per leg
  const to = TOUR[tour.i], k = Math.min(1, tour.t), e = k * k * (3 - 2 * k);
  camera.position.fromArray(tour.from[0].map((v, j) => v + (to[0][j] - v) * e));
  controls.target.fromArray(tour.from[1].map((v, j) => v + (to[1][j] - v) * e));
  if (k >= 1) {
    tour.i++; tour.t = 0; tour.from = [to[0], to[1]];
    if (tour.i >= TOUR.length) tour = null;
  }
}

resize(); frame();
