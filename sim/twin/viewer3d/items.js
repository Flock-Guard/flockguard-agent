// Detailed 3D models of the house's equipment, built in code (no extra files, works offline).
// Sizes are real-world metres. Each builder returns a THREE.Group plus the parts that move.
// Used by app.js; the Blender model (house.glb) keeps the walls, windows, roof, feed and water lines.
import * as THREE from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

const std = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.6, metalness: 0.0, ...o });
export const MAT = {
  galv: std("#a9b1b8", { metalness: 0.75, roughness: 0.38 }),
  steel: std("#7f8890", { metalness: 0.65, roughness: 0.42 }),
  black: std("#232528", { metalness: 0.55, roughness: 0.5 }),
  stove: std("#2c2e31", { metalness: 0.6, roughness: 0.55 }),
  rust: std("#5b3a2a", { metalness: 0.3, roughness: 0.8 }),
  brass: std("#b48a3c", { metalness: 0.8, roughness: 0.3 }),
  pvc: std("#e8ebed", { roughness: 0.45 }),
  greyBox: std("#c7ccd1", { roughness: 0.5 }),
  red: std("#c8382c", { roughness: 0.45 }),
  blue: std("#2f5f9e", { roughness: 0.5 }),
  white: std("#f4f5f2", { roughness: 0.7 }),
  cable: std("#1d1f22", { roughness: 0.7 }),
  wood: std("#8a6a45", { roughness: 0.85 }),
};

function mesh(geo, mat, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(geo, mat);
  m.position.set(x, y, z);
  m.castShadow = m.receiveShadow = true;
  return m;
}
const cyl = (rt, rb, h, seg = 24, open = false) => new THREE.CylinderGeometry(rt, rb, h, seg, 1, open);
const box = (w, h, d) => new THREE.BoxGeometry(w, h, d);
/** A pipe between two points (local coordinates). */
function pipe(a, b, r, mat, seg = 10) {
  const A = new THREE.Vector3(...a), B = new THREE.Vector3(...b);
  const m = mesh(cyl(r, r, A.distanceTo(B), seg), mat);
  m.position.copy(A).add(B).multiplyScalar(0.5);
  m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), B.clone().sub(A).normalize());
  return m;
}
const tube = (pts, r, mat) => mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts.map((p) => new THREE.Vector3(...p))), 24, r, 8), mat);

// ---------------------------------------------------------------------------------------------
/** Coal stove (صوبة فحم) of sheet steel: legs, ash drawer, door with a glowing window, bands,
 *  top plate, flue pipe with joints up through the roof and a rain cap. y = 0 is the floor. */
export function makeStove(flueTop = 4.2) {
  const g = new THREE.Group();
  const glow = std("#3a1a0c", { emissive: "#ff6a1a", emissiveIntensity: 0, roughness: 0.4 });
  const R = 0.3, H = 0.72, leg = 0.16;
  for (let k = 0; k < 3; k++) {
    const a = (k / 3) * Math.PI * 2 + Math.PI / 6;
    g.add(mesh(cyl(0.025, 0.02, leg, 8), MAT.black, Math.cos(a) * R * 0.75, leg / 2, Math.sin(a) * R * 0.75));
  }
  g.add(mesh(cyl(R + 0.03, R + 0.03, 0.03, 32), MAT.black, 0, leg, 0));
  g.add(mesh(cyl(R, R, H, 32), MAT.stove, 0, leg + H / 2, 0));
  for (const yb of [0.08, H - 0.08]) g.add(mesh(new THREE.TorusGeometry(R + 0.008, 0.012, 8, 40).rotateX(Math.PI / 2), MAT.black, 0, leg + yb, 0));
  g.add(mesh(cyl(R + 0.05, R + 0.05, 0.035, 32), MAT.black, 0, leg + H + 0.017, 0));
  g.add(mesh(cyl(0.11, 0.11, 0.01, 24), MAT.steel, 0.12, leg + H + 0.04, 0.05));      // cooking ring
  // the door, on the side facing +x (into the sector), with a mica window that glows
  const door = new THREE.Group();
  door.add(mesh(box(0.03, 0.26, 0.26), MAT.black, 0, 0, 0));
  door.add(mesh(box(0.012, 0.16, 0.18), glow, 0.017, 0.01, 0));
  door.add(mesh(cyl(0.012, 0.012, 0.08, 8).rotateX(Math.PI / 2), MAT.steel, 0.035, 0.07, 0.1));
  for (const zz of [-0.1, 0.1]) door.add(mesh(cyl(0.015, 0.015, 0.06, 8), MAT.black, 0.0, 0.0, zz > 0 ? -0.13 : -0.13));
  door.position.set(R + 0.005, leg + H * 0.6, 0);
  g.add(door);
  const ash = mesh(box(0.03, 0.08, 0.22), MAT.black, R + 0.005, leg + 0.12, 0);
  g.add(ash);
  g.add(mesh(box(0.012, 0.035, 0.16), glow, R + 0.022, leg + 0.12, 0));               // air slots
  g.add(mesh(cyl(0.015, 0.015, 0.05, 8).rotateZ(Math.PI / 2), MAT.steel, R + 0.045, leg + 0.12, 0));
  // flue: collar, pipe in 1 m joints with rings, a damper, rain cap
  const y0 = leg + H + 0.035, fr = 0.065;
  g.add(mesh(cyl(fr + 0.015, fr + 0.02, 0.06, 20), MAT.black, -0.08, y0 + 0.03, 0));
  const fl = Math.max(0.5, flueTop - y0);
  g.add(mesh(cyl(fr, fr, fl, 20), MAT.black, -0.08, y0 + fl / 2, 0));
  for (let yy = y0 + 0.9; yy < y0 + fl - 0.1; yy += 0.9) g.add(mesh(cyl(fr + 0.008, fr + 0.008, 0.035, 20), MAT.steel, -0.08, yy, 0));
  g.add(mesh(cyl(0.012, 0.012, 0.2, 8).rotateX(Math.PI / 2), MAT.steel, -0.08, y0 + 0.45, 0));
  g.add(mesh(new THREE.ConeGeometry(0.17, 0.12, 20), MAT.black, -0.08, y0 + fl + 0.14, 0));
  for (let k = 0; k < 3; k++) {
    const a = (k / 3) * Math.PI * 2;
    g.add(mesh(box(0.012, 0.1, 0.012), MAT.black, -0.08 + Math.cos(a) * 0.08, y0 + fl + 0.05, Math.sin(a) * 0.08));
  }
  // a coal bucket and a small shovel next to it
  const bucket = mesh(cyl(0.11, 0.09, 0.22, 20, true), MAT.galv, -0.15, 0.11, R + 0.25);
  bucket.material = MAT.galv;
  g.add(bucket, mesh(cyl(0.1, 0.1, 0.02, 16), std("#151515", { roughness: 0.95 }), -0.15, 0.19, R + 0.25));
  return { group: g, glow };
}

