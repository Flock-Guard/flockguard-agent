// FlockGuard 3D twin viewer: the Blender house (house.glb) with live simulated air,
// moving chicks, the sector nodes, and a label over each device the gateway moves (the decisions are on the dashboard).
// index.html shows the main simulation and only watches it. lab.html (lab.js) shows a private house that runs in the
// browser: it uses this same view through feed(), and nothing it does reaches the main simulation.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { buildEnvironment } from "./env.js";
import { watchBidi } from "./bidi.js";
import { makeStove, makeTank, makeExhaustFan, makeMistLine, makeNode, makeWorker, makeDoor,
         chickGeometry, birdGeometry, birdLength, feederGeometry, drinkerGeometry } from "./items.js";

const LAB = document.body.dataset.page === "lab";
export const $ = (id) => document.getElementById(id);
const fmt = (v, dp = 1) => (v === null || v === undefined ? "—" : Number(v).toFixed(dp));
const STATE_AR = { cold: "تشعر بالبرد · متكتلة", normal: "طبيعية", hot: "حر · متباعدة", draft: "تيار هواء", unknown: "—" };
const DEV_AR = { curtain: "النوافذ", heater: "الدفاية", alarm: "الإنذار", fan: "المراوح", mist: "الرذاذ",
                 worker_task: "مهمة للعامل", notify_vet: "إبلاغ البيطري", feed_schedule: "مواعيد العلف",
                 isolate_section: "عزل القسم", set_limits: "تغيير الحدود" };

let S = null;             // latest house state
let sel = 1;              // selected sector
let layer = "temp";
let lastStateAt = 0;

// world coordinates: sim (x east, y north, metres from the SW corner) -> three (x, y up, z south)
// The house is 30 × 12 m (house.toml [house], sim/blender/build_house.py L): change all three together.
// Its east end stays at world x = 30, where the farm's road, silo and power line meet it (env.js).
const HL = 30, X0 = 30 - HL;
const W3 = (x, y, h = 0) => new THREE.Vector3(x + X0, h, 6 - y);
const HC = () => new THREE.Vector3(X0 + HL / 2, 0, 0);      // the house's centre on the ground
// sectors come from the house (house.toml [house] sectors): 3 × 10 m
const NS = () => (S && S.grid ? S.grid.sectors : 3);
const SL = () => (S && S.grid ? S.grid.length / S.grid.sectors : HL / 3);
const LV = () => (S && S.heater_levels) || 3;               // the stove's top level (0 = off)
const lvlAr = (v) => (Number(v) ? `المستوى ${Math.round(Number(v))}` : "مطفأة");

// ---------- renderer, scene, camera ----------
const stage = $("stage"), canvas = $("three");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
const scene = new THREE.Scene();
scene.background = new THREE.Color("#f4f2ec");
const camera = new THREE.PerspectiveCamera(38, 2, 0.1, 600);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.maxPolarAngle = Math.PI * 0.495;
controls.minDistance = 1.2;
controls.maxDistance = 260;
scene.add(new THREE.HemisphereLight("#ffffff", "#9c8a63", 2.2));
const sun = new THREE.DirectionalLight("#ffffff", 2.0);
sun.position.set(-25, 45, -30);
scene.add(sun);

new ResizeObserver(() => {
  const w = stage.clientWidth, h = stage.clientHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}).observe(stage);

// ---------- the house from Blender ----------
let farm = null;                 // the land, trees and farm buildings around the house (decoration)
const house = { windows: [], heaters: [], lights: [], roof: [], loaded: false, floorY: 0,
                heaterAt: [], flues: [], hide: [], pans: [], waterLines: [], texts: [], secLines: [] };
new GLTFLoader().load("house.glb", (g) => {
  const root = g.scene;
  let floorTop = 0;
  root.traverse((o) => {
    const n = o.name || "";
    let m;
    if ((m = n.match(/^Wall([NS])_win(\d+)$/))) {
      house.windows.push({ obj: o, wall: m[1], i: +m[2], sign: Math.sign(o.rotation.x) || (m[1] === "N" ? 1 : -1) });
    } else if ((m = n.match(/^Heater(\d)$/))) {
      house.heaterAt[+m[1]] = o;               // replaced by a detailed stove (items.js)
    } else if (/^Flue\d$/.test(n)) {
      house.flues.push(o);
    } else if (/^(ESP32_S|ESP32_LED|NodeHalo|NodePost)\d$/.test(n)) {
      house.hide.push(o);                      // replaced by the detailed node (items.js)
    } else if (/^FeedPan/.test(n)) {
      house.pans.push(o);
    } else if (/^FeedDrop/.test(n)) {
      house.hide.push(o);
    } else if (n === "EndEast") {
      house.endEast = o;
    } else if (n === "Ground") {
      o.visible = false;                         // the farm around the house replaces it (env.js)
    } else if (/^SecLine/.test(n)) {
      house.secLines.push(o);
    } else if (/^Text/.test(n)) {
      house.texts.push(o);
    } else if (/^WaterLine/.test(n)) {
      house.waterLines.push(o);
    } else if (/^(Roof|Truss)/.test(n)) {
      house.roof.push(o);
    } else if (/_air(head)?\d+$/.test(n)) {
      o.visible = false;                       // static arrows: replaced by live ones
    }
    if (o.isMesh && o.material && /litter/i.test(o.material.name)) {
      o.geometry.computeBoundingBox();
      floorTop = Math.max(floorTop, new THREE.Box3().setFromObject(o).max.y);
    }
  });
  house.floorY = floorTop;
  root.position.x = X0 + HL / 2;             // Blender builds the house centred on its origin
  scene.add(root);
  root.updateMatrixWorld(true);
  buildEquipment();
  farm = buildEnvironment(scene, renderer, { houseX: [X0, X0 + HL] });
  for (let s = 0; s < 6; s++) {
    const l = new THREE.PointLight("#ff8a3d", 0, 9, 1.6);
    scene.add(l);
    house.lights[s] = l;
  }
  overlay.position.y = floorTop + 0.02;
  wet.position.y = floorTop + 0.03;
  setRoof($("showRoof").checked);
  house.loaded = true;
  $("loading").hidden = true;
  goCamera("overview", true);
}, undefined, (err) => { $("loading").textContent = "تعذّر تحميل house.glb: " + err.message; });

// ---------- the rules of the flock's age (Aviagen, from the gateway) ----------
export const daysAr = (n) => `${n} ${+n === 1 ? "يوم" : +n === 2 ? "يومين" : n <= 10 ? "أيام" : "يوماً"}`;
// The slider only shows another age's rules: it sends nothing, and the flock keeps its real age.
const rules = {};                       // age -> the gateway's guidance
let rulesAge = null;                    // the age on the slider; null = follow the flock
async function showAgeRules() {
  const age = rulesAge ?? Math.min(+$("rulesAge").max, S.age_days), own = age === S.age_days;
  $("flockAge").textContent = daysAr(S.age_days);
  $("rulesAge").value = age; $("rulesAgeOut").textContent = daysAr(age);
  $("rulesBack").disabled = own;
  if (!rules[age]) {
    try { const res = await fetch(`/gw/guidance?age=${age}`); if (res.ok) rules[age] = await res.json(); } catch { /* gateway starting */ }
    if (age !== +$("rulesAge").value) return;                              // the slider moved on meanwhile
  }
  const g = rules[age];
  $("ageRules").innerHTML = !g ? `<p class="sub">تظهر عندما تكون البوابة تعمل.</p>` : `<dl>
      <dt>الحرارة المطلوبة</dt><dd class="need">${g.handbook_target_temp_c} °م</dd>
      <dt>طبيعي</dt><dd><span class="num">${g.levels_c.cold_below}–${g.levels_c.warm_above}</span> °م</dd>
      <dt>الأمونيا</dt><dd>أقل من ${g.nh3_max_ppm} ppm</dd>
      <dt>وزن الطير</dt><dd>${g.body_weight_g} غ</dd>
    </dl>`;
  if (!g) shownFor = null;                                                 // ask again with the next state
}
let shownFor = null;
if ($("rulesAge")) {
  $("rulesAge").oninput = () => { rulesAge = +$("rulesAge").value; if (S) showAgeRules(); };
  $("rulesBack").onclick = () => { rulesAge = null; if (S) showAgeRules(); };
}

