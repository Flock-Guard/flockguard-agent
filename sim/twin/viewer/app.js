// FlockGuard digital twin viewer: draws the simulated section live.
// Data comes from server.py as Server-Sent Events (sim state, gateway readings);
// controls go back as POST /api/control and /api/cmd.
"use strict";

const $ = (id) => document.getElementById(id);
const DEV = { fan: "المراوح", curtain: "الستارة", heater: "السخان", mist: "الرذاذ", alarm: "الإنذار" };
const COLORS = { agent: "#2a78d6", manual: "#8b5cf6", thermo: "#0ca30c" };

let S = null;              // latest sim state
let layer = "temp";
let lastStateAt = 0;
let hist = [];             // gateway readings with sim time
let heatDirty = true;
const heatCanvas = document.createElement("canvas");

// ---------- colour scales ----------
function layers() {
  const t = S ? S.target_temp : 24;
  return {
    temp: { label: "الحرارة", unit: "°م", dom: [t - 8, t + 8], stops: ["#2a78d6", "#f5f5f2", "#d9480f"],
            marks: [[t - 1.5, "النطاق"], [t + 1.5, ""]], dp: 1 },
    rh:   { label: "الرطوبة", unit: "%", dom: [20, 100], stops: ["#f7fafd", "#5b9bd5", "#0b3d7a"],
            marks: [[70, "حد الرذاذ"]], dp: 0 },
    co2:  { label: "CO₂", unit: "ppm", dom: [400, 4000], stops: ["#f6f3fb", "#9c7bc4", "#3f1a6b"],
            marks: [[3500, "الحد"]], dp: 0 },
    nh3:  { label: "الأمونيا", unit: "ppm", dom: [0, 30], stops: ["#fffbea", "#f59f00", "#6b3200"],
            marks: [[20, "الحد"]], dp: 1 },
  };
}
const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
function colorAt(L, v) {
  let f = (v - L.dom[0]) / (L.dom[1] - L.dom[0]);
  f = Math.max(0, Math.min(1, f)) * (L.stops.length - 1);
  const i = Math.min(L.stops.length - 2, Math.floor(f));
  const a = hex(L.stops[i]), b = hex(L.stops[i + 1]), k = f - i;
  return a.map((x, j) => Math.round(x + (b[j] - x) * k));
}
const fmt = (v, dp = 1) => (v === null || v === undefined ? "—" : Number(v).toFixed(dp));

// ---------- stream ----------
function connect() {
  const es = new EventSource("/api/stream");
  es.onmessage = (m) => {
    const e = JSON.parse(m.data);
    if (e.kind === "state") {
      if (S && e.data.t < S.t - 1) hist = [];        // simulation was reset
      const first = !S;
      S = e.data;
      lastStateAt = Date.now();
      heatDirty = true;
      if (first) initControls();
      renderPanels();
    } else if (e.kind === "mockup") {
      renderMockup(e.data);
      window.dispatchEvent(new CustomEvent("mockup-state", { detail: e.data }));
    } else if (e.kind === "worker") {
      workerLog(e.data);
      (window.MK_WORKER = window.MK_WORKER || []).push(e.data);   // the 3D module may load after these
      window.dispatchEvent(new CustomEvent("mockup-worker", { detail: e.data }));
    } else if (e.kind === "readings" && S) {
      hist.push({ t: S.t, ...e.data });
      if (hist.length > 2000) hist.shift();
      drawChart();
    }
  };
}
setInterval(() => {
  const ok = Date.now() - lastStateAt < 3000;
  $("live").className = "live " + (ok ? "ok" : "bad");
  $("liveText").textContent = ok ? (S && S.paused ? "متوقفة مؤقتاً" : "مباشر") : "لا اتصال بالمحاكاة";
}, 1000);

// ---------- map ----------
const map = $("map"), ctx = map.getContext("2d");
const PAD = { l: 70, r: 70, t: 46, b: 46 };
let geo = null;

