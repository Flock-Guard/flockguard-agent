// FlockGuard 3D twin viewer: the Blender house (house.glb) with live simulated air,
// moving chicks, the sector nodes, and the AI agent's decisions from the gateway.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { buildEnvironment } from "./env.js";
import { watchBidi } from "./bidi.js";
import { makeStove, makeTank, makeExhaustFan, makeMistLine, makeNode, makeWorker, makeDoor,
         chickGeometry, birdGeometry, birdLength, feederGeometry, drinkerGeometry } from "./items.js";

const $ = (id) => document.getElementById(id);
const fmt = (v, dp = 1) => (v === null || v === undefined ? "—" : Number(v).toFixed(dp));
const STATE_AR = { cold: "تشعر بالبرد · متكتلة", normal: "طبيعية", hot: "حر · متباعدة", draft: "تيار هواء", unknown: "—" };
const DEV_AR = { curtain: "النوافذ", heater: "الدفاية", alarm: "الإنذار", fan: "المراوح", mist: "الرذاذ",
                 worker_task: "مهمة للعامل", notify_vet: "إبلاغ البيطري", feed_schedule: "مواعيد العلف",
                 isolate_section: "عزل القطاع", set_limits: "تغيير الحدود" };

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

// ---------- flock age: counted from the chicks' arrival by the gateway; the slider only previews an age's rules ----------
const daysAr = (n) => `${n} ${+n === 1 ? "يوم" : +n === 2 ? "يومين" : n <= 10 ? "أيام" : "يوماً"}`;
let ageWanted = null, ageRulesFor = null;          // ageWanted: picked on the slider, not applied yet
function syncAgeUi() {
  const r = $("ageIn");
  if (ageWanted !== null && S && S.age_days === ageWanted) ageWanted = null;   // applied
  r.value = ageWanted !== null ? ageWanted : (S ? S.age_days : r.value);
  $("ageOut").textContent = daysAr(r.value);
  if (ageRulesFor !== +r.value) loadAgeRules(+r.value);
}
async function loadAgeRules(age) {
  ageRulesFor = age;
  let g = null;
  try { const res = await fetch(`/gw/guidance?age=${age}`); if (res.ok) g = await res.json(); } catch { /* gateway starting */ }
  if (ageRulesFor !== age) return;
  if (!g) { $("ageRules").innerHTML = `<p class="sub">تظهر قواعد العمر عندما تكون البوابة تعمل.</p>`; ageRulesFor = null; return; }
  const L = g.levels_c, rh = g.rh_acceptable_pct_for_age, w = g.expected_water_ml_per_bird_day;
  const rhTxt = rh[0] != null && rh[1] != null ? `${rh[0]}–${rh[1]}%` : rh[0] != null ? `فوق ${rh[0]}%` : rh[1] != null ? `تحت ${rh[1]}%` : `المثالي ${g.rh_ideal_pct[0]}–${g.rh_ideal_pct[1]}%`;
  const now = S && S.age_days === age;
  $("ageRules").innerHTML = `
    <div class="age-head"><b>شروط عمر ${daysAr(age)}</b><span class="sub">${now ? "العمر الحالي" : "معاينة فقط"} · Aviagen 2025</span></div>
    <dl>
      <dt>وزن الطير</dt><dd class="num">${g.body_weight_g} غ</dd>
      <dt>الحرارة المستهدفة</dt><dd class="num">${g.handbook_target_temp_c} °م</dd>
      <dt>طبيعي</dt><dd class="num">${L.cold_below}–${L.warm_above} °م</dd>
      <dt>بارد</dt><dd class="num">تحت ${L.cold_below} °م</dd>
      <dt>حار · حرج</dt><dd class="num">من ${L.hot_from} · من ${L.critical_from} °م</dd>
      <dt>الرطوبة المقبولة</dt><dd>${rhTxt}</dd>
      <dt>الأمونيا · CO₂</dt><dd class="num">أقل من ${g.nh3_max_ppm} ppm · أقل من ${g.co2_max_ppm} ppm</dd>
      <dt>ماء الشرب</dt><dd class="num">${w.low}–${w.high} مل/طير/يوم</dd>
    </dl>
    <ul class="age-rule-list">
      <li>تعمل الدفاية تحت ${g.handbook_target_temp_c} °م وتنطفئ فوقها، ويُقدَّم أخف مستوى يحافظ على الحرارة.</li>
      <li>يُمنع تخفيض الدفاية إذا كانت الحرارة تحت ${L.cold_below} °م.</li>
      <li>يُسمح بالرذاذ فقط تحت ${g.mist_allowed_below_rh}% رطوبة، وليس تحت الحرارة المستهدفة.</li>
      <li>النوافذ هي التهوية الوحيدة: تنفتح للحر والأمونيا والـ CO₂، وتُغلق للحفاظ على الدفء.</li>
      <li>من 35 °م: تفتح العقدة النوافذ كلها، وتطفئ الدفاية، وتشغّل الإنذار من تلقاء نفسها.</li>
      <li>يحتاج تغيير الحرارة المستهدفة إلى موافقة المالك (C).</li>
    </ul>`;
}
$("ageIn").addEventListener("input", () => { ageWanted = +$("ageIn").value; syncAgeUi(); });
let agePreviewTimer = 0;                           // the preview goes back to the real age after 30 s untouched
$("ageIn").addEventListener("change", () => {
  clearTimeout(agePreviewTimer);
  agePreviewTimer = setTimeout(() => { ageWanted = null; syncAgeUi(); }, 30000);
});

// ---------- sidebar tabs, full screen, hint ----------
$("sideTabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-pane]");
  if (!b) return;
  for (const x of $("sideTabs").children) { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b); }
  for (const c of document.querySelectorAll(".col-side .card[data-pane]")) c.hidden = c.dataset.pane !== b.dataset.pane;
});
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