// ---------- full screen, hint ----------
$("fullBtn").addEventListener("click", () => {
  if (document.fullscreenElement) document.exitFullscreen(); else stage.requestFullscreen().catch(() => {});
});
setTimeout(() => document.querySelector(".stage-hint") && document.querySelector(".stage-hint").classList.add("gone"), 9000);

// ---------- names on hover ----------
const hoverables = [];          // {obj, name: () => [title, detail]} ; instanced: name(instanceId)
function hoverable(obj, name) { obj.userData.hover = name; hoverables.push(obj); }
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
let hoverAt = 0, hoverXY = null;
canvas.addEventListener("pointermove", (e) => { const r = canvas.getBoundingClientRect(); hoverXY = [e.clientX - r.left, e.clientY - r.top, r.width, r.height]; });
canvas.addEventListener("pointerleave", () => { hoverXY = null; $("hoverTip").hidden = true; });
function updateHover(now) {
  if (!hoverXY || now - hoverAt < 70) return;
  hoverAt = now;
  const [x, y, w, h] = hoverXY;
  mouse.set((x / w) * 2 - 1, -(y / h) * 2 + 1);
  ray.setFromCamera(mouse, camera);
  const hit = ray.intersectObjects(hoverables.filter((o) => o.visible), true)[0];
  const tip = $("hoverTip");
  if (!hit) { tip.hidden = true; canvas.style.cursor = ""; return; }
  let o = hit.object;
  while (o && !o.userData.hover) o = o.parent;
  if (!o) { tip.hidden = true; return; }
  const [title, detail] = o.userData.hover(hit.instanceId);
  tip.innerHTML = `<b>${title}</b>${detail ? `<small>${detail}</small>` : ""}`;
  tip.style.left = x + "px"; tip.style.top = y + "px";
  tip.hidden = false;
  canvas.style.cursor = "help";
}
const secOfX = (wx) => Math.max(1, Math.min(NS(), Math.floor((wx - X0) / SL()) + 1));   // world x → sector

function setRoof(on) { for (const o of house.roof) o.visible = on; }

// ---------- floor overlay (temperature, ammonia, humidity) ----------
const NX = HL, NY = 12;
const texData = new Uint8Array(NX * NY * 4);
const tex = new THREE.DataTexture(texData, NX, NY);
tex.magFilter = THREE.LinearFilter;
tex.colorSpace = THREE.SRGBColorSpace;
const overlay = new THREE.Mesh(new THREE.PlaneGeometry(HL, 12),
  new THREE.MeshBasicMaterial({ map: tex, transparent: true, opacity: 0.62, depthWrite: false }));
overlay.rotation.x = -Math.PI / 2;
overlay.position.x = X0 + HL / 2;
overlay.renderOrder = 1;
scene.add(overlay);
const wet = new THREE.Mesh(new THREE.CircleGeometry(1, 32),
  new THREE.MeshBasicMaterial({ color: "#5b3a12", transparent: true, opacity: 0.45, depthWrite: false }));
wet.rotation.x = -Math.PI / 2;
wet.renderOrder = 2;
wet.visible = false;
scene.add(wet);

function scales() {
  const t = S ? S.target_temp : 27;
  return {
    temp: { unit: "°م", dom: [t - 6, t + 6], stops: ["#2a78d6", "#f1efe9", "#d9480f"], label: `الحرارة نسبةً للهدف ${fmt(t, 1)}°` },
    nh3: { unit: "ppm", dom: [0, 25], stops: ["#fffbea", "#f59f00", "#6b3200"], label: "الأمونيا (الحد 20)" },
    rh: { unit: "%", dom: [20, 100], stops: ["#f7fafd", "#5b9bd5", "#0b3d7a"], label: "الرطوبة" },
  };
}
const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
function colorAt(L, v) {
  let f = (v - L.dom[0]) / (L.dom[1] - L.dom[0]);
  f = Math.max(0, Math.min(1, f)) * (L.stops.length - 1);
  const i = Math.min(L.stops.length - 2, Math.floor(f)), k = f - i;
  const a = hex(L.stops[i]), b = hex(L.stops[i + 1]);
  return a.map((x, j) => Math.round(x + (b[j] - x) * k));
}
function paintOverlay() {
  if (!S || layer === "none") { overlay.visible = false; return; }
  overlay.visible = true;
  const L = scales()[layer], f = S.fields[layer];
  for (let j = 0; j < NY; j++) for (let i = 0; i < NX; i++) {
    const [r, g, b] = colorAt(L, f[j][i]), k = (j * NX + i) * 4;
    texData[k] = r; texData[k + 1] = g; texData[k + 2] = b; texData[k + 3] = 255;
  }
  tex.needsUpdate = true;
}
let lastLegendKey = "";
function drawLegend() {
  const parts = [];
  if (layer !== "none") {
    const L = scales()[layer];
    const grad = `linear-gradient(to left, ${L.stops.join(",")})`;
    parts.push(`<span>${L.label} <span class="num">${fmt(L.dom[0], 0)}</span><span class="bar" style="background:${grad}"></span>${/[a-z%]/i.test(L.unit) ? `<span class="num">${fmt(L.dom[1], 0)} ${L.unit}</span>` : `${fmt(L.dom[1], 0)} ${L.unit}`}</span>`);
  }
  parts.push(`<span><span class="dot"></span>${(birdAgeShown ?? 7) < 14 ? "صوص" : "فروج"}</span>`);
  parts.push('<span><span style="display:inline-block;width:16px;height:3px;background:#2a78d6;vertical-align:middle;margin-inline-end:4px"></span>هواء داخل من النوافذ</span>');
  parts.push('<span><span style="display:inline-block;width:10px;height:10px;background:#0e5a2a;border-radius:2px;vertical-align:middle;margin-inline-end:4px"></span>جهاز القياس</span>');
  $("legend").innerHTML = parts.join("");
}