function layout() {
  if (!S) return;
  const dpr = window.devicePixelRatio || 1;
  const W = map.clientWidth;
  const [Lm, Wm] = S.layout.size;
  const scale = (W - PAD.l - PAD.r) / Lm;
  const H = Wm * scale + PAD.t + PAD.b;
  if (map.width !== Math.round(W * dpr) || map.height !== Math.round(H * dpr)) {
    map.width = Math.round(W * dpr);
    map.height = Math.round(H * dpr);
    map.style.height = H + "px";
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  geo = { W, H, scale, Lm, Wm, X: (m) => PAD.l + m * scale, Y: (m) => PAD.t + (Wm - m) * scale };
}

function drawHeat() {
  const { nx, ny } = S.grid;
  heatCanvas.width = nx;
  heatCanvas.height = ny;
  const hc = heatCanvas.getContext("2d");
  const img = hc.createImageData(nx, ny);
  const L = layers()[layer];
  const f = S.fields[layer];
  for (let j = 0; j < ny; j++) {
    for (let i = 0; i < nx; i++) {
      const [r, g, b] = colorAt(L, f[j][i]);
      const k = ((ny - 1 - j) * nx + i) * 4;
      img.data[k] = r; img.data[k + 1] = g; img.data[k + 2] = b; img.data[k + 3] = 255;
    }
  }
  hc.putImageData(img, 0, 0);
  heatDirty = false;
}

let fanPhase = 0, lastFrame = performance.now();
function frame(now) {
  const dt = Math.min(0.1, (now - lastFrame) / 1000);
  lastFrame = now;
  if (S) {
    layout();
    if (heatDirty) drawHeat();
    fanPhase += dt * (S.paused ? 0 : (S.devices.actual.fan / 100) * 14);
    drawMap();
  }
  requestAnimationFrame(frame);
}

function drawMap() {
  const { W, H, scale, Lm, Wm, X, Y } = geo;
  const a = S.devices.actual, lay = S.layout;
  ctx.clearRect(0, 0, W, H);
  ctx.font = "12px Segoe UI, Tahoma, sans-serif";
  ctx.textBaseline = "middle";

  // field
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(heatCanvas, X(0), Y(Wm), Lm * scale, Wm * scale);

  // airflow arrows
  const { nx, ny, cell_m } = S.grid;
  ctx.strokeStyle = "rgba(20,30,30,.55)";
  ctx.fillStyle = "rgba(20,30,30,.55)";
  ctx.lineWidth = 1.3;
  for (let j = 1; j < ny; j += 2) {
    for (let i = 1; i < nx; i += 2) {
      const u = S.flow.u[j][i], v = S.flow.v[j][i];
      const sp = Math.hypot(u, v);
      if (sp < 0.002) continue;
      const len = Math.min(1.7, 0.35 + Math.log1p(sp * 40) * 0.45) * cell_m * scale;
      const cx = X((i + 0.5) * cell_m), cy = Y((j + 0.5) * cell_m);
      const ux = u / sp, uy = -v / sp;
      const x0 = cx - ux * len / 2, y0 = cy - uy * len / 2, x1 = cx + ux * len / 2, y1 = cy + uy * len / 2;
      ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x1 - ux * 6 - uy * 3.5, y1 - uy * 6 + ux * 3.5);
      ctx.lineTo(x1 - ux * 6 + uy * 3.5, y1 - uy * 6 - ux * 3.5);
      ctx.fill();
    }
  }

  // wet spot
  if (S.wet_spot) {
    const [wx, wy] = lay.wet_spot.xy, s = lay.wet_spot.size;
    ctx.setLineDash([5, 4]); ctx.strokeStyle = "#6b3200"; ctx.lineWidth = 1.6;
    ctx.strokeRect(X(wx - s / 2), Y(wy + s / 2), s * scale, s * scale);
    ctx.setLineDash([]);
    label("فرشة رطبة", X(wx), Y(wy + s / 2) - 9, "#6b3200");
  }

  // heater
  const [hx, hy] = lay.heater.xy, hr = lay.heater.r * scale;
  if (a.heater > 0.02) {
    const g = ctx.createRadialGradient(X(hx), Y(hy), 2, X(hx), Y(hy), hr * 1.6);
    g.addColorStop(0, `rgba(235,104,52,${0.25 + 0.5 * a.heater})`);
    g.addColorStop(1, "rgba(235,104,52,0)");
    ctx.fillStyle = g;
    ctx.beginPath(); ctx.arc(X(hx), Y(hy), hr * 1.6, 0, 7); ctx.fill();
  }
  ctx.strokeStyle = "#c2410c"; ctx.lineWidth = 1.5;
  ctx.beginPath(); ctx.arc(X(hx), Y(hy), hr * 0.45, 0, 7); ctx.stroke();
  label(`سخان ${a.heater > 0.02 ? Math.round(a.heater * 100) + "%" : "مطفأ"}`, X(hx), Y(hy), "#7c2d12");

  // mist line
  const my = Y(lay.mist.y), mx0 = X(lay.mist.x0), mx1 = X(lay.mist.x1);
  ctx.setLineDash([3, 5]); ctx.strokeStyle = "#1c5d99"; ctx.lineWidth = 1.4;
  ctx.beginPath(); ctx.moveTo(mx0, my); ctx.lineTo(mx1, my); ctx.stroke(); ctx.setLineDash([]);
  if (a.mist > 0) {
    ctx.fillStyle = "rgba(42,120,214,.55)";
    for (let k = 0; k < 70; k++) {
      const x = mx0 + Math.random() * (mx1 - mx0), y = my + (Math.random() - 0.5) * 26;
      ctx.beginPath(); ctx.arc(x, y, 1.6, 0, 7); ctx.fill();
    }
  }
  label(a.mist > 0 ? "رذاذ يعمل" : "خط الرذاذ", mx0 + 34, my - 11, "#1c5d99");

  // walls: curtains top (north) and bottom (south), west inlets, east fans
  const open = a.curtain / 100;
  for (const yy of [Y(Wm) - 5, Y(0) + 5]) {
    ctx.fillStyle = `rgba(110,98,74,${0.9 - 0.75 * open})`;
    ctx.fillRect(X(0), yy - 4, Lm * scale, 8);
  }
  label(`ستارة شمالية ${Math.round(a.curtain)}%`, X(Lm / 2), Y(Wm) - 22, "#4a4232");
  label(`ستارة جنوبية ${Math.round(a.curtain)}%`, X(Lm / 2), Y(0) + 24, "#4a4232");
  ctx.strokeStyle = "#555"; ctx.lineWidth = 2;
  ctx.strokeRect(X(0), Y(Wm), Lm * scale, Wm * scale);
  ctx.save();
  ctx.translate(X(0) - 26, Y(Wm / 2)); ctx.rotate(-Math.PI / 2);
  label("مدخل هواء (فتحات)", 0, 0, "#555");
  ctx.restore();

  const fr = Math.min(22, (lay.fan_width * scale) / 2);
  for (const fy of lay.fans_y) {
    const cx = X(Lm) + fr + 8, cy = Y(fy);
    ctx.fillStyle = "#fcfcfb"; ctx.strokeStyle = "#0f2a2e"; ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(cx, cy, fr, 0, 7); ctx.fill(); ctx.stroke();
    ctx.fillStyle = S.devices.faults.fan ? "#eb6834" : "#0b6e78";
    for (let b = 0; b < 3; b++) {
      const ang = fanPhase + (b * 2 * Math.PI) / 3;
      ctx.beginPath();
      ctx.ellipse(cx + Math.cos(ang) * fr * 0.45, cy + Math.sin(ang) * fr * 0.45, fr * 0.45, fr * 0.17, ang, 0, 7);
      ctx.fill();
    }
  }
  ctx.save();
  ctx.translate(X(Lm) + fr * 2 + 26, Y(Wm / 2)); ctx.rotate(Math.PI / 2);
  label(`مراوح سحب ${Math.round(a.fan)}%`, 0, 0, "#0f2a2e");
  ctx.restore();

  // sensors (several sensors at one spot share a marker)
  const L = layers()[layer];
  const spots = new Map();
  for (const s of S.sensors) {
    const key = s.x + "," + s.y;
    if (!spots.has(key)) spots.set(key, []);
    spots.get(key).push(s);
  }
  for (const group of spots.values()) {
    const s0 = group[0], px = X(s0.x), py = Y(s0.y);
    const dead = group.some((s) => s.fault === "dead"), stuck = group.some((s) => s.fault === "stuck");
    ctx.fillStyle = dead ? "#eb6834" : "#0f2a2e";
    ctx.strokeStyle = "#fff"; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(px, py, 6, 0, 7); ctx.fill(); ctx.stroke();
    const s = group.find((x) => x.true && layer in x.true);
    let text = group.map((x) => x.id).join("·");
    if (s) {
      const rd = s.read ? s.read[layer] : null;
      text += `  ${rd === null || rd === undefined ? "لا قراءة" : fmt(rd, L.dp) + " " + L.unit}`;
      text += `  (حقيقي ${fmt(s.true[layer], L.dp)})`;
    }
    if (stuck) text += "  عالق";
    box(text, px + 10, py - 16, dead ? "#8a3413" : "#0f2a2e");
  }
}