// ---------- floor overlay (temperature, ammonia, humidity, air) ----------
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
    air: { unit: "م/ث", dom: [0, 1.2], stops: ["#f7fafd", "#6fa8dc", "#123f7a"], label: "سرعة الهواء عند الصيصان" },
    litter: { unit: "(1 = مبتلّة)", dom: [0, 1], stops: ["#f4efe6", "#b08a52", "#3b2a14"], label: "بلل الفرشة" },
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
    parts.push(`<span>${L.label} <span class="num">${fmt(L.dom[0], 0)}</span><span class="bar" style="background:${grad}"></span><span class="num">${fmt(L.dom[1], 0)} ${L.unit}</span></span>`);
  }
  parts.push(`<span><span class="dot"></span>${(birdAgeShown ?? 7) < 14 ? "صوص" : "فروج"} (كل طير ≈ ${S ? S.birds_per_agent : 4} طيور)</span>`);
  parts.push('<span><span style="display:inline-block;width:16px;height:3px;background:#2a78d6;vertical-align:middle;margin-inline-end:4px"></span>هواء داخل من النوافذ</span>');
  parts.push('<span><span style="display:inline-block;width:10px;height:10px;background:#0e5a2a;border-radius:2px;vertical-align:middle;margin-inline-end:4px"></span>عقدة ESP32</span>');
  $("legend").innerHTML = parts.join("");
}