// ---------- chicks ----------
// the birds' shape and colour follow the flock age (yellow chicks → white broilers), from the house's state
const birdGeos = new Map();
let birdAgeShown = null;
function birdAge() {
  return S ? S.age_days : 7;
}
function birdGeo(age) {
  const a = Math.round(age);
  if (!birdGeos.has(a)) birdGeos.set(a, birdGeometry(a));
  return birdGeos.get(a);
}
const chickMat = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.85 });
let chicks = null, cur = null, tgt = null, head = null, life = null;
const dummy = new THREE.Object3D();
function ensureChicks(n) {
  if (chicks && chicks.count === n) return;
  if (chicks) { scene.remove(chicks); hoverables.splice(hoverables.indexOf(chicks), 1); }
  birdAgeShown = Math.round(birdAge());
  chicks = new THREE.InstancedMesh(birdGeo(birdAgeShown), chickMat, n);
  chicks.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  scene.add(chicks);
  cur = new Float32Array(n * 2); tgt = new Float32Array(n * 2); head = new Float32Array(n);
  // each chick's own small life between simulation steps: wander offset, its target, timer, peck phase
  life = { ox: new Float32Array(n), oy: new Float32Array(n), tx: new Float32Array(n), ty: new Float32Array(n),
           t: new Float32Array(n).map(() => Math.random() * 3), peck: new Float32Array(n).map(() => Math.random() * 6) };
  hoverable(chicks, (id) => [`${birdAgeShown < 14 ? "صوص" : "فروج"} · القسم ${S ? S.chicks.sector[id] : "?"}`, `عمر ${daysAr(birdAgeShown)}`]);
  for (let i = 0; i < n; i++) { cur[2 * i] = S.chicks.x[i]; cur[2 * i + 1] = S.chicks.y[i]; }
}
function updateChicks(dt) {
  if (!chicks) return;
  const want = Math.round(birdAge());
  if (want !== birdAgeShown) { chicks.geometry = birdGeo(want); birdAgeShown = want; }
  chicks.visible = $("showChicks").checked;
  const k = Math.min(1, dt * 3);
  const y0 = house.floorY;
  const L = life, now = performance.now() / 1000;
  for (let i = 0; i < chicks.count; i++) {
    const dx = tgt[2 * i] - cur[2 * i], dy = tgt[2 * i + 1] - cur[2 * i + 1];
    cur[2 * i] += dx * k; cur[2 * i + 1] += dy * k;
    // wander a little around its place, now and then, and peck when standing
    L.t[i] -= dt;
    if (L.t[i] <= 0) {
      const a = Math.random() * Math.PI * 2, r = Math.random() * 0.35;
      L.tx[i] = Math.cos(a) * r; L.ty[i] = Math.sin(a) * r;
      L.t[i] = 1.5 + Math.random() * 4;
    }
    const wx = L.tx[i] - L.ox[i], wy = L.ty[i] - L.oy[i], wd = Math.hypot(wx, wy), step = Math.min(wd, dt * 0.35);
    if (wd > 1e-3) { L.ox[i] += (wx / wd) * step; L.oy[i] += (wy / wd) * step; }
    const moving = wd > 0.02 || dx * dx + dy * dy > 1e-4;
    const mx = dx * k + (wd > 1e-3 ? (wx / wd) * step : 0), my = dy * k + (wd > 1e-3 ? (wy / wd) * step : 0);
    if (mx * mx + my * my > 1e-8) {
      const want = Math.atan2(my, mx);
      let d = want - head[i]; d = Math.atan2(Math.sin(d), Math.cos(d));
      head[i] += d * Math.min(1, dt * 8);
    }
    L.peck[i] += dt * (moving ? 0 : 1);
    const pk = moving ? 0 : Math.max(0, Math.sin(L.peck[i] * 5.5)) * (Math.sin(L.peck[i] * 0.7 + i) > 0.3 ? 1 : 0);
    const p = W3(cur[2 * i] + L.ox[i], cur[2 * i + 1] + L.oy[i], y0 + (moving ? Math.abs(Math.sin(now * 14 + i)) * 0.025 : 0));
    dummy.position.copy(p);
    dummy.rotation.set(0, head[i], -0.55 * pk);
    dummy.updateMatrix();
    chicks.setMatrixAt(i, dummy.matrix);
  }
  chicks.instanceMatrix.needsUpdate = true;
}

// ---------- air arrows at the windward windows ----------
const arrows = [];
for (let i = 0; i < 10; i++) {
  const a = new THREE.ArrowHelper(new THREE.Vector3(0, -0.4, 1).normalize(), new THREE.Vector3(), 1, 0x2a78d6, 0.35, 0.22);
  a.visible = false;
  scene.add(a);
  arrows.push(a);
}
// ---------- detailed equipment (items.js): stoves, feeders, drinkers from the model's places ----------
const v3 = () => new THREE.Vector3();
function buildEquipment() {
  const fy = house.floorY;
  const flueTop = house.flues.length ? new THREE.Box3().setFromObject(house.flues[0]).max.y + 0.25 : 4.2;
  house.flueTop = flueTop;
  house.heaterAt.forEach((o) => { if (o) o.visible = false; });
  for (const o of house.secLines) o.visible = false;
  for (const t of house.texts) t.visible = false;      // "SECTOR n" on the floor: drawn again for 3 sectors

  for (const w of house.windows) {
    hoverable(w.obj, () => {
      const xc = HL / (house.windows.length / 2) * (w.i + 0.5), s = Math.min(NS() - 1, Math.floor(xc / SL()));
      return [`نافذة · القسم ${s + 1} · ${w.wall === "N" ? "الجدار الشمالي" : "الجدار الجنوبي"}`,
              S ? `مفتوحة ${Math.round(S.sectors[s].devices.actual.curtain)}%` : ""];
    });
  }
  buildEastDoor();
  for (const f of house.flues) f.visible = false;


  for (const o of house.hide) o.visible = false;
  // pan feeders on the feed line
  if (house.pans.length) {
    const lineY = 0.55, geo = feederGeometry(Math.max(0.05, lineY - fy - 0.14));
    const im = new THREE.InstancedMesh(geo, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.5 }), house.pans.length);
    const d = new THREE.Object3D();
    house.pans.forEach((o, k) => {
      const p = new THREE.Box3().setFromObject(o).getCenter(v3());
      o.visible = false;
      d.position.set(p.x, fy, p.z); d.updateMatrix(); im.setMatrixAt(k, d.matrix);
    });
    scene.add(im);
    hoverable(im, () => ["معلف صحن (خط العلف)", "يُعبّأ تلقائياً من خط العلف"]);
  }
  // nipple drinkers with drip cups every 30 cm under each water line
  const lines = house.waterLines.map((o) => new THREE.Box3().setFromObject(o));
  const xs = []; for (let x = X0 + 1.2; x <= X0 + HL - 1.2; x += 0.3) xs.push(x);
  if (lines.length) {
    const im = new THREE.InstancedMesh(drinkerGeometry(), new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.45 }), xs.length * lines.length);
    const d = new THREE.Object3D();
    let k = 0;
    for (const b of lines) {
      const c = b.getCenter(v3());
      for (const x of xs) { d.position.set(x, b.min.y, c.z); d.updateMatrix(); im.setMatrixAt(k++, d.matrix); }
    }
    scene.add(im);
    hoverable(im, (id) => {
      const s = secOfX(xs[id % xs.length]), t = S && S.sectors[s - 1].tank;
      return [`مشرب حلمة مع كأس · القسم ${s}`, t ? `من خزان ${s}${t.factor < 0.95 ? ` · الخط مسدود جزئياً (${Math.round(t.factor * 100)}%)` : ""}` : ""];
    });
  }
}

// the east end wall gets a doorway and a double door, where the worker comes in
let door = null;
function buildEastDoor() {
  const e = house.endEast;
  if (!e) return;
  const b = new THREE.Box3().setFromObject(e), mat = e.material;
  const W = 2.4, H = 2.3, zc = W3(0, 6.5).z;       // doorway centred on y = 6.5 m
  const thick = b.max.x - b.min.x, xMid = (b.min.x + b.max.x) / 2, top = b.max.y, bot = b.min.y;
  e.visible = false;
  const wall = (z0, z1, y0, y1) => {
    if (z1 - z0 < 0.01 || y1 - y0 < 0.01) return;
    const m = new THREE.Mesh(new THREE.BoxGeometry(thick, y1 - y0, z1 - z0), mat);
    m.position.set(xMid, (y0 + y1) / 2, (z0 + z1) / 2);
    m.castShadow = m.receiveShadow = true;
    scene.add(m);
  };
  wall(b.min.z, zc - W / 2 - 0.08, bot, top);
  wall(zc + W / 2 + 0.08, b.max.z, bot, top);
  wall(zc - W / 2 - 0.08, zc + W / 2 + 0.08, bot + H + 0.08, top);
  door = makeDoor(W, H);
  door.group.position.set(xMid, house.floorY > bot ? house.floorY : bot, zc);
  scene.add(door.group);
  hoverable(door.group, () => ["باب العنبر (الشرقي)", "يُفتح عند مرور العامل"]);
}