function label(text, x, y, color) {
  ctx.save();
  ctx.direction = "rtl";
  ctx.textAlign = "center";
  ctx.fillStyle = "rgba(252,252,251,.85)";
  const w = ctx.measureText(text).width + 8;
  ctx.fillRect(x - w / 2, y - 9, w, 18);
  ctx.fillStyle = color;
  ctx.fillText(text, x, y);
  ctx.restore();
}
function box(text, x, y, color) {
  ctx.save();
  ctx.direction = "rtl";
  ctx.textAlign = "left";
  const w = ctx.measureText(text).width + 12;
  if (x + w > geo.W - 4) x = geo.W - 4 - w;
  ctx.fillStyle = "rgba(15,42,46,.9)";
  ctx.fillRect(x, y - 10, w, 20);
  ctx.fillStyle = "#fff";
  ctx.textAlign = "right";
  ctx.fillText(text, x + w - 6, y);
  ctx.restore();
}

// hover readout
map.addEventListener("mousemove", (ev) => {
  if (!S || !geo) return;
  const r = map.getBoundingClientRect();
  const mx = (ev.clientX - r.left - PAD.l) / geo.scale, my = geo.Wm - (ev.clientY - r.top - PAD.t) / geo.scale;
  const h = $("hover");
  if (mx < 0 || my < 0 || mx > geo.Lm || my > geo.Wm) { h.hidden = true; return; }
  const i = Math.min(S.grid.nx - 1, Math.floor(mx / S.grid.cell_m)), j = Math.min(S.grid.ny - 1, Math.floor(my / S.grid.cell_m));
  const f = S.fields;
  h.innerHTML = `<b>(${mx.toFixed(1)}، ${my.toFixed(1)} م)</b><br>` +
    `حرارة <span class="num">${fmt(f.temp[j][i])}</span> · رطوبة <span class="num">${fmt(f.rh[j][i], 0)}%</span><br>` +
    `CO₂ <span class="num">${fmt(f.co2[j][i], 0)}</span> · أمونيا <span class="num">${fmt(f.nh3[j][i])}</span>`;
  h.hidden = false;
  h.style.left = Math.min(ev.clientX - r.left + 14, r.width - 170) + "px";
  h.style.top = ev.clientY - r.top + 14 + "px";
});
map.addEventListener("mouseleave", () => ($("hover").hidden = true));