// ---------------------------------------------------------------------------------------------
/** Plastic water tank (white HDPE, see-through enough to show the water) on a galvanised stand,
 *  with a float-valve inlet on top, a ball-valve outlet and a pipe to the wall. */
export function makeTank({ standH = 1.35, R = 0.36, H = 0.72, toWall = 1.0 } = {}) {
  const g = new THREE.Group();
  const s = 0.42;                                     // half the stand's width
  for (const [x, z] of [[-s, -s], [s, -s], [-s, s], [s, s]]) {
    g.add(mesh(box(0.05, standH, 0.05), MAT.galv, x, standH / 2, z));
    g.add(mesh(box(0.12, 0.01, 0.12), MAT.galv, x, 0.005, z));
  }
  for (const yy of [0.35, standH - 0.03]) {
    for (const [x, z, w, d] of [[0, -s, 2 * s, 0.04], [0, s, 2 * s, 0.04], [-s, 0, 0.04, 2 * s], [s, 0, 0.04, 2 * s]]) g.add(mesh(box(w, 0.04, d), MAT.galv, x, yy, z));
  }
  for (const z of [-s, s]) {                          // diagonal braces
    const b = mesh(box(Math.hypot(2 * s, standH - 0.4), 0.03, 0.02), MAT.galv, 0, (standH + 0.35) / 2, z);
    b.rotation.z = Math.atan2(standH - 0.4, 2 * s);
    g.add(b);
  }
  g.add(mesh(box(2 * s + 0.06, 0.03, 2 * s + 0.06), MAT.galv, 0, standH, 0));
  // the tank: a ribbed lathe body with a dome
  const prof = [];
  prof.push(new THREE.Vector2(0.001, 0));
  prof.push(new THREE.Vector2(R - 0.03, 0));
  prof.push(new THREE.Vector2(R, 0.03));
  for (let i = 1; i <= 5; i++) {
    const y = (i / 6) * H;
    prof.push(new THREE.Vector2(R, y - 0.035), new THREE.Vector2(R + 0.012, y - 0.015), new THREE.Vector2(R + 0.012, y + 0.015), new THREE.Vector2(R, y + 0.035));
  }
  prof.push(new THREE.Vector2(R, H));
  for (let i = 1; i <= 8; i++) {
    const a = (i / 8) * (Math.PI / 2) * 0.85;
    prof.push(new THREE.Vector2(Math.max(0.1, R * Math.cos(a)), H + R * 0.32 * Math.sin(a)));
  }
  prof.push(new THREE.Vector2(0.1, H + R * 0.3), new THREE.Vector2(0.001, H + R * 0.3));
  const shellMat = std("#eef0ec", { transparent: true, opacity: 0.55, roughness: 0.55, side: THREE.DoubleSide, depthWrite: false });
  const shell = mesh(new THREE.LatheGeometry(prof, 40), shellMat, 0, standH + 0.015, 0);
  shell.renderOrder = 2;
  const water = mesh(cyl(R - 0.01, R - 0.01, 1, 36), std("#2f8fd8", { transparent: true, opacity: 0.85, roughness: 0.2 }));
  water.renderOrder = 1;
  const lid = new THREE.Group();
  lid.add(mesh(cyl(0.12, 0.12, 0.05, 28), MAT.blue, 0, 0, 0));
  for (let k = 0; k < 12; k++) {
    const a = (k / 12) * Math.PI * 2;
    lid.add(mesh(box(0.012, 0.045, 0.02), MAT.blue, Math.cos(a) * 0.125, 0, Math.sin(a) * 0.125));
  }
  lid.position.set(0, standH + H + R * 0.3 + 0.04, 0);
  g.add(shell, water, lid);
  // inlet with float valve (mains or pump), outlet with a red ball valve, pipe to the wall (-z)
  const top = standH + H + R * 0.2;
  g.add(pipe([0.2, top, 0.0], [0.2, top + 0.25, 0.0], 0.016, MAT.pvc));
  g.add(pipe([0.2, top + 0.25, 0.0], [0.2, top + 0.25, 0.6], 0.016, MAT.pvc));
  g.add(pipe([0.2, top + 0.25, 0.6], [0.2, 0.05, 0.6], 0.016, MAT.pvc));
  const outY = standH + 0.06;
  g.add(pipe([0, outY, -R], [0, outY, -R - 0.12], 0.018, MAT.pvc));
  g.add(mesh(box(0.06, 0.05, 0.06), MAT.brass, 0, outY, -R - 0.15));
  const handle = mesh(box(0.11, 0.015, 0.025), MAT.red, 0.04, outY + 0.04, -R - 0.15);
  g.add(handle);
  g.add(pipe([0, outY, -R - 0.18], [0, outY, -R - 0.3], 0.018, MAT.pvc));
  g.add(pipe([0, outY, -R - 0.3], [0, 0.55, -R - 0.3], 0.018, MAT.pvc));
  g.add(pipe([0, 0.55, -R - 0.3], [0, 0.55, -R - 0.3 - toWall], 0.018, MAT.pvc));
  // a level sight tube on the side
  const sight = mesh(cyl(0.012, 0.012, H, 10), std("#dfe8ee", { transparent: true, opacity: 0.5 }), R + 0.035, standH + H / 2 + 0.02, 0);
  const sightW = mesh(cyl(0.009, 0.009, 1, 10), std("#2f8fd8"), R + 0.035, 0, 0);
  g.add(sight, sightW, mesh(box(0.03, 0.02, 0.03), MAT.pvc, R + 0.035, standH + 0.02, 0), mesh(box(0.03, 0.02, 0.03), MAT.pvc, R + 0.035, standH + H + 0.02, 0));
  function setLevel(f, color) {
    f = Math.max(0.005, Math.min(1, f));
    water.scale.y = H * f;
    water.position.set(0, standH + 0.02 + (H * f) / 2, 0);
    sightW.scale.y = H * f;
    sightW.position.y = standH + 0.02 + (H * f) / 2;
    water.material.color.set(color);
    sightW.material.color.set(color);
  }
  setLevel(0.6, "#2f8fd8");
  return { group: g, setLevel, topY: top + 0.3 };
}