// ---------- exhaust fans, mist lines, tanks and nodes (simulation extras: not in the Blender model) ----------
const fanObjs = [], mistObjs = [], tankObjs = [], nodeObjs = [];
// stoves where the simulation has them (house.toml [heater]), and the sector marks on the floor
const stoveObjs = [];
function floorText(text) {
  const c = document.createElement("canvas"); c.width = 1024; c.height = 256;
  const g = c.getContext("2d");
  g.fillStyle = "rgba(255,255,255,0.92)"; g.font = "bold 150px 'IBM Plex Sans Arabic', 'Noto Sans Arabic', Tahoma, sans-serif";
  g.textAlign = "center"; g.textBaseline = "middle"; g.direction = "rtl"; g.fillText(text, 512, 135);
  const t = new THREE.CanvasTexture(c); t.anisotropy = 4;
  const m = new THREE.Mesh(new THREE.PlaneGeometry(6, 1.5), new THREE.MeshBasicMaterial({ map: t, transparent: true, depthWrite: false }));
  m.rotation.x = -Math.PI / 2;
  return m;
}
function ensureStoves() {
  if (!S || !house.loaded || stoveObjs.length === S.sectors.length) return;
  const fy = house.floorY;
  S.sectors.forEach((sec, i) => {
    const [hx, hy] = sec.heater_xy;
    const st = makeStove((house.flueTop || 4.2) - fy);
    st.group.position.copy(W3(hx, hy, fy));
    scene.add(st.group);
    stoveObjs.push(st);
    let glowMesh = null;
    st.group.traverse((x) => { if (!glowMesh && x.isMesh && x.material === st.glow) glowMesh = x; });
    house.heaters[i] = glowMesh;               // the light, the glow and the agent's label use it
    hoverable(st.group, () => {
      const d = S && S.sectors[i] ? S.sectors[i].devices : null;
      return [`مدفأة فحم · القسم ${i + 1}`, d ? (d.target.heater ? `تعمل · ${lvlAr(d.target.heater)} من ${LV()}` : "مطفأة") : ""];
    });
  });
  for (let k = 1; k < NS(); k++) {                    // sector boundaries: a dashed white line
    for (let y = 0.4; y < 11.6; y += 0.8) {
      const d = new THREE.Mesh(new THREE.PlaneGeometry(0.12, 0.45), new THREE.MeshBasicMaterial({ color: "#ffffff", transparent: true, opacity: 0.85 }));
      d.rotation.x = -Math.PI / 2; d.position.copy(W3(SL() * k, y, fy + 0.025)); scene.add(d);
    }
  }
  for (let k = 0; k < NS(); k++) {
    const t = floorText(`القسم ${k + 1}`);
    t.position.copy(W3(SL() * k + SL() / 2, 8.6, fy + 0.03)); scene.add(t);
  }
}
function ensureFans() {
  if (!S || !S.fans || fanObjs.length === S.fans.length) return;
  for (const f of S.fans) {
    const fan = makeExhaustFan(0.95);
    fan.group.position.copy(W3(f.x, 0.22, 1.2));    // in the south wall, the shutters outside
    scene.add(fan.group);
    fanObjs.push({ g: fan.group, fan, sector: f.sector });
    hoverable(fan.group, () => [`مروحة شفط · القسم ${f.sector}`, S ? `${Math.round(S.sectors[f.sector - 1].devices.actual.fan || 0)}%` : ""]);
  }
}
function ensureMist() {
  if (!S || !S.mist || mistObjs.length === S.mist.length) return;
  for (const m of S.mist) {
    const line = makeMistLine(m.x1 - m.x0, 2.7, 3.5);
    line.group.position.copy(W3(m.x0, m.y, house.floorY));
    scene.add(line.group);
    mistObjs.push({ line, sector: m.sector });
    hoverable(line.group, () => {
      const on = (S.mist || []).find((x) => x.sector === m.sector);
      return [`خط رذاذ · القسم ${m.sector}`, on && on.on ? `يعمل · باقي ${on.left_s} ث` : "متوقف"];
    });
  }
}
function ensureTanks() {
  if (!S || tankObjs.length === S.sectors.length) return;
  S.sectors.forEach((sec, s) => {
    const t = makeTank({ toWall: 0.9 });
    t.group.position.copy(W3(SL() * s + 2.0, 13.3, 0));
    t.group.rotation.y = Math.PI;                    // outlet pipe towards the north wall
    scene.add(t.group);
    tankObjs.push(t);
    hoverable(t.group, () => {
      const k = S.sectors[s].tank;
      return [`خزان ماء · القسم ${s + 1}`, k ? `${Math.round(k.level_l)} من ${k.capacity_l} ل (${Math.round((100 * k.level_l) / k.capacity_l)}%)` +
        (k.factor < 0.95 ? ` · تشرب الصيصان ${Math.round(k.factor * 100)}%` : "") : ""];
    });
  });
  S.sectors.forEach((sec, s) => {
    const n = sec.sensors[0], node = makeNode();
    node.group.position.copy(W3(n.x, n.y, house.floorY));
    scene.add(node.group);
    nodeObjs.push(node);
    hoverable(node.group, () => {
      const q = S.sectors[s], r = q.reading || {}, nd = q.node || {};
      const st = nd.online === false ? "بلا كهرباء" : nd.mode === "fallback" ? "وضع احتياطي" : "متصلة";
      return [`جهاز القياس · القسم ${s + 1} · ${st}`, `${fmt(r.temp)}° · ${fmt(r.rh, 0)}% · CO₂ ${fmt(r.co2, 0)} · NH₃ ${fmt(r.nh3, 0)}` +
        (q.devices.target.alarm ? " · الإنذار يعمل" : "")];
    });
  });
}
function updateTanks() {
  tankObjs.forEach((t, s) => {
    const k = S.sectors[s].tank;
    const f = k ? k.level_l / k.capacity_l : 0.5;
    t.setLevel(f, k && k.factor < 0.95 ? "#c98a2b" : f < 0.25 ? "#d65a4a" : "#2f8fd8");
  });
}
function animateDevices(dt) {
  if (!S) return;
  for (const f of fanObjs) {
    const sec = S.sectors[f.sector - 1];
    f.fan.update(dt, sec ? sec.devices.actual.fan / 100 : 0);
  }
  for (const m of mistObjs) {
    const on = (S.mist || []).find((x) => x.sector === m.sector);
    m.line.update(dt, !!(on && on.on));
  }
  const now = performance.now();
  nodeObjs.forEach((n, s) => {
    const sec = S.sectors[s];
    if (!sec) return;
    const faults = {};
    for (const x of sec.sensors) if (x.fault || (x.drift && Object.keys(x.drift).length)) faults[x.type] = true;
    n.update(now, { online: !sec.node || sec.node.online, fallback: sec.node && sec.node.mode === "fallback",
                    alarm: !!sec.devices.target.alarm, faults });
  });
}