// ---------- chicks ----------
// the birds' shape and colour follow the flock age (yellow chicks → white broilers), set in «المحاكاة»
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
  hoverable(chicks, (id) => [`${birdAgeShown < 14 ? "صوص" : "فروج"} · القطاع ${S ? S.chicks.sector[id] : "?"}`, `كل طير = ${S ? S.birds_per_agent : 1} طيور · عمر ${birdAgeShown} أيام`]);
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
      return [`نافذة · القطاع ${s + 1} · ${w.wall === "N" ? "الجدار الشمالي" : "الجدار الجنوبي"}`,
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
      return [`مشرب حلمة مع كأس · القطاع ${s}`, t ? `من خزان ${s}${t.factor < 0.95 ? ` · الخط مسدود جزئياً (${Math.round(t.factor * 100)}%)` : ""}` : ""];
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
      return [`مدفأة فحم · القطاع ${i + 1}`, d ? (d.target.heater ? `تعمل · ${lvlAr(d.target.heater)} من ${LV()}` : "مطفأة") : ""];
    });
  });
  for (let k = 1; k < NS(); k++) {                    // sector boundaries: a dashed white line
    for (let y = 0.4; y < 11.6; y += 0.8) {
      const d = new THREE.Mesh(new THREE.PlaneGeometry(0.12, 0.45), new THREE.MeshBasicMaterial({ color: "#ffffff", transparent: true, opacity: 0.85 }));
      d.rotation.x = -Math.PI / 2; d.position.copy(W3(SL() * k, y, fy + 0.025)); scene.add(d);
    }
  }
  for (let k = 0; k < NS(); k++) {
    const t = floorText(`القطاع ${k + 1}`);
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
    hoverable(fan.group, () => [`مروحة شفط · القطاع ${f.sector}`, S ? `${Math.round(S.sectors[f.sector - 1].devices.actual.fan || 0)}%` : ""]);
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
      return [`خط رذاذ · القطاع ${m.sector}`, on && on.on ? `يعمل · باقي ${on.left_s} ث` : "متوقف"];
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
      return [`خزان ماء · القطاع ${s + 1}`, k ? `${Math.round(k.level_l)} من ${k.capacity_l} ل (${Math.round((100 * k.level_l) / k.capacity_l)}%)` +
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
      return [`عقدة ESP32 · القطاع ${s + 1} · ${st}`, `${fmt(r.temp)}° · ${fmt(r.rh, 0)}% · CO₂ ${fmt(r.co2, 0)} · NH₃ ${fmt(r.nh3, 0)}` +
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
    tags.push({ el: a, pos: () => W3(SL() * s + SL() / 2, 6, 3.9), text: () => `القطاع ${s + 1} · ${STATE_AR[sec_b(s).state] || "—"}`, cls: () => "tag st-" + sec_b(s).state });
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
  if (nd && !nd.online) return `ESP32 #${s + 1} · بلا كهرباء`;
  if (nd && nd.mode === "fallback") return `ESP32 #${s + 1} · احتياطي · ${r.temp === null ? "—" : fmt(r.temp) + "°"}`;
  return `ESP32 #${s + 1} · ${r.temp === null ? "لا قراءة" : fmt(r.temp) + "°"} · NH₃ ${fmt(r.nh3, 0)}`;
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
  else if (name === "farm") { pos = new THREE.Vector3(-95, 38, 85); look = new THREE.Vector3(20, 0, 0); }
  else if (name === "inside") { pos = W3(Math.max(1.2, cx - 4), 10.8, 2.2); look = W3(cx + 1.5, 4.5, 0.3); }
  else if (name === "stove") { const hx = S ? S.sectors[s].heater_xy : [cx - 2.25, 6]; pos = W3(hx[0] + 2.6, hx[1] - 2.2, 1.6); look = W3(hx[0], hx[1], 0.7); }
  else if (name === "door") { pos = W3(HL - 6.5, 9.5, 1.8); look = W3(HL, 6.5, 1.1); }
  else if (name === "tank") { const tx = SL() * s + 2.0; pos = W3(tx + 3.2, 16.6, 2.6); look = W3(tx, 13.0, 1.5); }
  else if (name === "node") { const n = S ? S.sectors[s].sensors[0] : { x: cx + 3.3, y: 3.84 }; pos = W3(n.x - 1.6, n.y + 2.4, 1.5); look = W3(n.x, n.y, 0.75); }
  else { pos = W3(cx, 6.5, 1.6); look = W3(cx - 2, 12, 2.5); }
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
function connect() {
  const es = new EventSource("/api/stream");
  es.onmessage = (m) => {
    const e = JSON.parse(m.data);
    if (e.kind !== "state") return;
    const first = !S;
    S = e.data;
    lastStateAt = Date.now();
    ensureChicks(S.chicks.x.length);
    for (let i = 0; i < chicks.count; i++) { tgt[2 * i] = S.chicks.x[i]; tgt[2 * i + 1] = S.chicks.y[i]; }
    if (first) { buildTags(); buildSectors(); }
    const legendKey = `${S.target_temp}|${S.age_days}`;
    if (first || legendKey !== lastLegendKey) { lastLegendKey = legendKey; drawLegend(); }   // the target moves with the age
    paintOverlay();
    updateDevices();
    renderPanels();
  };
}
setInterval(() => {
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
    <button type="button" class="sector" data-s="${s + 1}" aria-label="القطاع ${s + 1}">
      <div class="head"><h3>القطاع ${s + 1}</h3><span class="pill" id="sp${s}">—</span></div>
      <canvas id="mini${s}" width="400" height="240"></canvas>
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
  $("speedTxt").textContent = S.paused ? "متوقفة" : `×${S.speed}`;
  const o = S.outside;
  $("outside").textContent = `${fmt(o.temp_c, 0)}° · ${fmt(o.rh, 0)}% · ${fmt(o.wind_ms * 3.6, 0)} كم/س ${o.wind_from === "south" ? "جنوبية" : "شمالية"}`;
  $("age").textContent = S.age_days;
  syncAgeUi();
  if (S.birds != null) {
    const per = S.birds_per_agent || 1, cnt = new Array(NS()).fill(0);
    for (const v of S.chicks.sector) cnt[v - 1] += per;
    $("birdsTxt").textContent = `${S.birds} صوص في العنبر (كل نقطة = ${per}) · ` +
      cnt.map((c, i) => `ق${i + 1}: ${Math.round(c)}`).join(" · ") + " · تتحرك بين القطاعات بحرية";
    if (document.activeElement !== $("birdsIn") && !birdsDirty) $("birdsIn").value = S.birds;
  }
  document.querySelectorAll(".selNum").forEach((x) => (x.textContent = sel));
  for (const b of $("speeds").querySelectorAll("[data-speed]")) b.classList.toggle("on", +b.dataset.speed === S.speed);
  $("pause").textContent = S.paused ? "استئناف" : "إيقاف";
  const t = S.target_temp;
  S.sectors.forEach((sec, s) => {
    const b = sec.behaviour || { state: "unknown" }, r = sec.reading, a = sec.devices;
    const card = document.querySelector(`.sector[data-s="${s + 1}"]`);
    card.classList.toggle("sel", s + 1 === sel);
    const p = $("sp" + s); p.className = "pill st-" + b.state; p.textContent = STATE_AR[b.state] || "—";
    const dt = r.temp === null ? null : r.temp - t;
    const faults = Object.entries(a.faults).map(([d, m]) => `${DEV_AR[d]} ${m === "stuck" ? "عالقة" : "لا ترد"}`).join("، ");
    $("sv" + s).innerHTML = `
      <div><span>الحرارة</span> <b class="num">${fmt(r.temp)}°</b> <small class="num">${dt === null ? "" : (dt >= 0 ? "+" : "") + fmt(dt)}</small></div>
      <div><span>الأمونيا</span> <b class="num">${fmt(r.nh3)}</b></div>
      <div><span>الرطوبة</span> <b class="num">${fmt(r.rh, 0)}%</b></div>
      <div><span>CO₂</span> <b class="num">${fmt(r.co2, 0)}</b></div>
      <div><span>النوافذ</span> <b class="num">${Math.round(a.actual.curtain)}%</b></div>
      <div><span>الدفاية</span> <b>${lvlAr(a.target.heater)}</b> <small class="num">${a.target.heater ? "من " + LV() : ""}</small></div>
      ${S.fans && S.fans.length ? `<div><span>المراوح</span> <b class="num">${Math.round(a.actual.fan || 0)}%</b></div>` : ""}
      ${S.mist && S.mist.length ? `<div><span>الرذاذ</span> <b>${a.target.mist ? `<span class="num">${a.target.mist}</span> ث` : "متوقف"}</b></div>` : ""}
      ${sec.tank ? `<div><span>الخزان</span> <b class="num">${fmt(sec.tank.level_l, 0)} ل</b> <small class="num">${Math.round(100 * sec.tank.level_l / sec.tank.capacity_l)}%</small></div>` : ""}
      ${a.target.alarm ? '<div><span>الإنذار</span> <b>يعمل</b></div>' : ""}
      ${sec.node && !sec.node.online ? '<div class="dev-bad" style="grid-column:1/-1">العقدة بلا كهرباء</div>' : sec.node && sec.node.mode === "fallback" ? '<div class="dev-bad" style="grid-column:1/-1">وضع احتياطي: لا بوابة</div>' : ""}
      ${sec.tank && sec.tank.factor < 0.95 ? `<div class="dev-bad" style="grid-column:1/-1">تشرب الصيصان ${Math.round(sec.tank.factor * 100)}% من المعدل الطبيعي</div>` : ""}
      ${r.ok ? "" : '<div class="dev-bad" style="grid-column:1/-1">عطل حساس</div>'}
      ${faults ? `<div class="dev-bad" style="grid-column:1/-1">${faults}</div>` : ""}`;
    drawMini(s);
  });
  renderBehaviour();
  renderLog();
  const nd = S.sectors[sel - 1].node;
  $("powerBtn").textContent = nd && !nd.online ? "إعادة كهرباء العقدة" : "انقطاع كهرباء العقدة";
  const win = S.sectors[sel - 1].devices.target.curtain;
  if (document.activeElement !== $("win")) { $("win").value = win; $("winOut").textContent = win + "%"; }
}
function renderBehaviour() {
  const b = S.sectors[sel - 1].behaviour || { state: "unknown", probs: {} };
  const pill = $("behPill"); pill.className = "pill st-" + b.state; pill.textContent = STATE_AR[b.state] || "—";
  const text = {
    cold: "الصيصان متكتلة وقريبة من بعضها، وغالباً حول الدفاية: تشعر بالبرد.",
    normal: "الصيصان موزعة على القطاع وتتحرك بين المعالف والمشارب.",
    hot: "الصيصان متباعدة عن الدفاية ومتجمعة عند الجدران، ونشاطها منخفض.",
    draft: "الصيصان تميل لجهة واحدة هرباً من هواء بارد يدخل من النوافذ.",
    unknown: "",
  };
  $("behText").textContent = text[b.state] || "";
  const colors = { cold: "#2a78d6", normal: "#0ca30c", hot: "#eb6834", draft: "#7a8ea3" };
  $("probs").innerHTML = ["cold", "normal", "hot", "draft"].map((k) => {
    const p = (b.probs || {})[k] || 0;
    return `<div class="prob"><span>${STATE_AR[k].split(" · ")[0]}</span><div class="b"><i style="width:${Math.round(p * 100)}%;background:${colors[k]}"></i></div><span class="num">${p.toFixed(2)}</span></div>`;
  }).join("");
  const row = (label, note, val) => `<div><dt>${label}${note ? `<small>${note}</small>` : ""}</dt><dd class="num">${val}</dd></div>`;
  $("metrics").innerHTML = b.near_heater === undefined || b.near_heater === null ? "" : [
    row("ضمن 2 م من الدفاية", "فوق 50% مع تكتل = برد", Math.round(b.near_heater * 100) + "%"),
    row("المسافة لأقرب صوص", "الطبيعي حوالي 0.4 م", fmt(b.nn_m, 2) + " م"),
    row("ميل نحو جهة", "+ شمال / − جنوب، فوق 0.35 = تيار", (b.lean >= 0 ? "+" : "") + fmt(b.lean, 2)),
    row("عند الجدران", "فوق 25% بعيداً عن الدفاية = حر", Math.round(b.walls * 100) + "%"),
    row("النشاط", "نسبة الصيصان المتحركة", Math.round(b.activity * 100) + "%"),
    row("الحرارة التي تشعر بها", "حرارة الهواء ناقص أثر التيار", fmt(b.felt_c) + "°"),
  ].join("");
}
function source(e) {
  if (["cmd", "refused", "no_ack"].includes(e.kind)) return String(e.id || "").startsWith("manual-") ? "manual" : "agent";
  if (e.kind === "vision") return "vision";
  if (e.kind === "worker") return "worker";
  return "sim";
}
const SCEN_AR = { normal: "طبيعي", cold_night: "ليلة باردة", humid: "رطوبة عالية", wet_spot: "بقعة ماء", draft: "تيار هواء", heat: "حر" };
function describe(e) {
  if (e.device) {
    const v = e.device === "curtain" ? `${e.value}%` : (Number(e.value) ? "تشغيل" : "إطفاء");
    const base = `القطاع ${e.section} · ${DEV_AR[e.device] || e.device} ← ${e.device === "fan" || e.device === "mist" ? e.value : v}`;
    if (e.kind === "refused") return base + " — رُفض: " + (e.text.split(": ").slice(1).join(": "));
    if (e.kind === "no_ack") return base + " — الجهاز لم يرد";
    return base;
  }
  let m;
  if (e.kind === "scenario" && (m = e.text.match(/^(\w+):/))) return `سيناريو: ${SCEN_AR[m[1]] || m[1]}`;
  if (e.kind === "reset") return "بدأت المحاكاة";
  if (e.kind === "control" && (m = e.text.match(/^flock: (\d+) birds/))) return `أصبح عدد الصيصان في العنبر ${m[1]}`;
  if (e.kind === "vision") {
    const what = { "wet litter": "فرشة مبتلّة", "chicks cold": "الصيصان تشعر بالبرد", "chicks hot": "الصيصان تشعر بالحر", "chicks draft": "الصيصان تبتعد عن تيار هواء" };
    const k = (e.text.split(": ")[1] || "").trim();
    return `القطاع ${e.section} · الكاميرا بلّغت الوكيل: ${what[k] || k}`;
  }
  if (e.kind === "worker") {
    const JOB = { fix_leak: "إصلاح المشرب", replace_litter: "تبديل الفرشة", check: "فحص" };
    const jobs = (t) => t.split(/,\s*/).map((j) => JOB[j] || j).join(" + ");
    const t = e.text.replace(/^S\d+:? (worker:? )?/, "");
    const rules = [
      [/^got task #(\d+): already on it/, (m) => `وصلته المهمة #${m[1]}: يعمل عليها مسبقاً`],
      [/^got task #(\d+): ([\w, ]+?)( \(rest already on it\))?$/, (m) => `وصلته المهمة #${m[1]}: ${jobs(m[2])}` + (m[3] ? " (ويعمل على الباقي مسبقاً)" : "")],
      [/^on task #(\d+): (\w+) \(~([\d.]+) min\)$/, (m) => `بدأ المهمة #${m[1]}: ${jobs(m[2])} (نحو ${m[3]} دقيقة)`],
      [/^found a dripping drinker nipple at x=([\d.]+) m and fixed it/, (m) => `وجد حلمة مشرب تقطر عند x=${m[1]} م وأصلحها`],
      [/^drinker line checked, no leak found/, () => "فحص خط الشرب، ولا يوجد تسريب"],
      [/^removed the wet litter and spread dry litter( \(the drinker above it is still leaking\))?/, (m) => "أزال الفرشة المبتلّة وفرش فرشة جافة" + (m[1] ? " (لكن المشرب ما زال يسرّب)" : "")],
      [/^the litter here is dry/, () => "الفرشة هنا جافة، ولا حاجة إلى تبديلها"],
      [/^drinker already fixed/, () => "أُصلح المشرب مسبقاً"],
      [/^litter already replaced/, () => "بُدّلت الفرشة مسبقاً"],
      [/^checked: heater (\w+), curtain ([\d.]+) % open, thermometer ([\d.]+) °C, chicks (\w+)/, (m) => `فحص: الدفاية ${m[1] === "on" ? "تعمل" : "مطفأة"}، الستارة ${m[2]}%، الميزان ${m[3]}°، الصيصان ${m[4]}`],
      [/^([\d.]+) m² of wet litter replaced/, (m) => `بُدّل ${m[1]} م² من الفرشة المبتلّة`],
    ];
    for (const [re, f] of rules) { const m = t.match(re); if (m) return `القطاع ${e.section} · العامل ${f(m)}`; }
    return e.text;
  }
  return e.text;
}
function renderLog() {
  const names = { agent: "البوابة / agent", manual: "يدوي", sim: "المحاكاة", vision: "الكاميرا", worker: "العامل" };
  $("log").innerHTML = S.events.slice().reverse().map((e) => {
    const src = source(e), bad = ["refused", "no_ack", "error"].includes(e.kind);
    return `<li><span class="num" style="color:#66655f">${clock(e.t)}</span><span class="src ${bad ? "bad" : src}">${names[src]}</span><span>${describe(e)}</span></li>`;
  }).join("");
}

// ---------- the agent's decisions (gateway API through the server) ----------
// Goals the gateway gives the agent itself are written in English for the model
// ("Monitoring alert for section 1: level=cold; …"); people see a short Arabic title instead,
// like the dashboard's decision log.  Owner goals are shown as written.
const LEVEL_AR = { warm: "دافئ قليلاً", cool: "بارد قليلاً", air: "هواء غير مناسب", hot: "حار", cold: "بارد",
                   critical: "حالة حرجة", fault: "عطل حساس" };
function goalAr(g) {
  let m = g.match(/^Monitoring alert for section (\d+): level=(\w+)/);
  if (m) return `تنبيه مراقبة آلي · القطاع ${m[1]}: ${LEVEL_AR[m[2]] || m[2]}`;
  m = g.match(/^Monitoring alert for the whole house.*?level=(\w+)/);
  if (m) return `تنبيه مراقبة آلي · البيت كله: ${LEVEL_AR[m[1]] || m[1]}`;
  if (/^Monitoring alert/.test(g)) return "تنبيه مراقبة آلي";
  m = g.match(/^Water alert for section (\d+)/);
  if (m) return `تنبيه الماء · القطاع ${m[1]}: البحث عن السبب`;
  return g;
}

const STATUS_AR = { done: "نُفّذ", executed: "نُفّذ", waiting_approval: "بانتظارك", rejected_by_rules: "رفضته القواعد",
  rejected_by_owner: "رُفض", expired: "انتهت المهلة", refused: "رفضه الجهاز", no_ack: "الجهاز لم يرد", approved: "وافقت",
  device_refused: "رفضه الجهاز", device_no_ack: "الجهاز لم يرد" };
async function pollGateway() {
  try {
    const [ra, rp] = await Promise.all([fetch("/gw/actions"), fetch("/gw/approvals?status=pending")]);
    if (!ra.ok) throw new Error("gw");
    const actions = await ra.json(), pending = rp.ok ? await rp.json() : [];
    $("agentLive").className = "live ok"; $("agentTxt").textContent = "البوابة متصلة";
    $("gwNote").textContent = "";
    renderDecisions(actions, pending);
  } catch (e) {
    $("agentLive").className = "live bad"; $("agentTxt").textContent = "البوابة متوقفة";
    $("gwNote").textContent = "شغّل gateway_link.py --house";
  }
}
function renderDecisions(actions, pending) {
  const pend = new Map(pending.map((p) => [p.action_id, p]));
  const list = actions.slice(-14).reverse();
  if (!list.length) { $("decisions").innerHTML = '<li><p class="why">لا قرارات بعد. شغّل سيناريو وانتظر قراءة غير طبيعية.</p></li>'; return; }
  $("decisions").innerHTML = list.map((a) => {
    const cat = a.category === "REJECT" ? "R" : a.category;
    const st = STATUS_AR[a.status] || a.status;
    const tm = a.ts ? new Date(a.ts * 1000).toLocaleTimeString("en-GB") : "";
    let val = a.value;
    try { val = JSON.parse(val); } catch { /* plain text */ }        // the gateway stores values as JSON text
    if (val !== null && typeof val === "object") val = Object.entries(val).map(([k, v]) => `${k} ${v}`).join("، ");
    if (typeof val === "string") val = val.replace(/</g, "&lt;");
    if (a.device === "curtain") val = a.value + "%";
    else if (a.device === "heater") val = lvlAr(a.value);
    else if (a.device === "alarm") val = Number(a.value) ? "تشغيل" : "إطفاء";
    else if (typeof val === "string" && val.length > 60) val = val.slice(0, 60) + "…";
    const p = pend.get(a.id);
    const left = p ? Math.max(0, Math.round(p.expires_at - Date.now() / 1000)) : 0;
    const btns = p ? `<div class="row"><button type="button" class="primary" data-ap="${p.id}" data-ok="1">موافقة</button>
      <button type="button" data-ap="${p.id}" data-ok="0">رفض</button>
      <span class="t">تنتهي بعد <span class="num">${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}</span></span></div>` : "";
    return `<li><div class="row"><span class="t num">${tm}</span><span class="pill cat-${cat}">${cat === "R" ? "" : cat + " · "}${st}</span>
      <b>القطاع ${a.section ?? "—"} · ${DEV_AR[a.device] || a.device}${val !== undefined && val !== null ? " ← " + val : ""}</b></div>
      <p class="why" dir="auto">${(a.reason || "").replace(/</g, "&lt;")}</p>${btns}</li>`;
  }).join("");
}
$("decisions").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-ap]");
  if (!b) return;
  b.disabled = true;
  await fetch(`/gw/approvals/${b.dataset.ap}`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approve: b.dataset.ok === "1", by: "viewer3d" }) });
  pollGateway();
});
setInterval(pollGateway, 4000);
pollGateway();

// ---------- controls ----------
const post = (path, body) => fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
  .then((r) => r.json()).catch(() => ({ status: "error", reason: "لا اتصال بخادم العرض" }));
async function command(device, value) {
  $("ctlMsg").textContent = `جارٍ الإرسال للقطاع ${sel}…`;
  const ack = await post("/api/cmd", { section: sel, device, value });
  $("ctlMsg").textContent = ack.status === "done" ? `القطاع ${sel}: ${DEV_AR[device]} — تم` :
    ack.status === "refused" ? `رُفض: ${ack.reason}` : "الجهاز لم يرد";
}
$("win").addEventListener("input", () => ($("winOut").textContent = $("win").value + "%"));
$("sendWin").onclick = () => command("curtain", +$("win").value);
$("heatLevels").addEventListener("click", (e) => {
  const b = e.target.closest("[data-lvl]");
  if (b) command("heater", +b.dataset.lvl);
});
$("mistOn").onclick = () => command("mist", 120);
$("scenarios").addEventListener("click", (e) => {
  const b = e.target.closest("[data-s]");
  if (!b) return;
  post("/api/control", { scenario: b.dataset.s });
  for (const x of $("scenarios").querySelectorAll("[data-s]")) x.classList.toggle("on", x === b);
});
$("faultBtns").addEventListener("click", (e) => {
  const b = e.target.closest("[data-ctl]");
  if (!b || !S) return;
  const sec = S.sectors[sel - 1], k = b.dataset.ctl;
  // the SCD41 (temperature, RH, CO2), the proposal's main sensor: dead = CO2 missing, so the reading is ok=false
  const tSensor = (sec.sensors.find((x) => x.type === "scd41") || sec.sensors[0] || {}).id;
  const C = { water: { water_factor: 0.5, section: sel }, refill: { refill: true, section: sel },
    sensor: { fault: { section: sel, target: tSensor, mode: "dead" } },
    drift: { drift: { section: sel, sensor: tSensor, measure: "temp", per_h: 3 } },
    fan: { fault: { section: sel, target: "fan", mode: "stuck" } },
    curtain: { fault: { section: sel, target: "curtain", mode: "stuck" } },
    stove: { fault: { section: sel, target: "heater", mode: "stuck" } },
    power: { offline: !!(sec.node && sec.node.online), section: sel },
    hot: { inside_temp_c: 36, section: sel }, nh3: { inside_nh3_ppm: 30, section: sel }, clear: { clear_faults: true } }[k];
  if (C) post("/api/control", C);
});
$("reset").onclick = () => { if (confirm("إعادة المحاكاة من البداية؟")) post("/api/control", { reset: true }); };
$("speeds").addEventListener("click", (e) => {
  const b = e.target.closest("[data-speed]");
  if (b) post("/api/control", { speed: +b.dataset.speed });
});
let birdsDirty = false;
$("birdsIn").addEventListener("input", () => (birdsDirty = true));
function setBirds(n) {
  n = Math.max(0, Math.min(6000, Math.round(n)));
  $("birdsIn").value = n; birdsDirty = false;
  post("/api/control", { birds: n });
}
$("birdsSet").onclick = () => setBirds(+$("birdsIn").value);
$("birdsIn").addEventListener("keydown", (e) => { if (e.key === "Enter") setBirds(+$("birdsIn").value); });
document.querySelectorAll("[data-birds]").forEach((b) => (b.onclick = () => setBirds((S ? S.birds : 0) + +b.dataset.birds)));
$("pause").onclick = () => post("/api/control", { pause: !(S && S.paused) });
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
connect();
drawLegend();

// A watch-only viewer (--open, no password) refuses goals and controls (server.py: 403). Say so on the
// page instead of failing silently (16 Dec: the goal buttons looked broken), and point to the dashboard.
function watchOnly3(info) {
  if (info.open_goals) return;            // this viewer still sends goals (server.py --open-goals)
  const form = $("goalForm");
  form.querySelectorAll("input, button").forEach((x) => (x.disabled = true));
  document.querySelectorAll("[data-goal]").forEach((x) => (x.disabled = true));
  $("goalIn").placeholder = "هذا العرض للمشاهدة فقط";
  const note = document.createElement("p");
  note.className = "watch-note";
  note.textContent = "هذا العرض للمشاهدة فقط: إرسال الأهداف والموافقات والتحكم من لوحة التحكم بعد تسجيل الدخول.";
  if (info.dashboard_port) {
    const farm = info.dashboard_farm ? `?farm=${encodeURIComponent(info.dashboard_farm)}` : "";
    const a = document.createElement("a");
    a.href = `${location.protocol}//${location.hostname}:${info.dashboard_port}/${farm}`;
    a.target = "_blank"; a.rel = "noopener"; a.textContent = " افتح لوحة التحكم ↗";
    note.appendChild(a);
  }
  form.after(note);
}
const steps3 = (n) => n === 1 ? "خطوة واحدة" : n === 2 ? "خطوتان" : n >= 3 && n <= 10 ? `${n} خطوات` : `${n} خطوة`;

// Link to the FlockGuard dashboard (server.py --dashboard-port): same host, its own port.
fetch("/api/info").then(r => r.ok ? r.json() : null).then(info => {
  if (info && info.watch_only) watchOnly3(info);
  if (!info || !info.dashboard_port) return;
  const a = document.getElementById("dashLink");
  const farm = info.dashboard_farm ? `?farm=${encodeURIComponent(info.dashboard_farm)}` : "";
  a.href = `${location.protocol}//${location.hostname}:${info.dashboard_port}/${farm}`;
  a.hidden = false;
}).catch(() => {});

// ---------- the agent in the 3D house: steps, a label over each device it acts on, goals, worker, tour ----------
const TOOL_AR = { get_flock_log: "قرأ سجل الفوج (النفوق)", get_readings: "قرأ الحساسات", get_history: "راجع السجل", get_guidance: "قرأ حدود مرجع Aviagen",
  get_weather_forecast: "قرأ توقعات الطقس", get_recent_actions: "قرأ سجل الإجراءات", propose_action: "اقترح إجراءً",
  send_alert: "أرسل تنبيهاً", write_report: "كتب تقريراً" };
const escH = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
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
function caption3(text, ms = 9000) {
  const c = $("caption"); c.textContent = text; c.hidden = false;
  clearTimeout(caption3.t); caption3.t = setTimeout(() => (c.hidden = true), ms);
}
// ---------- the agent's runs, explained step by step (what, why, what it found, the rules, the result) ----------
const TOOL_INFO = {
  get_readings: { icon: "📡", why: "يعرف الوضع الحالي في كل قسم: الحرارة والرطوبة والغازات وحالة الأجهزة" },
  get_history: { icon: "📈", why: "يرى الاتجاه خلال الساعات الماضية، وكمية ما شربته الطيور مقارنة بالمتوقع لعمرها" },
  get_guidance: { icon: "📘", why: "يأخذ الأرقام الصحيحة لعمر الفوج من دليل Aviagen" },
  get_weather_forecast: { icon: "🌤", why: "يعرف إن كان الجو في الخارج سيبرد أو يسخن، قبل أن يفتح النوافذ أو يرفع الدفاية" },
  get_recent_actions: { icon: "🗂", why: "يجيب عن «ماذا فعلت» و«لماذا» من سجل الإجراءات" },
  propose_action: { icon: "🛠", why: "" },
  send_alert: { icon: "🔔", why: "يُبلغ المالك بأمر مهم دون انتظار سؤال" },
  write_report: { icon: "📝", why: "يوثّق ما وجده وما فعله، ويظهر ذلك في سجل القرارات وفي التقرير" },
};
const DEV_NAME3 = { set_target_temp: "الحرارة المستهدفة", worker_task: "مهمة للعامل", notify_vet: "إبلاغ البيطري",
  isolate_section: "عزل القسم", set_limits: "تغيير الحدود", heater: "الدفاية", curtain: "النوافذ", fan: "المراوح",
  mist: "الرذاذ", alarm: "الإنذار" };
const CAT_TONE = { A: "ok", B: "ok", C: "warn", REJECT: "bad" };
let runSel3 = null;          // index picked by the user; null = follow the latest run
const html3 = {};             // last HTML per element: redraw only on change (keeps scroll and clicks steady)
function setHtml3(id, h) { if (html3[id] !== h) { html3[id] = h; $(id).innerHTML = h; } }
function mdLite(t) {          // the agent writes **bold** and "- " lists; show them as such, safely
  return escH(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").split("\n").map((l) =>
    /^\s*[-•]\s+/.test(l) ? `<span class="li">${l.replace(/^\s*[-•]\s+/, "")}</span>` : l).join("<br>");
}
function renderRuns3(ev, acts) {
  const runs = [];
  for (const e of ev) {
    let d = {}; try { d = JSON.parse(e.detail); } catch { /* */ }
    if (e.kind === "goal_received") runs.push({ goal: d.goal, source: d.source, ts: e.ts, steps: [], answer: null });
    else if (e.kind === "agent_step" || e.kind === "goal_finished" || e.kind === "goal_step_limit") {
      // runs overlap (the monitor and the owner at the same time): each event names its own goal
      const g = String(d.goal || "");
      let run = null;
      for (let k = runs.length - 1; k >= 0 && !run; k--)
        if (!runs[k].answer && g && String(runs[k].goal || "").startsWith(g.slice(0, 120))) run = runs[k];
      run = run || runs[runs.length - 1];
      if (!run) continue;
      if (e.kind === "agent_step") run.steps.push(d); else run.answer = d.answer || "—";
    }
  }
  if (!runs.length) return;
  const recent = runs.slice(-6);
  const idx = runSel3 != null && runSel3 < recent.length ? runSel3 : recent.length - 1;
  const r = recent[idx];
  const hhmm = (ts) => new Date(ts * 1000).toLocaleTimeString("ar", { hour: "2-digit", minute: "2-digit" });
  $("runPick").hidden = recent.length < 2;
  setHtml3("runPick", recent.map((x, i) =>
    `<button type="button" data-run="${i}" class="${i === idx ? "on" : ""}" title="${escH(goalAr(x.goal || ""))}">` +
    `${x.source === "monitor" ? "🛰 مراقبة" + ((String(x.goal).match(/section (\d+)/) || [])[1] ? " ق" + String(x.goal).match(/section (\d+)/)[1] : "") : "👤 المالك"}` +
    ` · ${hhmm(x.ts)}${x.answer ? "" : " …"}</button>`).join(""));
  $("agentRun").textContent = (r.answer ? "انتهى" : "يعمل الآن…") + (r.steps.length ? ` · ${steps3(r.steps.length)}` : "");
  $("runGoal").hidden = false;
  setHtml3("runGoal", `<span class="src">${r.source === "monitor" ? "🛰 بدأه المراقب الآلي من تلقاء نفسه" :
    r.source === "telegram" ? "👤 هدف من المالك · تيليجرام" : "👤 هدف من المالك"} · ${hhmm(r.ts)}</span>` +
    `<p>${escH(goalAr(r.goal || ""))}</p>`);
  const byId = new Map(acts.map((a) => [a.id, a]));
  setHtml3("agentSteps", r.steps.map((s, n) => {
    const info = TOOL_INFO[s.tool] || { icon: "•", why: "" };
    const a = s.args || {};
    let title = TOOL_AR[s.tool] || s.tool, why = info.why, extra = "";
    if (s.tool === "get_history" && a.section) title += ` · القسم ${a.section}`;
    if (s.tool === "get_readings" && a.section) title += ` · القسم ${a.section}`;
    if (s.tool === "propose_action") {
      const dn = DEV_NAME3[a.device] || DEV_AR[a.device] || a.device;
      const vt = valAr(a.device, JSON.stringify(a.value));
      const long = typeof a.value === "string" && a.value.length > 50;          // a worker task, an alert…
      title = long ? `${dn}${a.section ? ` · القسم ${a.section}` : ""}` : `${dn} ← ${vt}${a.section ? ` · القسم ${a.section}` : ""}`;
      why = a.reason || "";
      if (long) extra += `<div class="kv"><span>النص</span><details class="long"><summary>${escH(vt.slice(0, 90))}…</summary><p>${escH(vt)}</p></details></div>`;
      const act = byId.get(s.action_id);
      const cat = s.category || (act && act.category);
      const tone = CAT_TONE[cat] || "muted";
      const rules = (s.rule_ar || []).map((x) => `<li>${escH(x)}</li>`).join("");
      extra += (a.expected_effect ? `<div class="kv"><span>الأثر المتوقع</span><p>${escH(a.expected_effect)}</p></div>` : "") +
        `<div class="kv"><span>قرار القواعد</span><p><b class="pill ${tone}">${escH(s.category_ar || cat || "—")}</b></p>` +
        (rules ? `<ul class="rules">${rules}</ul>` : "") + `</div>` +
        `<div class="kv"><span>النتيجة</span><p class="res ${tone}">${escH(STATUS_AR[s.status] || s.found_ar || s.status || "—")}` +
        (act && act.ack_ms != null ? ` · تأكيد الجهاز بعد ${Math.round(act.ack_ms)} ms` : "") + `</p></div>`;
    }
    const found = s.tool !== "propose_action" && s.found_ar ?
      `<div class="kv"><span>ما وجده</span><p class="found">${escH(s.found_ar).replace(/\n/g, "<br>")}</p></div>` : "";
    return `<li class="step ${s.tool === "propose_action" ? "act" : "read"}">` +
      `<div class="step-head"><span class="ico">${info.icon}</span><b>${n + 1}. ${escH(title)}</b></div>` +
      (why ? `<div class="kv"><span>السبب</span><p>${escH(why)}</p></div>` : "") + found + extra + `</li>`;
  }).join("") || `<li class="empty">بدأ الوكيل، ويفكّر في الخطوة الأولى…</li>`);
  $("runAnswer").hidden = !r.answer;
  if (r.answer) setHtml3("runAnswer", `<div class="ans-head">💬 جواب الوكيل للمالك</div><div class="ans-body">${mdLite(r.answer)}</div>`);
}
$("runPick").addEventListener("click", (e) => {
  const b = e.target.closest("[data-run]"); if (!b) return;
  const i = +b.dataset.run;
  runSel3 = b.classList.contains("on") && i === $("runPick").children.length - 1 ? null : i;
  pollAgent3();
});
async function pollAgent3() {
  try {
    const [ra, re] = await Promise.all([fetch("/gw/actions"), fetch("/gw/events?hours=2")]);
    if (!ra.ok || !re.ok) return;
    const acts = await ra.json(), ev = await re.json();
    for (const a of acts.slice().sort((x, y) => x.id - y.id)) {
      if (a.id <= seenAct3) continue;
      seenAct3 = a.id;
      if (firstAct3) continue;
      const el = document.createElement("div");
      el.className = "tag " + (a.category === "REJECT" ? "reject" : "agent");
      el.innerHTML = `الوكيل: ${escH(DEV_AR[a.device] || a.device)} ${escH(valAr(a.device, a.value)).slice(0, 40)}` +
        `<small>${a.category === "REJECT" ? "رفضته القواعد" : "الفئة " + escH(a.category) + " · " + escH(STATUS_AR[a.status] || a.status)}</small>`;
      agentBox.appendChild(el);
      bubbles3.push({ el, pos: devicePos3(a.device, a.section), until: performance.now() + 12000 });
      caption3(`الوكيل ${a.category === "REJECT" ? "اقترح وردّته القواعد" : "قرّر"}: ${DEV_AR[a.device] || a.device} ` +
        `${valAr(a.device, a.value)}${a.section ? " في القطاع " + a.section : ""} · الفئة ${a.category} · ${STATUS_AR[a.status] || a.status}`);
    }
    firstAct3 = false;
    renderRuns3(ev, acts);
  } catch { /* the gateway may be starting */ }
}
setInterval(pollAgent3, 3000);
pollAgent3();
async function sendGoal3(text) {
  if (!text) return;
  caption3("أُرسل الهدف إلى الوكيل: " + text, 6000);
  $("agentRun").textContent = "يعمل الوكيل على الهدف…"; runSel3 = null;
  const r = await post("/gw/goals", { goal: text });
  if (r && r.error && !r.running) { $("agentRun").textContent = "لم يُرسل الهدف"; caption3(/watch-only/.test(r.error) ?
    "هذا العرض للمشاهدة فقط: أرسل الهدف من لوحة التحكم بعد تسجيل الدخول" : "لم يُرسل الهدف: " + r.error, 12000); return; }
  if (r && /no language model/.test(r.answer || "")) caption3("الوكيل متوقف: لا مفتاح DeepSeek، أو شغّل run_local.py مع --agent", 12000);
  pollAgent3();
}
$("goalForm").addEventListener("submit", (e) => { e.preventDefault(); sendGoal3($("goalIn").value.trim()); });
document.addEventListener("click", (e) => {
  const g = e.target.closest("[data-goal]");
  if (!g) return;
  $("goalIn").value = g.dataset.goal;
  if (g.dataset.fill != null) $("goalIn").focus();   // a worker's observation: he edits it, then sends
  else sendGoal3(g.dataset.goal);
});

// the worker: walks to the sector of the latest worker event
const workerModel = makeWorker();
const worker3 = workerModel.group;
worker3.position.copy(W3(HL + 4.5, 6.5, 0));    // outside the east door
scene.add(worker3);
hoverable(worker3, () => ["العامل", workerSaid && performance.now() < workerUntil ? workerSaid : "جاهز لمهام الوكيل"]);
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
$("tourBtn").addEventListener("click", () => { tour3 = tour3 ? null : { i: 0, legs: TOUR3() }; if (tour3) nextLeg3(); });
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
      const txt = String(w.text || ""), job = (txt.match(/task #\d+: (\w+)/) || [])[1];
      const JOB = { fix_leak: "إصلاح التسريب", replace_litter: "تبديل الفرشة الرطبة", check: "تفقّد", isolate: "عزل القطاع" };
      workerSaid = / got task /.test(txt) ? `مهمة جديدة: ${JOB[job] || job || ""}` : / on task /.test(txt) ? `يعمل على: ${JOB[job] || job || ""}` :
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
  place3(workerTag, worker3.position.clone().add(new THREE.Vector3(0, 1.9, 0)));
  for (let i = bubbles3.length - 1; i >= 0; i--) {
    const b = bubbles3[i];
    if (now > b.until) { b.el.remove(); bubbles3.splice(i, 1); continue; }
    place3(b.el, b.pos);
  }
  if (tour3 && !camAnim) nextLeg3();
}

watchBidi();   // numbers with units and English names keep their order inside Arabic lines