// ---------------------------------------------------------------------------------------------
/** 50" box exhaust fan in the wall: galvanised housing, funnel, front guard, six pitched blades,
 *  motor on struts, gravity shutters outside that lift when the fan blows. Axis = +z (outside). */
export function makeExhaustFan(size = 1.0) {
  const g = new THREE.Group();
  const w = size, d = 0.38, t = 0.04;
  for (const [x, y, ww, hh] of [[0, w / 2, w + t, t], [0, -w / 2, w + t, t], [w / 2, 0, t, w], [-w / 2, 0, t, w]]) g.add(mesh(box(ww, hh, d), MAT.galv, x, y, 0));
  g.add(mesh(cyl(w * 0.47, w * 0.5, d * 0.9, 40, true).rotateX(Math.PI / 2), std("#b9c0c6", { metalness: 0.7, roughness: 0.35, side: THREE.DoubleSide }), 0, 0, 0));
  // guard on the inside face (-z)
  const gz = -d / 2 - 0.02;
  for (const r of [0.12, 0.24, 0.36, 0.46]) g.add(mesh(new THREE.TorusGeometry(r * w, 0.006, 6, 48), MAT.steel, 0, 0, gz));
  for (let k = 0; k < 8; k++) {
    const sp = mesh(box(0.008, w * 0.92, 0.008), MAT.steel, 0, 0, gz);
    sp.rotation.z = (k / 8) * Math.PI;
    g.add(sp);
  }
  // rotor
  const rotor = new THREE.Group();
  const blade = new THREE.Shape();
  blade.moveTo(0.05, -0.04);
  blade.bezierCurveTo(0.2, -0.09, 0.38, -0.1, 0.43, -0.03);
  blade.bezierCurveTo(0.45, 0.03, 0.35, 0.08, 0.05, 0.05);
  blade.lineTo(0.05, -0.04);
  const bgeo = new THREE.ExtrudeGeometry(blade, { depth: 0.006, bevelEnabled: false });
  bgeo.scale(w, w, 1);
  for (let k = 0; k < 6; k++) {
    const arm = new THREE.Group();
    const b = mesh(bgeo, MAT.galv);
    b.rotation.x = 0.35;                                // pitch
    arm.add(b);
    arm.rotation.z = (k / 6) * Math.PI * 2;
    rotor.add(arm);
  }
  rotor.add(mesh(cyl(0.07, 0.07, 0.08, 20).rotateX(Math.PI / 2), MAT.steel));
  rotor.position.z = -0.02;
  g.add(rotor);
  // motor and struts behind the rotor
  g.add(mesh(cyl(0.09, 0.09, 0.2, 20).rotateX(Math.PI / 2), MAT.black, 0, 0, 0.11));
  for (const a of [Math.PI / 4, -Math.PI / 4]) {
    const st = mesh(box(w * 1.3, 0.025, 0.025), MAT.galv, 0, 0, 0.12);
    st.rotation.z = a;
    g.add(st);
  }
  // shutters on the outside face (+z): slats hinged at their top edge
  const shutters = [];
  const n = 6, sh = w / n;
  for (let i = 0; i < n; i++) {
    const hinge = new THREE.Group();
    hinge.position.set(0, w / 2 - i * sh, d / 2 + 0.01);
    const slat = mesh(box(w * 0.96, sh * 0.98, 0.006), std("#d7dcdf", { metalness: 0.5, roughness: 0.4 }), 0, -sh / 2, 0);
    hinge.add(slat);
    g.add(hinge);
    shutters.push(hinge);
  }
  function update(dt, level) {
    rotor.rotation.z -= dt * level * 28;
    const open = Math.min(1, level * 2.5) * 1.1;
    for (const h of shutters) h.rotation.x += (-open - h.rotation.x) * Math.min(1, dt * 4);
  }
  return { group: g, update };
}