function updateDevices() {
  if (!S) return;
  ensureStoves();
  ensureFans();
  ensureMist();
  ensureTanks();
  updateTanks();
  const north = (S.outside.wind_from || "north") === "north";
  const wind = S.outside.wind_ms;
  S.windows.forEach((w, i) => {
    const a = arrows[i];
    const show = $("showAir").checked && w.open > 0.06 && wind > 0.3;
    a.visible = show;
    if (!show) return;
    const y = north ? 11.6 : 0.4;
    a.position.copy(W3(w.x, y, 2.55));
    a.setDirection(new THREE.Vector3(0, -0.45, north ? 1 : -1).normalize());
    a.setLength(0.6 + w.open * Math.min(wind, 8) * 0.45, 0.35, 0.22);
  });
  for (const win of house.windows) {
    const xc = HL / (house.windows.length / 2) * (win.i + 0.5), s = Math.min(NS() - 1, Math.floor(xc / SL()));
    const open = S.sectors[s].devices.actual.curtain / 100;
    win.obj.rotation.x = win.sign * THREE.MathUtils.degToRad(4 + 56 * open);
  }
  S.sectors.forEach((sec, s) => {
    const lvl = sec.devices.actual.heater / LV();       // 0..1 of full heat
    const h = house.heaters[s];
    if (h) { h.material.emissive = new THREE.Color("#ff6a1a"); h.material.emissiveIntensity = lvl * 1.4; }
    const l = house.lights[s];
    if (l) { l.intensity = lvl * 22; l.position.copy(W3(sec.heater_xy[0], sec.heater_xy[1], 1.1)); }
  });
  // the dark patch follows the litter wetness, so it stays after the leak is fixed and dries slowly
  const Wf = S.fields.litter, cell = S.grid.cell_m;
  const wj = Math.min(S.grid.ny - 1, Math.floor(S.wet_spot.xy[1] / cell)), wi = Math.min(S.grid.nx - 1, Math.floor(S.wet_spot.xy[0] / cell));
  const wv = Wf ? Wf[wj][wi] : (S.wet_spot.on ? 1 : 0);
  wet.visible = wv > 0.05;
  if (wet.visible) {
    wet.position.x = S.wet_spot.xy[0] + X0; wet.position.z = 6 - S.wet_spot.xy[1];
    wet.scale.setScalar(S.wet_spot.size / 2 * (0.6 + 0.4 * Math.min(1, wv)));
    wet.material.opacity = 0.15 + 0.4 * Math.min(1, wv);
  }
}

// ---------- labels over the scene ----------
const labelBox = $("labels");
const tags = [];
function buildTags() {
  labelBox.innerHTML = "";
  tags.length = 0;
  S.sectors.forEach((sec, s) => {
    const a = document.createElement("div"); a.className = "tag"; labelBox.appendChild(a);
    tags.push({ el: a, pos: () => W3(SL() * s + SL() / 2, 6, 3.9), text: () => `القسم ${s + 1} · ${STATE_AR[sec_b(s).state] || "—"}`, cls: () => "tag st-" + sec_b(s).state });
    const n = document.createElement("div"); n.className = "tag node"; labelBox.appendChild(n);
    const sn = S.sectors[s].sensors[0];
    tags.push({ el: n, pos: () => W3(sn.x, sn.y, 0.85), text: () => nodeText(s), cls: () => "tag node" });
    const named = (pos, text) => {
      const e = document.createElement("div"); e.className = "tag name"; labelBox.appendChild(e);
      tags.push({ el: e, pos, text, cls: () => "tag name", name: true });
    };
    const hx = sec.heater_xy || [SL() * s + SL() / 2, 6];
    named(() => W3(hx[0], hx[1], 2.2), () => `مدفأة فحم ${s + 1}${S.sectors[s].devices.target.heater ? " · " + lvlAr(S.sectors[s].devices.target.heater) : ""}`);
    named(() => W3(SL() * s + 2.0, 13.3, 3.1), () => {
      const k = S.sectors[s].tank;
      return k ? `خزان ${s + 1} · ${Math.round(k.level_l)} ل (${Math.round((100 * k.level_l) / k.capacity_l)}%)` : `خزان ${s + 1}`;
    });
    const f = (S.fans || []).find((o) => o.sector === s + 1);
    if (f) named(() => W3(f.x, 0.15, 2.2), () => `مراوح ${s + 1} · ${Math.round(S.sectors[s].devices.actual.fan || 0)}%`);
    named(() => W3(SL() * s + SL() * 0.73, 6, 2.95), () => `خط رذاذ ${s + 1}${S.sectors[s].devices.target.mist ? " · يعمل" : ""}`);
    named(() => W3(sn.x, sn.y, 1.55), () => `إنذار ${s + 1}${S.sectors[s].devices.target.alarm ? " · يعمل!" : ""}`);
  });
  named0(() => W3(4, 5.4, 0.7), () => "خط الشرب (المشارب)");
  named0(() => W3(4, 2.4, 0.9), () => "خط العلف (المعالف)");
}
function named0(pos, text) {
  const e = document.createElement("div"); e.className = "tag name"; labelBox.appendChild(e);
  tags.push({ el: e, pos, text, cls: () => "tag name", name: true });
}
const sec_b = (s) => S.sectors[s].behaviour || { state: "unknown" };
function nodeText(s) {
  const r = S.sectors[s].reading, nd = S.sectors[s].node;
  if (nd && !nd.online) return `جهاز القياس ${s + 1} · بلا كهرباء`;
  if (nd && nd.mode === "fallback") return `جهاز القياس ${s + 1} · وضع احتياطي · ${r.temp === null ? "—" : fmt(r.temp) + "°"}`;
  return `جهاز القياس ${s + 1} · ${r.temp === null ? "لا قراءة" : fmt(r.temp) + "°"} · NH₃ ${fmt(r.nh3, 0)}`;
}
function updateTags() {
  const show = $("showLabels").checked && S;
  labelBox.hidden = !show;
  if (!show) return;
  const w = stage.clientWidth, h = stage.clientHeight;
  const names = $("showNames").checked;
  for (const t of tags) {
    if (t.name && !names) { t.el.style.display = "none"; continue; }
    const v = t.pos().project(camera);
    if (v.z > 1 || v.x < -1.1 || v.x > 1.1 || v.y < -1.1 || v.y > 1.1) { t.el.style.display = "none"; continue; }
    t.el.style.display = "";
    t.el.style.left = ((v.x + 1) / 2) * w + "px";
    t.el.style.top = ((1 - v.y) / 2) * h + "px";
    const txt = t.text(); if (t.el.textContent !== txt) t.el.textContent = txt;
    const c = t.cls(); if (t.el.className !== c) t.el.className = c;
  }
}

// ---------- camera presets ----------
let camAnim = null;
function goCamera(name, instant = false) {
  const s = sel - 1, cx = SL() * s + SL() / 2;
  let pos, look;
  if (name === "overview") { pos = HC().add(new THREE.Vector3(6, 22, -28)); look = HC(); }
  else { pos = W3(Math.max(1.2, cx - 4), 10.8, 2.2); look = W3(cx + 1.5, 4.5, 0.3); }
  if (instant) { camera.position.copy(pos); controls.target.copy(look); controls.update(); return; }
  camAnim = { t: 0, p0: camera.position.clone(), l0: controls.target.clone(), p1: pos, l1: look };
  for (const b of $("cams").children) b.classList.toggle("on", b.dataset.cam === name);
}
$("cams").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) goCamera(b.dataset.cam); });