$("layers").addEventListener("click", (ev) => {
  const b = ev.target.closest("button");
  if (!b) return;
  layer = b.dataset.layer;
  for (const x of $("layers").children) x.classList.toggle("on", x === b);
  heatDirty = true;
  drawLegend();
});

function drawLegend() {
  const c = $("legend"), g = c.getContext("2d"), dpr = window.devicePixelRatio || 1;
  const W = c.clientWidth, H = 34;
  c.width = W * dpr; c.height = H * dpr; g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const L = layers()[layer];
  g.clearRect(0, 0, W, H);
  for (let x = 0; x < W; x++) {
    const v = L.dom[0] + (x / (W - 1)) * (L.dom[1] - L.dom[0]);
    g.fillStyle = `rgb(${colorAt(L, v).join(",")})`;
    g.fillRect(x, 4, 1, 12);
  }
  g.font = "11px Segoe UI, Tahoma, sans-serif";
  g.fillStyle = "#52514e";
  g.textAlign = "left"; g.fillText(`${fmt(L.dom[0], 0)} ${L.unit}`, 0, 29);
  g.textAlign = "right"; g.fillText(`${fmt(L.dom[1], 0)}`, W, 29);
  for (const [v, name] of L.marks) {
    const x = ((v - L.dom[0]) / (L.dom[1] - L.dom[0])) * W;
    g.fillStyle = "#0b0b0b"; g.fillRect(x - 0.5, 0, 1.5, 20);
    g.textAlign = "center"; g.fillText(`${fmt(v, L.dp)}${name ? " " + name : ""}`, x, 29);
  }
}

// ---------- side panels ----------
function classify(r) {
  const t = S.target_temp;
  if (!r.ok) return ["fault", "عطل في الحساس: البوابة لن تحرّك المعدات"];
  if (r.temp !== null) {
    const dt = r.temp - t;
    if (dt >= 6) return ["hot", `حرج: الحرارة أعلى من الهدف بـ ${dt.toFixed(1)}°`];
    if (dt >= 3) return ["hot", `حار: أعلى من الهدف بـ ${dt.toFixed(1)}°`];
    if (dt > 1.5) return ["warn", `دافئ: أعلى من الهدف بـ ${dt.toFixed(1)}°`];
    if (dt < -1.5) return ["cold", `بارد: أقل من الهدف بـ ${(-dt).toFixed(1)}°`];
  }
  if (r.nh3 > 20 || r.co2 > 3500) return ["hot", "الهواء فوق الحدود"];
  return ["ok", `طبيعي · الهدف ${t}° ±1.5`];
}