// ---------------------------------------------------------------------------------------------
/** A misting line along x: PVC pipe hung from the roof, a solenoid valve at the start, a nozzle
 *  with an anti-drip valve every metre, and the spray (points) that falls from each nozzle. */
export function makeMistLine(length, height = 2.7, roofY = 3.6) {
  const g = new THREE.Group();
  g.add(pipe([0, height, 0], [length, height, 0], 0.02, MAT.pvc));
  for (let x = 0.5; x < length; x += 2) {
    g.add(pipe([x, height, 0], [x, roofY, 0], 0.003, MAT.steel, 4));
    g.add(mesh(box(0.05, 0.025, 0.05), MAT.black, x, height + 0.025, 0));
  }
  const valve = new THREE.Group();
  valve.add(mesh(box(0.08, 0.06, 0.06), MAT.brass), mesh(cyl(0.03, 0.03, 0.07, 14), MAT.black, 0, 0.065, 0));
  valve.position.set(0.12, height, 0);
  g.add(valve, tube([[0.12, height + 0.1, 0], [0.12, height + 0.4, 0.05], [0.0, roofY - 0.05, 0.1]], 0.006, MAT.cable));
  const nozzles = [];
  for (let x = 0.6; x < length - 0.2; x += 1.0) {
    g.add(mesh(cyl(0.012, 0.012, 0.05, 10), MAT.black, x, height - 0.045, 0));
    g.add(mesh(new THREE.ConeGeometry(0.012, 0.025, 10).rotateX(Math.PI), MAT.brass, x, height - 0.08, 0));
    nozzles.push(x);
  }
  const per = 22, N = nozzles.length * per;
  const pos = new Float32Array(N * 3), seed = new Float32Array(N * 3);
  for (let i = 0; i < N; i++) {
    seed[3 * i] = nozzles[Math.floor(i / per)];
    seed[3 * i + 1] = Math.random();                 // phase
    seed[3 * i + 2] = Math.random() * Math.PI * 2;   // direction
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  const spray = new THREE.Points(geo, new THREE.PointsMaterial({ color: "#bfe3ff", size: 0.12, transparent: true, opacity: 0.85, depthWrite: false }));
  spray.visible = false;
  g.add(spray);
  // a soft fog cone under each nozzle, so the mist reads from far away too
  const fogMat = new THREE.MeshBasicMaterial({ color: "#d9efff", transparent: true, opacity: 0.0, depthWrite: false, side: THREE.DoubleSide });
  const fogGeo = new THREE.ConeGeometry(0.6, 1.35, 20, 1, true);
  const fogs = nozzles.map((x) => { const f = new THREE.Mesh(fogGeo, fogMat); f.position.set(x, height - 0.1 - 0.675, 0); f.visible = false; f.raycast = () => {}; g.add(f); return f; });
  spray.raycast = () => {};                          // the mouse sees through the mist
  let t = 0;
  function update(dt, on) {
    spray.visible = on;
    fogMat.opacity += ((on ? 0.22 : 0) - fogMat.opacity) * Math.min(1, dt * 2);
    for (const f of fogs) f.visible = fogMat.opacity > 0.01;
    if (!on) return;
    t += dt;
    for (let i = 0; i < N; i++) {
      const p = (seed[3 * i + 1] + t * 0.45) % 1;        // 0 at the nozzle, 1 at the bottom of the cone
      const r = 0.05 + p * 0.55, a = seed[3 * i + 2];
      pos[3 * i] = seed[3 * i] + Math.cos(a) * r;
      pos[3 * i + 1] = height - 0.1 - p * 1.3;
      pos[3 * i + 2] = Math.sin(a) * r;
    }
    geo.attributes.position.needsUpdate = true;
    spray.material.opacity = 0.65;
  }
  return { group: g, update };
}

// ---------------------------------------------------------------------------------------------
/** The ESP32 node of one sector: a post with an IP65 box (status LED, antenna, cable gland),
 *  a red alarm beacon with a siren on top, and the sensors at bird height around it (≤ 30 cm,
 *  Aviagen p. 32): a DHT22 in a radiation shield, the SCD41 in a vented box, the NH3 cell. */
export function makeNode() {
  const g = new THREE.Group();
  const postH = 1.35;
  g.add(mesh(box(0.2, 0.012, 0.2), MAT.galv, 0, 0.006, 0));
  g.add(mesh(cyl(0.025, 0.025, postH, 12), MAT.galv, 0, postH / 2, 0));
  const enc = new THREE.Group();
  enc.add(mesh(box(0.2, 0.24, 0.1), MAT.greyBox));
  enc.add(mesh(box(0.205, 0.008, 0.105), std("#9da4aa"), 0, 0.085, 0));          // lid seam
  for (const [x, y] of [[-0.085, 0.105], [0.085, 0.105], [-0.085, -0.105], [0.085, -0.105]]) enc.add(mesh(cyl(0.007, 0.007, 0.01, 8).rotateX(Math.PI / 2), MAT.steel, x, y, 0.052));
  const ledMat = std("#0b3d1b", { emissive: "#22e06a", emissiveIntensity: 1.2 });
  enc.add(mesh(new THREE.SphereGeometry(0.011, 12, 8), ledMat, 0.06, 0.06, 0.052));
  enc.add(mesh(box(0.11, 0.035, 0.004), std("#20262c"), -0.02, 0.0, 0.051));      // label plate
  enc.add(mesh(cyl(0.006, 0.006, 0.17, 8), MAT.black, 0.07, 0.2, -0.02));        // antenna
  enc.add(mesh(cyl(0.016, 0.016, 0.03, 10), MAT.black, -0.05, -0.135, 0));        // cable glands
  enc.add(mesh(cyl(0.016, 0.016, 0.03, 10), MAT.black, 0.05, -0.135, 0));
  enc.position.set(0, 1.0, 0.07);
  g.add(enc);
  // alarm: base, siren horn, red dome with a light inside
  const alarmMat = std("#6b1010", { emissive: "#ff2020", emissiveIntensity: 0, transparent: true, opacity: 0.92, roughness: 0.25 });
  g.add(mesh(cyl(0.05, 0.055, 0.04, 20), MAT.black, 0, postH + 0.02, 0));
  g.add(mesh(new THREE.SphereGeometry(0.048, 20, 12, 0, Math.PI * 2, 0, Math.PI / 2), alarmMat, 0, postH + 0.04, 0));
  g.add(mesh(new THREE.ConeGeometry(0.04, 0.07, 16, 1, true).rotateZ(-Math.PI / 2), MAT.black, 0.06, postH - 0.04, 0));
  g.add(mesh(box(0.05, 0.05, 0.05), MAT.black, 0.0, postH - 0.04, 0));
  // sensors at bird height, cabled to the box
  const sensors = {};
  const stake = (x, z) => { g.add(mesh(cyl(0.008, 0.008, 0.3, 8), MAT.galv, x, 0.15, z)); };
  // DHT22 in a radiation shield (stacked white plates)
  const dht = new THREE.Group();
  for (let k = 0; k < 5; k++) dht.add(mesh(cyl(0.035 - k * 0.002, 0.045 - k * 0.002, 0.012, 20), MAT.white, 0, k * 0.022, 0));
  dht.position.set(0.28, 0.28, 0.0);
  stake(0.28, 0.0);
  g.add(dht);
  sensors.dht22 = dht;
  // SCD41 in a vented box
  const scd = new THREE.Group();
  scd.add(mesh(box(0.08, 0.06, 0.05), MAT.white));
  for (let k = 0; k < 4; k++) scd.add(mesh(box(0.06, 0.004, 0.052), std("#9aa1a6"), 0, -0.018 + k * 0.012, 0));
  scd.position.set(-0.28, 0.32, 0.05);
  stake(-0.28, 0.05);
  g.add(scd);
  sensors.scd41 = scd;
  // NH3 electrochemical cell: black can with a mesh cap
  const nh3 = new THREE.Group();
  nh3.add(mesh(cyl(0.025, 0.025, 0.05, 18), MAT.black), mesh(cyl(0.02, 0.02, 0.006, 18), MAT.steel, 0, 0.028, 0));
  nh3.position.set(0.0, 0.33, -0.26);
  stake(0.0, -0.26);
  g.add(nh3);
  sensors.nh3_ec = nh3;
  for (const [x, z] of [[0.28, 0.0], [-0.28, 0.05], [0.0, -0.26]]) g.add(tube([[x, 0.3, z], [x * 0.5, 0.05, z * 0.5], [0, 0.05, 0.02], [0, 0.85, 0.06]], 0.005, MAT.cable));
  const ok = new Map();
  function update(t, { online = true, fallback = false, alarm = false, faults = {} } = {}) {
    const c = !online ? "#666a6e" : fallback ? "#ffb020" : "#22e06a";
    ledMat.emissive.set(c);
    ledMat.emissiveIntensity = online ? (fallback ? 0.6 + 0.6 * (Math.sin(t / 250) > 0) : 1.2) : 0.05;
    alarmMat.emissiveIntensity = alarm && online ? (Math.sin(t / 110) > 0 ? 3.0 : 0.25) : 0.0;
    for (const [type, grp] of Object.entries(sensors)) {
      const bad = !!faults[type];
      if (ok.get(type) === bad) continue;
      ok.set(type, bad);
      grp.traverse((o) => { if (o.isMesh) { if (!o.userData.mat) o.userData.mat = o.material; o.material = bad ? MAT.red : o.userData.mat; } });
    }
  }
  return { group: g, update };
}

// ---------------------------------------------------------------------------------------------
/** The worker: coveralls, boots, a cap; arms and legs swing while walking. Height ≈ 1.75 m. */
export function makeWorker() {
  const g = new THREE.Group();
  const suit = std("#2e6f5e", { roughness: 0.8 }), skin = std("#d9a77c", { roughness: 0.7 }), boot = std("#1e1e1e"), cap = std("#e0e3e5");
  const limb = (r, len, mat) => {
    const piv = new THREE.Group();
    const m = mesh(new THREE.CapsuleGeometry(r, len, 6, 12), mat, 0, -len / 2 - r, 0);
    piv.add(m);
    return piv;
  };
  const legL = limb(0.07, 0.68, suit), legR = limb(0.07, 0.68, suit);
  legL.position.set(0, 0.92, 0.1); legR.position.set(0, 0.92, -0.1);
  for (const l of [legL, legR]) l.add(mesh(box(0.24, 0.08, 0.11), boot, 0.05, -0.86, 0));
  const torso = mesh(new THREE.CapsuleGeometry(0.17, 0.38, 6, 16), suit, 0, 1.18, 0);
  torso.scale.set(0.8, 1, 1.15);
  const armL = limb(0.05, 0.5, suit), armR = limb(0.05, 0.5, suit);
  armL.position.set(0, 1.48, 0.25); armR.position.set(0, 1.48, -0.25);
  for (const a of [armL, armR]) a.add(mesh(new THREE.SphereGeometry(0.05, 10, 8), skin, 0, -0.66, 0));
  const head = mesh(new THREE.SphereGeometry(0.11, 18, 14), skin, 0, 1.68, 0);
  const capTop = mesh(new THREE.SphereGeometry(0.115, 18, 10, 0, Math.PI * 2, 0, Math.PI / 2), cap, 0, 1.71, 0);
  const brim = mesh(cyl(0.11, 0.11, 0.012, 18), cap, 0.08, 1.71, 0);
  brim.scale.set(1, 1, 0.9);
  const bucket = mesh(cyl(0.1, 0.08, 0.2, 16, true), MAT.galv, 0, -0.8, 0);
  armR.add(bucket);
  g.add(legL, legR, torso, armL, armR, head, capTop, brim);
  let ph = 0;
  function update(dt, walking) {
    ph = walking ? ph + dt * 7 : ph * 0.85;
    const s = Math.sin(ph) * (walking ? 0.55 : 0);
    legL.rotation.z = s; legR.rotation.z = -s;
    armL.rotation.z = -s * 0.8; armR.rotation.z = s * 0.5;
    torso.position.y = 1.18 + Math.abs(Math.sin(ph)) * (walking ? 0.03 : 0);
  }
  return { group: g, update };
}

// ---------------------------------------------------------------------------------------------
function colored(geo, hex) {
  const c = new THREE.Color(hex), n = geo.attributes.position.count, a = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) a.set([c.r, c.g, c.b], i * 3);
  geo.setAttribute("color", new THREE.BufferAttribute(a, 3));
  return geo;
}
function clean(geo) {          // only position, normal, color: mergeGeometries needs the same set
  for (const k of Object.keys(geo.attributes)) if (!["position", "normal", "color"].includes(k)) geo.deleteAttribute(k);
  return geo.index ? geo.toNonIndexed() : geo;
}