// ---------- render loop ----------
let last = performance.now();
function frame(now) {
  const dt = Math.min(0.1, (now - last) / 1000); last = now;
  if (camAnim) {
    camAnim.t = Math.min(1, camAnim.t + dt / (camAnim.slow ? 4 : 0.9));
    const e = camAnim.t < 0.5 ? 2 * camAnim.t * camAnim.t : 1 - Math.pow(-2 * camAnim.t + 2, 2) / 2;
    camera.position.lerpVectors(camAnim.p0, camAnim.p1, e);
    controls.target.lerpVectors(camAnim.l0, camAnim.l1, e);
    if (camAnim.t >= 1) camAnim = null;
  }
  controls.update();
  updateChicks(dt);
  animateDevices(dt);
  updateTags();
  updateAgent3d(dt);
  updateHover(now);
  if (door) door.update(dt, Math.abs(worker3.position.x - door.group.position.x) < 2.6 && Math.abs(worker3.position.z - door.group.position.z) < 2.5 ? 1 : 0);
  if (farm) farm.update(dt);
  renderer.render(scene, camera);
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

// ---------- data stream ----------
/** A new state of the house: from the main simulation (connect), or from the visitor's own (lab.js). */
export function feed(state) {
    const first = !S;
    S = state;
    lastStateAt = Date.now();
    ensureChicks(S.chicks.x.length);
    for (let i = 0; i < chicks.count; i++) { tgt[2 * i] = S.chicks.x[i]; tgt[2 * i + 1] = S.chicks.y[i]; }
    if (first) { buildTags(); buildSectors(); }
    const legendKey = `${S.target_temp}|${S.age_days}`;
    if (first || legendKey !== lastLegendKey) { lastLegendKey = legendKey; drawLegend(); }   // the target moves with the age
    paintOverlay();
    updateDevices();
    renderPanels();
}
function connect() {
  new EventSource("/api/stream").onmessage = (m) => { const e = JSON.parse(m.data); if (e.kind === "state") feed(e.data); };
}
export const section = () => sel;
if (!LAB) setInterval(() => {
  const ok = Date.now() - lastStateAt < 3000;
  $("simLive").className = "live " + (ok ? "ok" : "bad");
  $("simTxt").textContent = ok ? (S && S.paused ? "المحاكاة متوقفة" : "المحاكاة تعمل") : "لا اتصال بالمحاكاة";
}, 1000);

// ---------- panels ----------
function clock(sec) {
  const m = Math.floor(sec / 60), h = Math.floor(m / 60);
  return `${String(h).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;
}
function buildSectors() {
  $("sectors").innerHTML = S.sectors.map((sec, s) => `
    <button type="button" class="sector" data-s="${s + 1}" aria-label="القسم ${s + 1}">
      <div class="head"><h3>القسم ${s + 1}</h3><span class="pill" id="sp${s}">—</span></div>
      <div class="now"><div><b class="num big" id="st${s}">—</b><small id="sd${s}"></small></div>
        <canvas id="mini${s}" width="400" height="240"></canvas></div>
      <div class="vals" id="sv${s}"></div>
    </button>`).join("");
  $("sectors").addEventListener("click", (e) => {
    const b = e.target.closest(".sector");
    if (!b) return;
    sel = +b.dataset.s;
    renderPanels();
    const camOn = [...$("cams").children].find((x) => x.classList.contains("on"));
    if (camOn && camOn.dataset.cam !== "overview") goCamera(camOn.dataset.cam);
  });
}
function drawMini(s) {
  const c = $("mini" + s), g = c.getContext("2d"), w = c.width, h = c.height;
  const sl = SL(), sx = w / sl, sy = h / 12, x0 = Math.round(sl * s);
  const X = (x) => w - (x - x0) * sx, Y = (y) => h - y * sy;        // west on the right, north at the top
  g.fillStyle = "#e7dcc2"; g.fillRect(0, 0, w, h);
  if (layer !== "none") {
    const L = scales()[layer], f = S.fields[layer];
    g.globalAlpha = 0.55;
    for (let j = 0; j < 12; j++) for (let i = x0; i < x0 + sl; i++) {
      g.fillStyle = `rgb(${colorAt(L, f[j][i]).join(",")})`;
      g.fillRect(X(i + 1), Y(j + 1), sx + 0.5, sy + 0.5);
    }
    g.globalAlpha = 1;
  }
  const open = S.sectors[s].devices.actual.curtain / 100;
  g.fillStyle = `rgba(42,120,214,${0.25 + open * 0.7})`;
  g.fillRect(6, 0, w - 12, 4 + open * 10); g.fillRect(6, h - 4 - open * 10, w - 12, 4 + open * 10);
  if (S.wet_spot.on && S.wet_spot.xy[0] >= x0 && S.wet_spot.xy[0] < x0 + sl) {
    g.fillStyle = "rgba(91,58,18,.45)"; g.beginPath();
    g.arc(X(S.wet_spot.xy[0]), Y(S.wet_spot.xy[1]), S.wet_spot.size / 2 * sx, 0, 7); g.fill();
  }
  const [hx, hy] = S.sectors[s].heater_xy, lvl = S.sectors[s].devices.actual.heater / LV();
  if (lvl > 0.05) { g.fillStyle = `rgba(235,104,52,${0.15 + 0.25 * lvl})`; g.beginPath(); g.arc(X(hx), Y(hy), 2.2 * sx, 0, 7); g.fill(); }
  g.fillStyle = "#2b2b2b"; g.beginPath(); g.arc(X(hx), Y(hy), 0.45 * sx, 0, 7); g.fill();
  g.fillStyle = "#f2c230"; g.strokeStyle = "#b8860b"; g.lineWidth = 0.8;
  for (let i = 0; i < S.chicks.x.length; i++) {
    if (S.chicks.sector[i] !== s + 1) continue;
    g.beginPath(); g.arc(X(S.chicks.x[i]), Y(S.chicks.y[i]), 3.2, 0, 7); g.fill(); g.stroke();
  }
  const n = S.sectors[s].sensors[0];
  g.fillStyle = "#0e5a2a"; g.fillRect(X(n.x) - 5, Y(n.y) - 5, 10, 10);
}
function renderPanels() {
  $("clock").textContent = clock(S.t);
  $("speedTxt").textContent = S.paused ? "متوقفة" : S.speed === 1 ? "" : `×${S.speed}`;
  const o = S.outside;
  $("outside").innerHTML = `<span class="num">${fmt(o.temp_c, 0)}°</span> · <span class="num">${fmt(o.rh, 0)}%</span> · ريح ${fmt(o.wind_ms * 3.6, 0)} كم/س من ${o.wind_from === "south" ? "الجنوب" : "الشمال"}`;
  $("age").textContent = daysAr(S.age_days);
  if ($("ageRules") && shownFor !== S.age_days) { shownFor = S.age_days; showAgeRules(); }
  document.querySelectorAll(".selNum").forEach((x) => (x.textContent = sel));
  const t = S.target_temp;
  S.sectors.forEach((sec, s) => {
    const b = sec.behaviour || { state: "unknown" }, r = sec.reading, a = sec.devices;
    const card = document.querySelector(`.sector[data-s="${s + 1}"]`);
    card.classList.toggle("sel", s + 1 === sel);
    const p = $("sp" + s); p.className = "pill st-" + b.state; p.textContent = STATE_AR[b.state] || "—";
    const dt = r.temp === null ? null : r.temp - t;
    const faults = Object.entries(a.faults).map(([d, m]) => `${DEV_AR[d]} ${m === "stuck" ? "عالقة" : m === "dead" ? "معطّلة" : "لا ترد"}`).join("، ");
    $("st" + s).textContent = fmt(r.temp) + "°";
    $("sd" + s).innerHTML = dt === null ? "" : Math.abs(dt) < 0.05 ? "على الحرارة المطلوبة"
      : `${dt > 0 ? "أعلى" : "أقل"} من المطلوب <span class="num">${fmt(Math.abs(dt))}°</span>`;
    $("sv" + s).innerHTML = `
      <div><span>الأمونيا</span> <b class="num">${fmt(r.nh3)}</b></div>
      <div><span>الرطوبة</span> <b class="num">${fmt(r.rh, 0)}%</b></div>
      <div><span>النوافذ</span> <b class="num">${Math.round(a.actual.curtain)}%</b></div>
      <div><span>الدفاية</span> <b>${lvlAr(a.target.heater)}</b> <small class="num">${a.target.heater ? "من " + LV() : ""}</small></div>
      ${a.target.mist ? `<div><span>الرذاذ</span> <b><span class="num">${a.target.mist}</span> ث</b></div>` : ""}
      ${a.target.alarm ? '<div><span>الإنذار</span> <b>يعمل</b></div>' : ""}
      ${sec.node && !sec.node.online ? '<div class="dev-bad" style="grid-column:1/-1">الجهاز بلا كهرباء</div>' : sec.node && sec.node.mode === "fallback" ? '<div class="dev-bad" style="grid-column:1/-1">وضع احتياطي: لا بوابة</div>' : ""}
      ${sec.tank && sec.tank.factor < 0.95 ? `<div class="dev-bad" style="grid-column:1/-1">تشرب الصيصان ${Math.round(sec.tank.factor * 100)}% من المعدل الطبيعي</div>` : ""}
      ${r.ok ? "" : '<div class="dev-bad" style="grid-column:1/-1">عطل حساس</div>'}
      ${faults ? `<div class="dev-bad" style="grid-column:1/-1">${faults}</div>` : ""}`;
    drawMini(s);
  });
  renderLog();
}
// ---------- the log: what changed in the house, one line each (reasons, refusals, approvals: the dashboard) ----------
const LOG_N = 6;
const JOB_AR = { fix_leak: "إصلاح التسريب", replace_litter: "تبديل الفرشة الرطبة", check: "تفقّد", isolate: "عزل القسم",
  spread: "توزيع الصيصان", fix_drip: "إصلاح التنقيط", fix_device: "إصلاح جهاز", fix_sensor: "فحص الحساسات", refill: "تعبئة الخزان" };
const SCEN_AR = { normal: "طبيعي", cold_night: "ليلة باردة", humid: "رطوبة عالية", wet_spot: "بقعة ماء", draft: "تيار هواء", heat: "حر" };
const WORKER_AR = [                     // worker.py notes: the finished jobs only ("got task", "on task" stay out)
  [/found a dripping/, "أصلح مشرباً يقطر"],
  [/water line flushed|unblocked|blocked/, "أصلح خط الماء"],
  [/drinkers and .*checked|drinker line checked/, "فحص المشارب: لا تسريب"],
  [/removed the wet litter/, "بدّل الفرشة الرطبة"],
  [/the litter here is dry/, "فحص الفرشة: جافة"],
  [/refilled the/, "عبّأ خزان الماء"],
  [/walked through the house and spread/, "وزّع الصيصان في العنبر"],
  [/sensors checked/, "فحص الحساسات: سليمة"],
  [/worker: sensor /, "أصلح حساساً"],
  [/equipment checked/, "فحص الأجهزة: كلها تعمل"],
  [/had no power/, "أعاد كهرباء الجهاز"],
  [/separated se/, "عزل القسم بغطاء"],
  [/; fixed it$/, "أصلح جهازاً عالقاً"],
  [/worker checked:/, "تفقّد القسم"],
];
/** One event of the house → { section, text, who } or null when it isn't worth a line. */
function logLine(e) {
  const t = String(e.text || ""), section = Number(e.section) || Number((t.match(/^S(\d)/) || [])[1]) || null;
  const line = (text, who) => ({ section, text, who });
  if (e.say) return line(e.say, e.who);                                   // the visitor's own house (lab/node.js)
  let m;
  if (e.kind === "local" && /: ≥ [\d.]+ °C$/.test(t)) return null;      // part of the "hot" line
  if (e.kind === "cmd" || (e.kind === "local" && e.device))
    return line(`${DEV_AR[e.device] || e.device} ← ${valAr(e.device, e.value)}`, String(e.id || "").startsWith("manual-") ? "manual" : "auto");
  if (e.kind === "worker") { const r = WORKER_AR.find(([re]) => re.test(t)); return r ? line(r[1], "worker") : null; }
  if (e.kind === "hot") return / ≥ .*°C: /.test(t) && !/released/.test(t) ? line("حر شديد: فُتحت النوافذ وعمل الإنذار", "auto") : null;
  if (e.kind === "fallback") return /^no gateway/.test(t) ? line("البوابة لا ترد: الجهاز يعمل وحده", "auto") : line("عادت البوابة", "auto");
  if (e.kind === "scenario") return (m = t.match(/^(\w+): outside/)) ? line(`سيناريو: ${SCEN_AR[m[1]] || m[1]}`, "manual") : null;
  if (e.kind === "refill") return /\(worker\)/.test(t) ? null : line("تعبئة خزان الماء", "manual");
  if (e.kind === "offline") return line("انقطعت كهرباء الجهاز", "manual");
  if (e.kind === "online") return line("عادت كهرباء الجهاز", "");
  if (e.kind === "fault") {
    if (/^every fault cleared/.test(t)) return line("إصلاح كل الأعطال", "manual");
    if (/ drifts /.test(t)) return line("انحراف حساس الحرارة", "manual");
    if (!(m = t.match(/^S\d (\S+): (\w+)/)) || m[2] === "cleared") return null;      // a repair: the worker's own note says it
    return line(DEV_AR[m[1]] ? `عطل: ${DEV_AR[m[1]]} عالقة` : "عطل حساس", "manual");
  }
  if (e.kind === "control") {
    if ((m = t.match(/birds drink ×([\d.]+)/))) return +m[1] < 1 ? line("انخفض شرب الماء", "manual") : null;
    if ((m = t.match(/inside air set to ([\d.]+) (°C|% RH|ppm NH3|ppm CO2)/)))
      return line({ "°C": `حر مفاجئ ${m[1]}°`, "% RH": `رطوبة ${m[1]}%`, "ppm NH3": `أمونيا ${m[1]} ppm`, "ppm CO2": `CO₂ ${m[1]} ppm` }[m[2]], "manual");
    if ((m = t.match(/^flock: (\d+) birds/))) return line(`عدد الصيصان ← ${m[1]}`, "manual");
  }
  return null;
}
const WHO_AR = { agent: "الوكيل", auto: "تلقائي", manual: "يدوي", worker: "العامل" };
let logRows = [], logSeen = new Set(), logT = -1, logHtml = null;
const lastSet = {};                     // the last value of each device: the same order again is not news
function renderLog() {
  const ev = S.events || [], newest = ev.length ? ev[ev.length - 1].t : -1;
  if (newest < logT) { logRows = []; logSeen = new Set(); for (const k in lastSet) delete lastSet[k]; }   // the house started again
  logT = newest;
  for (const e of ev) {                 // the house sends its last 30 events: keep the lines already shown
    const key = `${e.t}|${e.kind}|${e.text}|${e.n ?? ""}`;
    if (logSeen.has(key)) continue;
    logSeen.add(key);
    const l = logLine(e);
    if (!l) continue;
    if (e.device) { const k = `${l.section}/${e.device}`; if (lastSet[k] === l.text) continue; lastSet[k] = l.text; }
    const p = logRows[logRows.length - 1];
    if (p && p.text === l.text && p.section === l.section && p.who === l.who) logRows.pop();     // pressed again: one line
    logRows.push({ ...l, t: e.t });
  }
  logRows = logRows.slice(-LOG_N);
  const html = logRows.slice().reverse().map((l) =>
    `<li><span class="num t">${clock(l.t)}</span><span class="sec">${l.section ? "القسم " + l.section : "العنبر"}</span><b>${l.text}</b>` +
    (l.who ? `<span class="who ${l.who}">${WHO_AR[l.who]}</span>` : "") + `</li>`).join("") || `<li class="none">لا جديد بعد</li>`;
  if (html !== logHtml) $("log").innerHTML = logHtml = html;
}
// ---------- what is shown ----------
$("layers").addEventListener("click", (e) => {
  const b = e.target.closest("[data-layer]");
  if (!b) return;
  layer = b.dataset.layer;
  for (const x of $("layers").children) x.classList.toggle("on", x === b);
  paintOverlay(); drawLegend();
  if (S) S.sectors.forEach((_, s) => drawMini(s));
});
$("showRoof").addEventListener("change", (e) => setRoof(e.target.checked));
$("showAir").addEventListener("change", updateDevices);
if (!LAB) connect();
drawLegend();

// Link to the FlockGuard dashboard (server.py --dashboard-port): same host, its own port.
if (!LAB) fetch("/api/info").then(r => r.ok ? r.json() : null).then(info => {
  if (!info || !info.dashboard_port) return;
  const a = document.getElementById("dashLink");
  const farm = info.dashboard_farm ? `?farm=${encodeURIComponent(info.dashboard_farm)}` : "";
  a.href = `${location.protocol}//${location.hostname}:${info.dashboard_port}/${farm}`;
  a.hidden = false;
  if ($("logLink")) { $("logLink").href = a.href.replace(/#.*$/, "") + "#log"; $("logLink").hidden = false; }
}).catch(() => {});

// ---------- the gateway: is it there, and a short label over each device it moves ----------
// The assistant, its decisions and the approvals are on the dashboard only; this page is the simulated house.
function valAr(device, value) {
  let v = value;
  try { v = JSON.parse(v); } catch { /* plain text */ }
  if (device === "heater") return Number(v) ? `المستوى ${Math.round(Number(v))}` : "إطفاء";
  if (device === "alarm") return Number(v) ? "تشغيل" : "إطفاء";
  if (device === "curtain" || device === "fan") return `${v}%`;
  if (device === "mist") return `${v} ث`;
  if (device === "set_target_temp") return `${v}°`;
  return typeof v === "string" ? v : JSON.stringify(v);
}
function devicePos3(device, section) {
  const s = Math.max(0, (Number(section) || 1) - 1), cx = SL() * s + SL() / 2;
  if (device === "curtain") return W3(cx, 0.1, 3.0);
  if (device === "heater" && house.heaters[s]) return house.heaters[s].getWorldPosition(new THREE.Vector3()).add(new THREE.Vector3(0, 1.6, 0));
  if (device === "fan") { const f = fanObjs.find((o) => o.sector === s + 1); if (f) return f.g.position.clone().add(new THREE.Vector3(0, 1.0, 0)); }
  if (device === "mist") return W3(cx, 6, 3.2);
  if (device === "alarm" && S) { const n = S.sectors[s].sensors[0]; return W3(n.x, n.y, 1.6); }
  return worker3.position.clone().add(new THREE.Vector3(0, 2.3, 0));
}
const agentBox = $("agentTags");
const bubbles3 = [];
let seenAct3 = 0, firstAct3 = true;
async function pollGateway3() {
  try {
    const ra = await fetch("/gw/actions");
    if (!ra.ok) throw new Error("gateway");
    const acts = await ra.json();
    $("agentLive").className = "live ok"; $("agentTxt").textContent = "البوابة متصلة";
    for (const a of acts.slice().sort((x, y) => x.id - y.id)) {
      if (a.id <= seenAct3) continue;
      seenAct3 = a.id;
      if (firstAct3 || a.status !== "done" || !["curtain", "heater", "fan", "mist", "alarm"].includes(a.device)) continue;      // only what really moved
      const el = document.createElement("div");
      el.className = "tag agent";
      el.textContent = `${DEV_AR[a.device]} ← ${valAr(a.device, a.value)}`;
      agentBox.appendChild(el);
      bubbles3.push({ el, pos: devicePos3(a.device, a.section), until: performance.now() + 12000 });
    }
    firstAct3 = false;
  } catch {
    $("agentLive").className = "live bad"; $("agentTxt").textContent = "البوابة متوقفة";
  }
}
if (!LAB) { setInterval(pollGateway3, 3000); pollGateway3(); }
// the worker: walks to the sector of the latest worker event
const workerModel = makeWorker();
const worker3 = workerModel.group;
worker3.position.copy(W3(HL + 4.5, 6.5, 0));    // outside the east door
scene.add(worker3);
hoverable(worker3, () => ["العامل", workerSaid && performance.now() < workerUntil ? workerSaid : "جاهز للمهام"]);
const workerTag = document.createElement("div"); workerTag.className = "tag worker"; workerTag.textContent = "العامل"; agentBox.appendChild(workerTag);
let workerGoal3 = worker3.position.clone(), lastWorkerT = -1, workerSaid = "", workerUntil = 0;

// a slow camera tour for the video
const TOUR3 = () => {
  const far = [HC().add(new THREE.Vector3(6, 22, -28)), HC()];
  const legs = [far, [HC().add(new THREE.Vector3(-55, 20, 34)), HC()], [W3(-6, 18, 9), W3(HL / 4, 6, 0)]];
  for (let s = 0; s < NS(); s++) { const cx = SL() * s + SL() / 2; legs.push([W3(cx - 6, 10.8, 2.2), W3(cx, 4.5, 0.3)]); }
  legs.push([W3(HL - 6.5, 9.5, 1.8), W3(HL, 6.5, 1.1)], [W3(HL + 15, -10, 9), W3(HL / 2, 6, 0)], [HC().add(new THREE.Vector3(45, 30, 70)), HC()], far);
  return legs;
};
let tour3 = null;
if ($("tourBtn")) $("tourBtn").addEventListener("click", () => { tour3 = tour3 ? null : { i: 0, legs: TOUR3() }; if (tour3) nextLeg3(); });
function nextLeg3() {
  if (!tour3 || tour3.i >= tour3.legs.length) { tour3 = null; return; }
  const [p, l] = tour3.legs[tour3.i++];
  camAnim = { t: 0, p0: camera.position.clone(), l0: controls.target.clone(), p1: p, l1: l, slow: true };
}

function updateAgent3d(dt) {
  const now = performance.now();
  // the worker
  if (S && S.events) {
    const w = S.events.filter((e) => e.kind === "worker" || e.kind === "worker_note").pop();
    if (w && w.t !== lastWorkerT) {
      lastWorkerT = w.t;
      const s = Math.max(1, Math.min(NS(), Number(w.section) || Number((String(w.text).match(/S(\d)/) || [])[1]) || 1));
      workerGoal3 = W3(SL() * (s - 1) + SL() / 2, 10.5, 0);
      const txt = String(w.text || ""), job = (txt.match(/task #\w+: (\w+)/) || [])[1];
      workerSaid = /: already on it$/.test(txt) ? "يعمل على هذه المهمة" : / got task /.test(txt) ? `مهمة جديدة: ${JOB_AR[job] || job || ""}` : / on task /.test(txt) ? `يعمل على: ${JOB_AR[job] || job || ""}` :
        /replaced|fixed|cleaned|checked|done/.test(txt) ? "أنهى المهمة ✓" : txt.replace(/^S\d:?\s*/, "").slice(0, 60);
      workerUntil = now + 10000;
    }
  }
  const to = workerGoal3.clone().sub(worker3.position).setY(0), d = to.length();
  const walking = d > 0.05;
  if (walking) { to.normalize(); worker3.position.addScaledVector(to, Math.min(d, dt * 1.6)); worker3.rotation.y = Math.atan2(-to.z, to.x); }
  worker3.position.y = house.floorY;
  workerModel.update(dt, walking);
  const w = stage.clientWidth, h = stage.clientHeight;
  const place3 = (el, pos) => {
    const v = pos.clone().project(camera);
    const ok = v.z < 1 && Math.abs(v.x) < 1.1 && Math.abs(v.y) < 1.1;
    el.style.display = ok ? "" : "none";
    if (ok) { el.style.left = ((v.x + 1) / 2) * w + "px"; el.style.top = ((1 - v.y) / 2) * h + "px"; }
  };
  workerTag.textContent = now < workerUntil ? "العامل: " + workerSaid : "العامل";
  agentBox.hidden = !$("showLabels").checked;         // «اللافتات» covers every label: the worker's and the devices' too
  worker3.visible = $("showWorker").checked;          // hidden, he still does his jobs
  if (worker3.visible) place3(workerTag, worker3.position.clone().add(new THREE.Vector3(0, 1.9, 0)));
  else workerTag.style.display = "none";
  for (let i = bubbles3.length - 1; i >= 0; i--) {
    const b = bubbles3[i];
    if (now > b.until) { b.el.remove(); bubbles3.splice(i, 1); continue; }
    place3(b.el, b.pos);
  }
  if (tour3 && !camAnim) nextLeg3();
}

watchBidi();   // numbers with units and English names keep their order inside Arabic lines