function renderPanels() {
  const o = S.outside;
  $("simTime").textContent = clock(S.t);
  $("simSpeed").textContent = S.paused ? "متوقفة" : `×${S.speed}`;
  $("outside").textContent = `${fmt(o.temp_c)}° · ${fmt(o.rh, 0)}% · ${fmt(o.wind_ms)} م/ث`;
  $("section").textContent = S.section;

  const r = S.gateway_reading, t = S.target_temp;
  const tone = (k, v) => {
    if (v === null || v === undefined) return "hot";
    if (k === "temp") return v - t >= 3 ? "hot" : v - t > 1.5 ? "warn" : v - t < -1.5 ? "cold" : "";
    if (k === "co2") return v > 3500 ? "hot" : v > 2500 ? "warn" : "";
    if (k === "nh3") return v > 20 ? "hot" : v > 15 ? "warn" : "";
    return "";
  };
  $("gw").innerHTML = [["temp", "الحرارة", "°م", 1], ["rh", "الرطوبة", "%", 0], ["co2", "CO₂", "ppm", 0], ["nh3", "الأمونيا", "ppm", 1]]
    .map(([k, n, u, dp]) => `<div class="${tone(k, r[k])}"><span>${n}</span><b class="num">${fmt(r[k], dp)}</b> <small>${u}</small></div>`).join("");
  $("gwState").textContent = classify(r)[1];

  const tg = S.devices.target, ac = S.devices.actual, fl = S.devices.faults;
  const ft = (d) => (fl[d] ? `<span class="tag fault">${fl[d] === "stuck" ? "عالق" : "لا يرد"}</span>` : "");
  const pct = (d) => `<span class="num">${Math.round(tg[d])}%</span>`;
  const bar = (v) => `<div class="bar"><i style="width:${Math.max(0, Math.min(100, v))}%"></i></div>`;
  $("devices").innerHTML = [
    `<tr><td>${DEV.fan}${ft("fan")}</td><td>${pct("fan")}</td><td><span class="num">${Math.round(ac.fan)}%</span>${bar(ac.fan)}</td></tr>`,
    `<tr><td>${DEV.curtain}${ft("curtain")}</td><td>${pct("curtain")}</td><td><span class="num">${Math.round(ac.curtain)}%</span>${bar(ac.curtain)}</td></tr>`,
    `<tr><td>${DEV.heater}${ft("heater")}</td><td>${tg.heater ? "تشغيل" : "إطفاء"}</td><td><span class="num">${Math.round(ac.heater * 100)}%</span>${bar(ac.heater * 100)}<small>حرارة العنصر</small></td></tr>`,
    `<tr><td>${DEV.mist}${ft("mist")}</td><td>${tg.mist ? `<span class="num">${tg.mist}</span> ث متبقية` : "—"}</td><td>${ac.mist ? '<span class="tag on">يعمل</span>' : "متوقف"}</td></tr>`,
    `<tr><td>${DEV.alarm}</td><td>${tg.alarm ? "تشغيل" : "إطفاء"}</td><td>${ac.alarm ? '<span class="tag fault">يرن</span>' : "—"}</td></tr>`,
  ].join("");

  const unit = { temp: "°", rh: "%", co2: "", nh3: "" };
  const dps = { temp: 1, rh: 0, co2: 0, nh3: 1 };
  const big = { temp: 1, rh: 5, co2: 150, nh3: 3 };
  $("sensors").innerHTML = S.sensors.map((s) => {
    const ms = Object.keys(s.true);
    const rd = ms.map((m) => `<span class="num">${s.read ? fmt(s.read[m], dps[m]) + unit[m] : "—"}</span>`).join(" · ");
    const tr = ms.map((m) => {
      const d = s.read ? s.read[m] - s.true[m] : null;
      const dtxt = d === null ? "" : ` <span class="diff ${Math.abs(d) > big[m] ? "big" : ""}">(${d >= 0 ? "+" : ""}${fmt(d, dps[m])})</span>`;
      return `<span class="num">${fmt(s.true[m], dps[m])}${unit[m]}</span>${dtxt}`;
    }).join(" · ");
    const fault = s.fault ? `<span class="tag fault">${s.fault === "dead" ? "ميت" : "عالق"}</span>` : "";
    return `<tr><td><b>${s.id}</b>${fault}<small>${s.type} · ${ms.join("/")}</small></td><td>${rd}</td><td>${tr}</td></tr>`;
  }).join("");

  for (const b of $("speeds").querySelectorAll("[data-speed]")) b.classList.toggle("on", Number(b.dataset.speed) === S.speed);
  $("pause").textContent = S.paused ? "استئناف" : "إيقاف مؤقت";
  $("pause").classList.toggle("on", S.paused);
  $("wet").classList.toggle("on", S.wet_spot);
  renderLog();
}