/** One chick (body, wings, head, eyes, beak, tail, legs) as a single geometry with vertex colours,
 *  facing +x. Drawn larger than life so it shows from the overview (each one stands for several). */
export function chickGeometry(L = 0.3) {
  const k = L / 0.3, parts = [];
  const add = (geo, hex, x, y, z, sx = 1, sy = 1, sz = 1, rz = 0) => {
    geo.scale(sx, sy, sz);
    if (rz) geo.rotateZ(rz);
    geo.translate(x, y, z);
    parts.push(clean(colored(geo, hex)));
  };
  add(new THREE.SphereGeometry(0.1, 16, 12), "#f3c63a", 0, 0.1, 0, 1.3, 0.95, 1.0);
  add(new THREE.SphereGeometry(0.06, 12, 8), "#e9b52c", -0.01, 0.11, 0.085, 1.4, 0.7, 0.35);
  add(new THREE.SphereGeometry(0.06, 12, 8), "#e9b52c", -0.01, 0.11, -0.085, 1.4, 0.7, 0.35);
  add(new THREE.SphereGeometry(0.065, 14, 10), "#f6cf48", 0.11, 0.19, 0);
  add(new THREE.SphereGeometry(0.011, 8, 6), "#1a1a1a", 0.155, 0.205, 0.035);
  add(new THREE.SphereGeometry(0.011, 8, 6), "#1a1a1a", 0.155, 0.205, -0.035);
  add(new THREE.ConeGeometry(0.02, 0.05, 8), "#e88a1e", 0.19, 0.18, 0, 1, 1, 1, -Math.PI / 2);
  add(new THREE.ConeGeometry(0.035, 0.06, 8), "#e9b52c", -0.14, 0.13, 0, 1, 1, 1, Math.PI / 2 + 0.5);
  add(new THREE.CylinderGeometry(0.007, 0.007, 0.06, 6), "#e88a1e", 0.01, 0.02, 0.035);
  add(new THREE.CylinderGeometry(0.007, 0.007, 0.06, 6), "#e88a1e", 0.01, 0.02, -0.035);
  const g = mergeGeometries(parts);
  g.scale(k, k, k);
  g.computeBoundingSphere();
  return g;
}

