// The farm around the house: decoration only (no simulation behind it).
// A small Syrian/Jordanian broiler farm: open land with low hills, olive groves, a gravel yard
// and a road to the east door, a feed silo, a generator room, a farmhouse, a stone boundary wall,
// a water tower, cypress trees along the road, a soft sky with clouds and distance haze.
// Coordinates: three.js world; the house runs along x from opts.houseX[0] to houseX[1] (its east end at x = 30,
// where the road, silo and power line meet it), 12 m along z, centred on z = 0.
import * as THREE from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

const rnd = (() => { let s = 20261213; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296); })();
const std = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.9, metalness: 0, ...o });

function canvasTex(size, draw, repeat = 1) {
  const c = document.createElement("canvas"); c.width = c.height = size;
  draw(c.getContext("2d"), size);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(repeat, repeat);
  t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8;
  return t;
}
function speckle(g, n, size, colors, rmin, rmax) {
  for (let i = 0; i < n; i++) {
    g.fillStyle = colors[(rnd() * colors.length) | 0];
    const r = rmin + rnd() * (rmax - rmin);
    g.beginPath(); g.arc(rnd() * size, rnd() * size, r, 0, 7); g.fill();
  }
}

// gentle hills, flat near the house so nothing floats
function heightAt(x, z) {
  const d = Math.max(0, Math.hypot(x / 1.4, z) - 55);
  const k = Math.min(1, d / 60);
  const h = Math.sin(x * 0.021 + 1.3) * Math.cos(z * 0.017) * 6 + Math.sin(x * 0.047 + z * 0.031) * 2.5 + Math.cos(z * 0.06 - x * 0.012) * 1.5;
  return (h + 4) * k * k;
}

function trunkAndCrown(trunkH, trunkR, crown, crownColor, trunkColor = "#6b5236") {
  // one merged, vertex-coloured geometry for instancing
  const parts = [];
  const paint = (geo, hex) => {
    const c = new THREE.Color(hex), n = geo.attributes.position.count, a = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) { const v = 0.88 + 0.24 * rnd(); a[3 * i] = c.r * v; a[3 * i + 1] = c.g * v; a[3 * i + 2] = c.b * v; }
    geo.setAttribute("color", new THREE.BufferAttribute(a, 3));
    return geo.index ? geo.toNonIndexed() : geo;
  };
  const tr = new THREE.CylinderGeometry(trunkR * 0.7, trunkR, trunkH, 7); tr.translate(0, trunkH / 2, 0);
  parts.push(paint(tr, trunkColor));
  for (const [x, y, z, r, sy] of crown) {
    const g = new THREE.IcosahedronGeometry(r, 1); g.scale(1, sy, 1); g.translate(x, y, z);
    parts.push(paint(g, crownColor));
  }
  for (const p of parts) { for (const k of Object.keys(p.attributes)) if (!["position", "normal", "color"].includes(k)) p.deleteAttribute(k); }
  return mergeGeometries(parts);
}