function clock(sec) {
  const m = Math.floor(sec / 60), h = Math.floor(m / 60);
  return `${h}:${String(m % 60).padStart(2, "0")}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;
}

function source(e) {
  if (["cmd", "refused", "no_ack"].includes(e.kind)) {
    const id = String(e.id || "");
    return id.startsWith("manual-") ? "manual" : id.startsWith("thermo-") ? "thermo" : "agent";
  }
  return "sim";
}
function describe(e) {
  if (e.device) {
    const v = e.value;
    const what = e.device === "heater" || e.device === "alarm" ? (Number(v) ? "تشغيل" : "إطفاء")
      : e.device === "mist" ? `${v} ث` : `${v}%`;
    const base = `${DEV[e.device] || e.device} ← ${what}`;
    if (e.kind === "refused") return `${base} — رُفض: ${e.text.split(": ").slice(1).join(": ")}`;
    if (e.kind === "no_ack") return `${base} — الجهاز لم يرد`;
    return base;
  }
  return simText(e);
}

const SCEN = { normal: "طبيعي", heatwave: "موجة حر", cold: "برد", winter: "شتاء + بقعة رطبة",
               ammonia: "أمونيا", sensor_fault: "حساس معطل" };
const FAULT = { stuck: "عالق", unresponsive: "لا يرد", dead: "ميت", cleared: "أُزيل العطل" };
function simText(e) {
  const t = e.text || "";
  let m;
  if (e.kind === "reset" && (m = t.match(/settled (\d+) min/))) return `بدأت المحاكاة بعد استقرار ${m[1]} دقيقة`;
  if (e.kind === "scenario" && (m = t.match(/^(\w+): outside ([-\d.]+)/)))
    return `سيناريو: ${SCEN[m[1]] || m[1]} (الخارج ${m[2]}°)`;
  if (e.kind === "fault" && (m = t.match(/^(\w+): (\w+)$/))) return `عطل ${DEV[m[1]] || "الحساس " + m[1]}: ${FAULT[m[2]] || m[2]}`;
  if (e.kind === "fault" && (m = t.match(/^(\w+) (\w+) drift ([-\d.]+)/))) return `انحراف ${m[1]} (${m[2]}) ${m[3]} بالساعة`;
  if (e.kind === "control") {
    if ((m = t.match(/^speed ×([\d.]+)/))) return `السرعة ×${m[1]}`;
    if (t === "paused") return "إيقاف مؤقت";
    if (t === "running") return "استئناف";
    if (t.startsWith("outside")) return "تغيير الطقس في الخارج";
    if ((m = t.match(/^wet spot (on|off)/))) return m[1] === "on" ? "بقعة رطبة: تشغيل" : "بقعة رطبة: إيقاف";
  }
  return t;
}
function renderLog() {
  const names = { agent: "البوابة / agent", manual: "يدوي", thermo: "ثرموستات", sim: "المحاكاة" };
  $("log").innerHTML = S.events.slice().reverse().map((e) => {
    const src = source(e);
    const bad = ["refused", "no_ack", "error"].includes(e.kind);
    return `<li><span class="t num">${clock(e.t)}</span><span class="src ${bad ? "bad" : src}">${names[src]}</span><span>${describe(e)}</span></li>`;
  }).join("");
}

// ---------- chart ----------
function drawChart() {
  const c = $("chart"), g = c.getContext("2d"), dpr = window.devicePixelRatio || 1;
  const W = c.clientWidth, H = (W > 700 ? 2 : 4) * 150;
  c.width = W * dpr; c.height = H * dpr; c.style.height = H + "px";
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  if (!S || hist.length < 2) {
    g.fillStyle = "#7a7975"; g.font = "13px Segoe UI, Tahoma"; g.textAlign = "center";
    g.fillText("بانتظار قراءات…", W / 2, H / 2);
    return;
  }
  const t1 = hist[hist.length - 1].t, t0 = Math.max(hist[0].t, t1 - 180 * 60);
  const pts = hist.filter((p) => p.t >= t0);
  const t = S.target_temp;
  const panels = [
    ["temp", "الحرارة °م", [[t - 1.5], [t + 1.5]], "#d9480f"],
    ["rh", "الرطوبة %", [[70]], "#1c5d99"],
    ["co2", "CO₂ ppm", [[3500]], "#5b2a86"],
    ["nh3", "الأمونيا ppm", [[20]], "#b35c00"],
  ];
  const cols = W > 700 ? 2 : 1, rows = 4 / cols;
  const pw = W / cols, ph = H / rows;
  const cmds = S.events.filter((e) => e.kind === "cmd" && e.t >= t0);
  panels.forEach(([k, name, lims, color], idx) => {
    const ox = (cols === 2 ? (idx % 2 === 0 ? pw : 0) : 0), oy = Math.floor(idx / cols) * ph;   // RTL: first panel on the right
    const L = { l: ox + 42, r: ox + pw - 10, t: oy + 20, b: oy + ph - 18 };
    const vals = pts.map((p) => p[k]).filter((v) => v !== null && v !== undefined);
    if (!vals.length) return;
    let lo = Math.min(...vals, ...lims.map((x) => x[0])), hi = Math.max(...vals, ...lims.map((x) => x[0]));
    const padv = (hi - lo) * 0.1 || 1; lo -= padv; hi += padv;
    const X = (tt) => L.l + ((tt - t0) / Math.max(1, t1 - t0)) * (L.r - L.l);
    const Y = (v) => L.b - ((v - lo) / (hi - lo)) * (L.b - L.t);
    g.strokeStyle = "#e6e8e3"; g.lineWidth = 1; g.strokeRect(L.l, L.t, L.r - L.l, L.b - L.t);
    g.fillStyle = "#0b0b0b"; g.font = "600 12px Segoe UI, Tahoma"; g.textAlign = "right";
    g.fillText(name, L.r, oy + 11);
    g.font = "10.5px Segoe UI, Tahoma"; g.fillStyle = "#7a7975"; g.textAlign = "right";
    g.fillText(fmt(hi, 0), L.l - 4, L.t + 4); g.fillText(fmt(lo, 0), L.l - 4, L.b);
    g.textAlign = "left"; g.fillText(`${Math.round(t0 / 60)} د`, L.l, L.b + 12);
    g.textAlign = "right"; g.fillText(`${Math.round(t1 / 60)} د`, L.r, L.b + 12);
    for (const e of cmds) {
      g.strokeStyle = COLORS[source(e)]; g.globalAlpha = 0.45;
      g.beginPath(); g.moveTo(X(e.t), L.t); g.lineTo(X(e.t), L.b); g.stroke();
      g.globalAlpha = 1;
    }
    g.setLineDash([4, 4]); g.strokeStyle = "#7a7975";
    for (const [v] of lims) { if (v > lo && v < hi) { g.beginPath(); g.moveTo(L.l, Y(v)); g.lineTo(L.r, Y(v)); g.stroke(); } }
    g.setLineDash([]);
    g.strokeStyle = color; g.lineWidth = 1.8; g.beginPath();
    let started = false;
    for (const p of pts) {
      if (p[k] === null || p[k] === undefined) { started = false; continue; }
      if (!started) { g.moveTo(X(p.t), Y(p[k])); started = true; } else g.lineTo(X(p.t), Y(p[k]));
    }
    g.stroke();
  });
}

// ---------- controls ----------
async function post(path, body) {
  try {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await r.json();
  } catch (e) {
    return { status: "error", reason: "لا اتصال بخادم العرض" };
  }
}
const control = (body) => post("/api/control", body);
async function command(device, value) {
  const msg = $("ctlMsg");
  msg.textContent = `جارٍ إرسال ${DEV[device]}…`;
  const ack = await post("/api/cmd", { device, value });
  msg.textContent = ack.status === "done" ? `${DEV[device]}: تم` :
    ack.status === "refused" ? `${DEV[device]}: رُفض — ${ack.reason}` : `${DEV[device]}: لا رد من الجهاز`;
}

function bindRange(id) {
  const el = $(id), out = $(id + "v"), unit = { oT: "°", oH: "%", oW: " م/ث", mF: "%", mC: "%" }[id];
  const show = () => (out.textContent = el.value + unit);
  el.addEventListener("input", show);
  show();
}
function initControls() {
  $("oT").value = S.outside.temp_c; $("oH").value = S.outside.rh; $("oW").value = S.outside.wind_ms;
  $("mF").value = S.devices.target.fan; $("mC").value = S.devices.target.curtain;
  ["oT", "oH", "oW", "mF", "mC"].forEach(bindRange);
  $("fTarget").innerHTML = ["fan", "curtain", "heater", "mist"].map((d) => `<option value="${d}">${DEV[d]}</option>`).join("") +
    S.sensors.map((s) => `<option value="${s.id}">حساس ${s.id} (${s.type})</option>`).join("");
  drawLegend();
}

$("scenarios").addEventListener("click", (ev) => {
  const b = ev.target.closest("button");
  if (!b) return;
  control({ scenario: b.dataset.s }).then(() => {
    $("ctlMsg").textContent = `سيناريو: ${b.textContent}`;
    setTimeout(() => { if (S) { $("oT").value = S.outside.temp_c; $("oH").value = S.outside.rh; $("oW").value = S.outside.wind_ms; ["oT", "oH", "oW"].forEach(bindRange); } }, 800);
  });
});
$("speeds").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-speed]");
  if (b) control({ speed: Number(b.dataset.speed) });
});
$("pause").onclick = () => control({ pause: !(S && S.paused) });
$("reset").onclick = () => { if (confirm("إعادة المحاكاة من البداية؟")) control({ reset: true }); };
$("applyOut").onclick = () => control({ outside: { temp_c: +$("oT").value, rh: +$("oH").value, wind_ms: +$("oW").value } });
$("wet").onclick = () => control({ wet_spot: !(S && S.wet_spot) });
$("sendFan").onclick = () => command("fan", +$("mF").value);
$("sendCurtain").onclick = () => command("curtain", +$("mC").value);
$("heaterOn").onclick = () => command("heater", 1);
$("heaterOff").onclick = () => command("heater", 0);
$("mist").onclick = () => command("mist", 60);
$("applyFault").onclick = () => {
  const target = $("fTarget").value, mode = $("fMode").value || null;
  control({ fault: { target, mode } }).then(() => ($("ctlMsg").textContent = `عطل ${target}: ${mode || "أُزيل"}`));
};

window.addEventListener("resize", () => { drawLegend(); drawChart(); });
connect();
requestAnimationFrame(frame);
drawChart();

// ---------- the whole mock-up (flockguard/mockup/state, worker log) ----------
let MK = null;
function renderMockup(m) {
  MK = m;
  $("mockupCard").hidden = false;
  const L = m.layout || {};
  const parts = [];
  parts.push(L.shared_air ? "مساحة واحدة مفتوحة (القسمان يتبادلان الهواء)" : "قسمان منفصلان");
  parts.push(L.fan_role === "mixing" ? "مراوح تحريك فقط، والستائر للتهوية" : "مراوح شفط");
  parts.push(`المدفأة: القسم ${(L.heaters || []).join("، ") || "—"}`);
  if (L.profile) parts.push("الإعداد من gateway/profiles/mockup.env");
  $("mkLayout").textContent = parts.join(" · ");
  const n = (v, dp = 1) => (v === null || v === undefined ? "—" : fmt(v, dp));
  $("mkSections").innerHTML = Object.entries(m.sections).map(([k, s]) => {
    const r = s.reading || {}, d = (s.devices || {}).target || {};
    const node = !s.online ? '<span class="tag fault">بلا كهرباء</span>' :
      s.mode === "fallback" ? '<span class="tag fault">احتياطي</span>' : s.hot ? '<span class="tag fault">≥ 35°</span>' : '<span class="tag on">يعمل</span>';
    const bad = Object.keys(s.sensor_faults || {}).length ? ' <span class="tag fault">عطل حساس</span>' : "";
    return `<tr><td>${k}</td><td>${node}${bad}</td><td class="num">${n(r.temp)}</td><td class="num">${n(r.rh, 0)}</td>` +
      `<td class="num">${n(r.co2, 0)}</td><td class="num">${n(r.nh3)}</td><td class="num">${Math.round(d.fan || 0)}%</td>` +
      `<td class="num">${Math.round(d.curtain || 0)}%</td><td>${s.has_heater ? (d.heater ? "تشغيل" : "إطفاء") : "لا يوجد"}</td></tr>`;
  }).join("");
  $("mkTank").innerHTML = Object.entries(m.tanks || {}).map(([k, t]) =>
    `${fmt(t.level_l, 2)} / ${fmt(t.capacity_l, 1)} لتر (${Math.round(100 * t.level_l / t.capacity_l)}%) · يقرؤه القسم ${k} ويغذّي ${t.fed.join(" و")}` +
    ` · الشرب ×${fmt(t.factor, 2)} · تعبئات ${t.refills}`).join("<br>");
}
function workerLog(w) {
  const ol = $("mkWorker");
  if (ol.firstElementChild && ol.firstElementChild.classList.contains("sub")) ol.innerHTML = "";
  const li = document.createElement("li");
  li.textContent = `${fmt(w.t, 1)} د · ${w.text}`;
  ol.prepend(li);
  while (ol.children.length > 30) ol.lastChild.remove();
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-mk]");
  if (!b || !MK) return;
  const tank = Object.keys(MK.tanks || {})[0] || "1";
  const act = {
    drop: [{ water_factor: 0.5, section: tank }, "نقص الشرب: التنقيط للنصف"],
    refill: [{ refill: true, who: "viewer", section: tank }, "تعبئة الخزان"],
    wet2: [{ wet_spot: true, section: "2" }, "فرشة رطبة بالقسم 2"],
    sensor2: [{ fault: { target: "T1", mode: "dead" }, section: "2" }, "حساس الحرارة بالقسم 2 معطّل"],
    cut2: [{ offline: true, section: "2" }, "انقطعت كهرباء عقدة القسم 2"],
    back2: [{ offline: false, section: "2" }, "عادت عقدة القسم 2"],
  }[b.dataset.mk];
  if (act) control(act[0]).then(() => ($("ctlMsg").textContent = act[1]));
});