/** Pan feeder (red pan with a grill and a cone) on a drop tube, as one geometry. */
export function feederGeometry(dropH = 0.3) {
  const parts = [];
  const prof = [new THREE.Vector2(0.001, 0), new THREE.Vector2(0.15, 0.0), new THREE.Vector2(0.17, 0.05), new THREE.Vector2(0.16, 0.06), new THREE.Vector2(0.14, 0.02), new THREE.Vector2(0.001, 0.02)];
  parts.push(clean(colored(new THREE.LatheGeometry(prof, 24), "#c8382c")));
  const cone = new THREE.ConeGeometry(0.07, 0.12, 16); cone.translate(0, 0.08, 0); parts.push(clean(colored(cone, "#c8382c")));
  for (let k = 0; k < 8; k++) {
    const b = new THREE.BoxGeometry(0.006, 0.09, 0.006);
    b.translate(0.13, 0.08, 0); b.rotateY((k / 8) * Math.PI * 2);
    parts.push(clean(colored(b, "#8f2a22")));
  }
  const ring = new THREE.TorusGeometry(0.13, 0.006, 6, 24); ring.rotateX(Math.PI / 2); ring.translate(0, 0.125, 0);
  parts.push(clean(colored(ring, "#8f2a22")));
  const drop = new THREE.CylinderGeometry(0.025, 0.025, dropH, 10); drop.translate(0, 0.14 + dropH / 2, 0);
  parts.push(clean(colored(drop, "#c9ced2")));
  return mergeGeometries(parts);
}