export function buildEnvironment(scene, renderer, opts = {}) {
  const env = new THREE.Group(); env.name = "Environment";
  const [hx0, hx1] = opts.houseX || [-30, 30];
  const houseHalf = { x0: hx0 - 1, x1: hx1 + 1, z: 7 };

  // ---- sky: gradient dome, sun, haze ----
  const skyGeo = new THREE.SphereGeometry(520, 32, 16);
  const skyMat = new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false, fog: false,
    uniforms: { top: { value: new THREE.Color("#5f9fd8") }, mid: { value: new THREE.Color("#b9d6ee") }, bottom: { value: new THREE.Color("#efe6d2") } },
    vertexShader: "varying vec3 vP; void main(){ vP = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }",
    fragmentShader: "uniform vec3 top; uniform vec3 mid; uniform vec3 bottom; varying vec3 vP; void main(){ float h = vP.y; vec3 c = h > 0.12 ? mix(mid, top, smoothstep(0.12, 0.7, h)) : mix(bottom, mid, smoothstep(-0.05, 0.12, h)); gl_FragColor = vec4(c, 1.0); }",
  });
  env.add(new THREE.Mesh(skyGeo, skyMat));
  scene.background = new THREE.Color("#cfe0ee");
  scene.fog = new THREE.Fog("#dfe6e6", 140, 430);

  // clouds: soft flat puffs high up
  const cloudTex = canvasTex(256, (g, s) => {
    const gr = g.createRadialGradient(s / 2, s / 2, 4, s / 2, s / 2, s / 2);
    gr.addColorStop(0, "rgba(255,255,255,0.95)"); gr.addColorStop(0.6, "rgba(255,255,255,0.45)"); gr.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = gr; g.fillRect(0, 0, s, s);
  });
  const cloudMat = new THREE.SpriteMaterial({ map: cloudTex, transparent: true, depthWrite: false, fog: false, opacity: 0.85 });
  const clouds = new THREE.Group();
  for (let i = 0; i < 16; i++) {
    const cx = (rnd() - 0.5) * 700, cz = (rnd() - 0.5) * 700, cy = 110 + rnd() * 60;
    for (let k = 0; k < 6; k++) {
      const sp = new THREE.Sprite(cloudMat);
      sp.position.set(cx + (rnd() - 0.5) * 50, cy + (rnd() - 0.5) * 6, cz + (rnd() - 0.5) * 25);
      const sc = 30 + rnd() * 40; sp.scale.set(sc, sc * 0.45, 1);
      clouds.add(sp);
    }
  }
  env.add(clouds);

  // ---- ground: grass and dry soil, hills ----
  const grassTex = canvasTex(512, (g, s) => {
    g.fillStyle = "#8fa65a"; g.fillRect(0, 0, s, s);
    speckle(g, 9000, s, ["#7f9a4c", "#9cb062", "#a9b56c", "#86a052", "#b5ad6e", "#768f45"], 0.6, 2.2);
    speckle(g, 260, s, ["rgba(170,150,95,.35)", "rgba(120,140,70,.35)"], 6, 18);
  }, 60);
  const ground = new THREE.PlaneGeometry(900, 900, 160, 160);
  ground.rotateX(-Math.PI / 2);
  const gp = ground.attributes.position;
  for (let i = 0; i < gp.count; i++) gp.setY(i, heightAt(gp.getX(i), gp.getZ(i)) - 0.1);
  ground.computeVertexNormals();
  const groundMesh = new THREE.Mesh(ground, std("#ffffff", { map: grassTex }));
  groundMesh.receiveShadow = true;
  env.add(groundMesh);

  // gravel yard around the house and a dirt road from the east door to the gate
  const gravelTex = canvasTex(256, (g, s) => {
    g.fillStyle = "#c9bea6"; g.fillRect(0, 0, s, s);
    speckle(g, 5000, s, ["#b8ab90", "#d8cdb5", "#a99c82", "#e2d8c3", "#9c917c"], 0.5, 1.8);
  }, 1);
  const yard = (w, d, x, z, rep) => {
    const t = gravelTex.clone(); t.needsUpdate = true; t.repeat.set(w / 4, d / 4);
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, d), std("#ffffff", { map: t, roughness: 1 }));
    m.rotation.x = -Math.PI / 2; m.position.set(x, -0.07, z); m.receiveShadow = true; env.add(m);
    return m;
  };
  yard(hx1 - hx0 + 12, 26, (hx0 + hx1) / 2, 0);
  yard(48, 7, 59, 0);                                      // road east, to the gate
  yard(16, 14, 44, 18);                                    // yard by the silo and generator
  yard(18, 16, 78, 24);                                    // farmhouse yard

  // ---- buildings and farm equipment ----
  const block = std("#d9d2c3"), stone = std("#c8b89a"), sheet = std("#b9c0c4", { metalness: 0.6, roughness: 0.4 });
  const rust = std("#9a5b3c"), green = std("#4f6d4a"), dark = std("#3b3b3b", { metalness: 0.5, roughness: 0.5 });
  const add = (geo, mat, x, y, z, ry = 0) => { const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); m.rotation.y = ry; m.castShadow = m.receiveShadow = true; env.add(m); return m; };

  // feed silo: galvanised bin on legs, cone bottom, ladder, auger into the house
  {
    const x = 38, z = 14, r = 2.2, h = 6.5, legH = 2.4;
    add(new THREE.CylinderGeometry(r, r, h, 28, 1, true), sheet, x, legH + 1.6 + h / 2, z);
    for (let k = 0; k < 7; k++) add(new THREE.TorusGeometry(r + 0.02, 0.035, 6, 32), sheet, x, legH + 1.6 + (k + 0.5) * (h / 7), z).rotation.x = Math.PI / 2;
    add(new THREE.ConeGeometry(r, 1.6, 28, 1, true), sheet, x, legH + 0.8, z).rotation.x = Math.PI;
    add(new THREE.ConeGeometry(r * 1.02, 1.3, 28), sheet, x, legH + 1.6 + h + 0.65, z);
    for (let k = 0; k < 4; k++) { const a = k * Math.PI / 2 + Math.PI / 4; add(new THREE.CylinderGeometry(0.08, 0.08, legH + 1.6, 6), dark, x + Math.cos(a) * r * 0.92, (legH + 1.6) / 2, z + Math.sin(a) * r * 0.92); }
    for (let k = 0; k < 2; k++) add(new THREE.BoxGeometry(0.05, h + 2, 0.05), dark, x + r + 0.12, legH + 1.6 + h / 2 - 0.5, z + (k ? 0.22 : -0.22));
    for (let y = legH; y < legH + h + 1.6; y += 0.35) add(new THREE.BoxGeometry(0.05, 0.04, 0.44), dark, x + r + 0.12, y, z);
    const aug = add(new THREE.CylinderGeometry(0.12, 0.12, 13, 10), sheet, x - 6.2, legH - 0.2, z - 3.6);
    aug.rotation.z = Math.PI / 2 - 0.06; aug.rotation.y = -0.5;
    add(new THREE.CylinderGeometry(0.3, 0.3, 0.3, 12), dark, x, legH - 0.3, z);
  }
  // generator room: block walls, sheet roof, exhaust pipe, door, diesel tank
  {
    const x = 47, z = 18;
    add(new THREE.BoxGeometry(5, 2.8, 4), block, x, 1.4, z);
    add(new THREE.BoxGeometry(5.6, 0.12, 4.6), sheet, x, 2.92, z).rotation.x = 0.06;
    add(new THREE.BoxGeometry(1.0, 2.0, 0.06), green, x - 1.2, 1.0, z - 2.02);
    add(new THREE.BoxGeometry(1.2, 0.5, 0.06), std("#556", { metalness: 0.3 }), x + 1.2, 2.0, z - 2.02);
    add(new THREE.CylinderGeometry(0.09, 0.09, 1.8, 8), dark, x + 2.0, 3.5, z + 1.2);
    const dt = add(new THREE.CylinderGeometry(0.6, 0.6, 2.2, 18), std("#c94f2d", { roughness: 0.6 }), x + 3.8, 0.9, z + 0.5);
    dt.rotation.z = Math.PI / 2;
    for (const dx of [-0.8, 0.8]) add(new THREE.BoxGeometry(0.12, 0.35, 1.0), dark, x + 3.8 + dx, 0.18, z + 0.5);
  }
  // farmhouse: stone walls, flat roof with parapet, water tanks on the roof (common in the region)
  {
    const x = 80, z = 26;
    add(new THREE.BoxGeometry(11, 3.4, 8), stone, x, 1.7, z);
    add(new THREE.BoxGeometry(11.4, 0.3, 8.4), std("#bfae8e"), x, 3.55, z);
    for (const [w, d, dx, dz] of [[11.4, 0.2, 0, 4.1], [11.4, 0.2, 0, -4.1], [0.2, 8.4, 5.6, 0], [0.2, 8.4, -5.6, 0]]) add(new THREE.BoxGeometry(w, 0.6, d), std("#bfae8e"), x + dx, 3.95, z + dz);
    add(new THREE.BoxGeometry(1.1, 2.2, 0.08), std("#6a4a2e"), x - 2, 1.1, z - 4.02);
    for (const dx of [1.2, 3.6]) {
      add(new THREE.BoxGeometry(1.2, 1.1, 0.06), std("#89a7bd", { metalness: 0.2, roughness: 0.2 }), x + dx, 1.9, z - 4.02);
      for (let k = -1; k <= 1; k++) add(new THREE.BoxGeometry(0.03, 1.1, 0.08), dark, x + dx + k * 0.4, 1.9, z - 4.05);
    }
    for (const dx of [-3, -1.6]) add(new THREE.CylinderGeometry(0.55, 0.55, 1.2, 18), std("#f1f1ee"), x + dx, 4.5, z + 2);
    add(new THREE.CylinderGeometry(0.06, 0.06, 1.6, 6), dark, x + 4, 4.6, z + 2.5);
    add(new THREE.BoxGeometry(1.3, 0.05, 0.8), std("#2e4a7a", { metalness: 0.4, roughness: 0.3 }), x + 4, 5.4, z + 2.5).rotation.x = -0.5;
  }
  // water tower: steel legs, a tank on top, ladder
  {
    const x = -44, z = 16, legH = 8;
    for (let k = 0; k < 4; k++) { const a = k * Math.PI / 2 + Math.PI / 4; const l = add(new THREE.CylinderGeometry(0.1, 0.12, legH, 6), dark, x + Math.cos(a) * 1.4, legH / 2, z + Math.sin(a) * 1.4); l.rotation.set(Math.sin(a) * 0.05, 0, -Math.cos(a) * 0.05); }
    for (const y of [2.5, 5.2]) add(new THREE.TorusGeometry(1.45, 0.04, 6, 4), dark, x, y, z).rotation.set(Math.PI / 2, 0, Math.PI / 4);
    add(new THREE.CylinderGeometry(1.9, 1.9, 2.6, 24), std("#e9ece9", { roughness: 0.6 }), x, legH + 1.3, z);
    add(new THREE.ConeGeometry(2.0, 0.6, 24), std("#3d6fa0", { roughness: 0.6 }), x, legH + 2.9, z);
    add(new THREE.CylinderGeometry(0.06, 0.06, legH, 6), sheet, x + 1.3, legH / 2, z - 1.2);
  }
  // stone boundary wall with a gate on the road
  {
    const W = 200, D = 90, cx = 10, cz = 6, gate = { x: cx + W / 2, z: 0, w: 6 };
    const seg = (x0, z0, x1, z1) => {
      const L = Math.hypot(x1 - x0, z1 - z0);
      const m = add(new THREE.BoxGeometry(L, 1.1, 0.45), stone, (x0 + x1) / 2, 0.55, (z0 + z1) / 2);
      m.rotation.y = -Math.atan2(z1 - z0, x1 - x0);
      add(new THREE.BoxGeometry(L, 0.08, 0.55), std("#b7a684"), (x0 + x1) / 2, 1.14, (z0 + z1) / 2).rotation.y = m.rotation.y;
    };
    const x0 = cx - W / 2, x1 = cx + W / 2, z0 = cz - D / 2, z1 = cz + D / 2;
    seg(x0, z0, x1, z0); seg(x0, z1, x1, z1); seg(x0, z0, x0, z1);
    seg(x1, z0, x1, gate.z - gate.w / 2); seg(x1, gate.z + gate.w / 2, x1, z1);
    for (const s of [-1, 1]) {
      add(new THREE.BoxGeometry(0.8, 2.0, 0.8), stone, x1, 1.0, gate.z + s * (gate.w / 2 + 0.4));
      const leaf = add(new THREE.BoxGeometry(0.06, 1.5, gate.w / 2 - 0.1), green, x1 + 0.3 + 1.2, 0.85, gate.z + s * (gate.w / 4 + 0.6));
      leaf.rotation.y = s * 0.9;
    }
  }

  // ---- trees: olive groves, cypress along the road, a few pines; instanced ----
  const trees = [];
  const occupied = (x, z, pad) => (x > houseHalf.x0 - pad && x < houseHalf.x1 + pad && Math.abs(z) < houseHalf.z + pad + 6) ||
    (x > 30 && x < 92 && Math.abs(z) < 5 + pad) || (Math.hypot(x - 38, z - 14) < 6 + pad) || (Math.hypot(x - 47, z - 18) < 6 + pad) ||
    (Math.hypot(x - 80, z - 26) < 10 + pad) || (Math.hypot(x + 44, z - 16) < 4 + pad);
  const olive = trunkAndCrown(1.3, 0.16, [[0, 2.1, 0, 1.4, 0.75], [0.8, 2.4, 0.3, 1.0, 0.7], [-0.7, 2.3, -0.4, 1.05, 0.7], [0.1, 2.9, -0.2, 0.9, 0.7]], "#7d8f5a", "#6e5a43");
  const cypress = trunkAndCrown(0.8, 0.12, [[0, 3.4, 0, 0.9, 3.1], [0, 5.6, 0, 0.6, 2.4]], "#3f5a37");
  const pine = trunkAndCrown(2.4, 0.2, [[0, 4.2, 0, 2.2, 0.55], [0.6, 4.8, 0.4, 1.6, 0.5], [-0.5, 4.6, -0.4, 1.7, 0.5]], "#4d6a3e");
  const place = (geo, list, scaleMin, scaleMax) => {
    const im = new THREE.InstancedMesh(geo, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.85, flatShading: true }), list.length);
    const d = new THREE.Object3D();
    list.forEach(([x, z], i) => { d.position.set(x, heightAt(x, z) - 0.05, z); d.rotation.y = rnd() * 6.28; d.scale.setScalar(scaleMin + rnd() * (scaleMax - scaleMin)); d.updateMatrix(); im.setMatrixAt(i, d.matrix); });
    im.castShadow = true; im.receiveShadow = true;
    env.add(im); trees.push(im);
  };
  const olives = [];
  for (const [gx, gz, nx, nz] of [[-80, -36, 9, 4], [-75, 32, 8, 3], [20, -40, 12, 3], [110, -30, 6, 6], [-150, -10, 6, 10], [140, 50, 7, 5]]) {
    for (let i = 0; i < nx; i++) for (let j = 0; j < nz; j++) {
      const x = gx + i * 7 + (rnd() - 0.5) * 1.5, z = gz + j * 7 + (rnd() - 0.5) * 1.5;
      if (!occupied(x, z, 3)) olives.push([x, z]);
    }
  }
  place(olive, olives, 0.85, 1.25);
  const cyp = [];
  for (let x = 36; x < 108; x += 6) for (const s of [-1, 1]) cyp.push([x, s * 6.5]);
  for (let z = -38; z < 50; z += 8) cyp.push([-92, z]);
  place(cypress, cyp, 0.85, 1.15);
  const pines = [];
  for (let i = 0; i < 140; i++) {
    const a = rnd() * 6.28, r = 150 + rnd() * 220, x = Math.cos(a) * r * 1.3, z = Math.sin(a) * r;
    pines.push([x, z]);
  }
  place(pine, pines, 1.0, 1.8);

  // shrubs and stones scattered in the grass
  const shrub = trunkAndCrown(0.05, 0.03, [[0, 0.35, 0, 0.5, 0.65], [0.35, 0.3, 0.2, 0.35, 0.6]], "#76884d");
  const shrubs = [];
  for (let i = 0; i < 260; i++) { const x = (rnd() - 0.5) * 300, z = (rnd() - 0.5) * 220; if (!occupied(x, z, 2)) shrubs.push([x, z]); }
  place(shrub, shrubs, 0.7, 1.6);
  const rock = new THREE.DodecahedronGeometry(0.4, 0);
  const rocks = new THREE.InstancedMesh(rock, std("#a69e8e"), 120);
  { const d = new THREE.Object3D(); for (let i = 0; i < 120; i++) { let x, z; do { x = (rnd() - 0.5) * 260; z = (rnd() - 0.5) * 200; } while (occupied(x, z, 2)); d.position.set(x, heightAt(x, z), z); d.rotation.set(rnd() * 3, rnd() * 3, rnd() * 3); d.scale.set(0.5 + rnd(), 0.3 + rnd() * 0.5, 0.5 + rnd()); d.updateMatrix(); rocks.setMatrixAt(i, d.matrix); } }
  env.add(rocks);

  // power poles along the road with a sagging line to the house (power cuts are part of the story)
  {
    const pts = [[100, -9], [80, -9], [60, -9], [40, -9]];
    const topY = 7;
    pts.forEach(([x, z]) => {
      add(new THREE.CylinderGeometry(0.13, 0.17, topY, 8), std("#6d5a45"), x, topY / 2, z);
      add(new THREE.BoxGeometry(0.1, 0.1, 1.6), std("#6d5a45"), x, topY - 0.4, z);
    });
    const wire = std("#222", { roughness: 0.6 });
    for (let k = 0; k < pts.length - 1; k++) for (const dz of [-0.7, 0.7]) {
      const [xa, za] = pts[k], [xb, zb] = pts[k + 1];
      const curve = new THREE.QuadraticBezierCurve3(new THREE.Vector3(xa, topY - 0.35, za + dz), new THREE.Vector3((xa + xb) / 2, topY - 1.1, za + dz), new THREE.Vector3(xb, topY - 0.35, zb + dz));
      env.add(new THREE.Mesh(new THREE.TubeGeometry(curve, 16, 0.015, 4), wire));
    }
    const c = new THREE.QuadraticBezierCurve3(new THREE.Vector3(40, topY - 0.35, -9.7), new THREE.Vector3(35, topY - 1.6, -8.5), new THREE.Vector3(30.2, 3.6, -6.2));
    env.add(new THREE.Mesh(new THREE.TubeGeometry(c, 16, 0.015, 4), wire));
  }

  scene.add(env);
  let t = 0;
  return {
    group: env,
    update(dt) { t += dt; clouds.position.x = Math.sin(t * 0.01) * 30 + t * 0.4 % 200; },
  };
}