/** Nipple drinker with its drip cup, hanging under the water line (y = 0 at the pipe). */
export function drinkerGeometry() {
  const parts = [];
  const body = new THREE.CylinderGeometry(0.012, 0.012, 0.05, 8); body.translate(0, -0.03, 0); parts.push(clean(colored(body, "#d64a3a")));
  const pin = new THREE.CylinderGeometry(0.003, 0.003, 0.03, 6); pin.translate(0, -0.07, 0); parts.push(clean(colored(pin, "#c0c6cb")));
  const arm = new THREE.BoxGeometry(0.004, 0.004, 0.05); arm.translate(0, -0.06, 0.025); parts.push(clean(colored(arm, "#c0c6cb")));
  const cup = new THREE.CylinderGeometry(0.025, 0.018, 0.018, 12); cup.translate(0, -0.085, 0.05); parts.push(clean(colored(cup, "#d64a3a")));
  return mergeGeometries(parts);
}

// ---------------------------------------------------------------------------------------------
/** A double door of galvanised sheet on a steel frame: two leaves hinged at the sides, handles,
 *  kick plates and a small window each. Opens (update(dt, open 0..1)) inwards, along -x local.
 *  Local frame: the door plane is x = 0, width along z, y = 0 at the floor. */
export function makeDoor(width = 2.4, height = 2.3) {
  const g = new THREE.Group();
  const fr = 0.08;
  g.add(mesh(box(0.12, height + fr, fr), MAT.steel, 0, (height + fr) / 2, -width / 2 - fr / 2));
  g.add(mesh(box(0.12, height + fr, fr), MAT.steel, 0, (height + fr) / 2, width / 2 + fr / 2));
  g.add(mesh(box(0.12, fr, width + 2 * fr), MAT.steel, 0, height + fr / 2, 0));
  g.add(mesh(box(0.14, 0.02, width + 2 * fr), MAT.steel, 0, 0.01, 0));            // threshold
  const sheet = std("#cfd5d9", { metalness: 0.55, roughness: 0.42 });
  const glass = std("#a9c9df", { transparent: true, opacity: 0.55, roughness: 0.1 });
  const leaves = [];
  for (const side of [-1, 1]) {
    const hinge = new THREE.Group();
    hinge.position.set(0, 0, side * width / 2);
    const w = width / 2 - 0.01, leaf = new THREE.Group();
    leaf.add(mesh(box(0.045, height - 0.02, w), sheet, 0, height / 2, -side * w / 2));
    for (let k = 1; k < 6; k++) leaf.add(mesh(box(0.05, 0.02, w - 0.06), MAT.galv, 0, k * (height / 6), -side * w / 2));  // ribs
    leaf.add(mesh(box(0.05, 0.25, w - 0.04), MAT.steel, 0, 0.14, -side * w / 2));      // kick plate
    leaf.add(mesh(box(0.05, 0.36, 0.3), glass, 0, height * 0.72, -side * w / 2));      // window
    leaf.add(mesh(box(0.07, 0.03, 0.12), MAT.black, -0.04, 1.05, -side * (w - 0.1)));   // handle
    leaf.add(mesh(box(0.07, 0.03, 0.12), MAT.black, 0.04, 1.05, -side * (w - 0.1)));
    for (const y of [0.25, height - 0.25]) leaf.add(mesh(cyl(0.02, 0.02, 0.12, 8), MAT.black, 0, y, 0));  // hinges
    hinge.add(leaf);
    g.add(hinge);
    leaves.push({ hinge, side });
  }
  let cur = 0;
  function update(dt, open) {
    cur += (open - cur) * Math.min(1, dt * 3);
    for (const l of leaves) l.hinge.rotation.y = l.side * cur * 1.45;
  }
  return { group: g, update };
}

// ---------------------------------------------------------------------------------------------
/** How big a bird is drawn at an age (metres, beak to tail). Real broilers are about 0.10 m at
 *  hatch and 0.40 m at 5 weeks; the viewer draws them about 1.5× so they read from far away. */
export function birdLength(age) {
  const t = Math.min(1, Math.max(0, age / 35));
  return 0.26 + 0.34 * (t * (2 - t));             // 0.26 m at hatch → 0.60 m at 5 weeks, fast early growth
}

/** A broiler at an age (days), one vertex-coloured geometry, facing +x, y = 0 at the feet.
 *  0–6 days: a round yellow chick in down; 6–20 days the white feathers come in (the down
 *  turns from yellow to white, the body grows longer, the wings and tail show); from about
 *  2 weeks a red comb and wattles grow. Length from birdLength(age). */
export function birdGeometry(age) {
  const sm = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
  const fe = sm(6, 20, age);                       // feathered: 0 yellow down → 1 white feathers
  const cb = sm(12, 32, age);                      // comb and wattles
  const plume = new THREE.Color("#f4c83c").lerp(new THREE.Color("#f6f4ee"), fe);
  const plumeDark = new THREE.Color("#e2ae2a").lerp(new THREE.Color("#e4e1d8"), fe);
  const hex = (c) => "#" + c.getHexString();
  const parts = [];
  const add = (geo, color, x, y, z, sx = 1, sy = 1, sz = 1, rz = 0, rx = 0) => {
    geo.scale(sx, sy, sz); if (rx) geo.rotateX(rx); if (rz) geo.rotateZ(rz); geo.translate(x, y, z);
    parts.push(clean(colored(geo, color)));
  };
  // proportions in a unit bird 0.3 long: chicks are round with a big head, broilers long and deep-bodied
  const bodyL = 1.25 + 0.4 * fe, bodyH = 0.95 + 0.12 * fe, bodyW = 1.0 + 0.22 * fe;
  const headR = 0.066 - 0.018 * fe, legL = 0.045 + 0.005 * fe;
  const by = legL + 0.085;                          // body centre height
  add(new THREE.SphereGeometry(0.1, 20, 14), hex(plume), 0, by, 0, bodyL, bodyH, bodyW);
  add(new THREE.SphereGeometry(0.075, 16, 12), hex(plume), 0.06, by + 0.02, 0, 1.15, 1.05, 1.15);   // breast
  for (const s of [-1, 1]) {                                                                        // folded wings
    add(new THREE.SphereGeometry(0.065, 14, 10), hex(plumeDark), -0.02 - 0.01 * fe, by + 0.01, s * (0.088 + 0.012 * fe), 1.5 + 0.4 * fe, 0.75, 0.32, -0.12 * fe);
  }
  // tail: a soft tuft for chicks, short feathers fanned up for broilers
  add(new THREE.ConeGeometry(0.035 + 0.01 * fe, 0.06 + 0.04 * fe, 10), hex(plumeDark), -0.13 - 0.04 * fe, by + 0.03 + 0.02 * fe, 0, 1, 1, 0.7 + 0.2 * fe, Math.PI / 2 + 0.55 + 0.35 * fe);
  // neck and head
  const hx = 0.105 + 0.03 * fe, hy = by + 0.085 + 0.03 * fe;
  add(new THREE.CylinderGeometry(0.035, 0.05, 0.08, 10), hex(plume), hx - 0.03, hy - 0.05, 0, 1, 1, 1, -0.45);
  add(new THREE.SphereGeometry(headR, 16, 12), hex(plume), hx, hy, 0);
  for (const s of [-1, 1]) {
    add(new THREE.SphereGeometry(0.011, 8, 6), "#151515", hx + headR * 0.6, hy + 0.012, s * headR * 0.62);
    add(new THREE.SphereGeometry(0.004, 6, 4), "#ffffff", hx + headR * 0.68, hy + 0.016, s * headR * 0.66);
  }
  const beakX = hx + headR * 0.95;
  add(new THREE.ConeGeometry(0.016 + 0.003 * fe, 0.04, 8), "#e9a43a", beakX + 0.012, hy - 0.006, 0, 1, 1, 0.8, -Math.PI / 2 - 0.15);
  if (cb > 0.02) {                                                                                 // comb and wattles
    for (let k = 0; k < 5; k++) {
      const a = (k - 2) * 0.32, r = (0.012 + 0.004 * (2 - Math.abs(k - 2))) * cb;
      add(new THREE.SphereGeometry(r, 8, 6), "#d8352a", hx + Math.sin(a) * headR * 0.75, hy + headR * 0.95 + r * 0.5, 0, 1, 1.4, 0.55);
    }
    for (const s of [-1, 1]) add(new THREE.SphereGeometry(0.012 * cb, 8, 6), "#d8352a", beakX - 0.004, hy - headR * 0.8, s * 0.008, 0.8, 1.5, 0.6);
  }
  // legs and toes (yellow shanks)
  for (const s of [-1, 1]) {
    const lx = 0.01, lz = s * 0.04;
    add(new THREE.CylinderGeometry(0.007 + 0.006 * fe, 0.007 + 0.006 * fe, legL + 0.03, 6), "#e8a93a", lx, (legL + 0.03) / 2, lz);
    for (const a of [-0.5, 0, 0.5]) {
      const toe = new THREE.CylinderGeometry(0.004 + 0.002 * fe, 0.004 + 0.002 * fe, 0.04, 5);
      toe.rotateZ(Math.PI / 2); toe.rotateY(a); toe.translate(lx + 0.018 * Math.cos(a), 0.004, lz - 0.018 * Math.sin(a));
      parts.push(clean(colored(toe, "#e0a038")));
    }
  }
  const g = mergeGeometries(parts);
  const k = birdLength(age) / 0.3;
  g.scale(k, k, k);
  g.computeBoundingSphere();
  return g;
}
