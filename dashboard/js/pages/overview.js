// Overview page (#24): a summary row and one live card per section, coloured by
// comparing each reading with /guidance. Refreshes with the app every 30 s.
// Below the cards: the charts (#25, pages/charts.js), all sections and measurements at once
// by default. Clicking a card brings that section forward in the charts.

import { serverNow } from "../api.js";
import { ago, esc, num } from "../format.js";
import { LEVELS, classify, needsAttention, tankHoursLeft, trend, waterToday } from "../status.js";
import * as charts from "./charts.js";
import * as extras from "./extras.js";
import { tip, icon, problemIcon } from "../bits.js";
import { describeAction } from "../labels.js";

export function render(root, state) {
  const sections = Object.entries(state.readings);
  if (!sections.length) {
    root.innerHTML = `<div class="placeholder">${state.error ? "لا توجد بيانات: البوابة غير متصلة." : "جارٍ تحميل القراءات…"}</div>`;
    return;
  }

  // Build the page once; afterwards only the cards are redrawn and the chart is updated in place.
  if (!root.querySelector("#ovTop")) {
    root.innerHTML = `<div class="stack"><div id="ovTop"></div><div id="ovExtras"></div><div id="ovCharts"></div><div id="ovFlock"></div></div>`;
    charts.mount(root.querySelector("#ovCharts"));
    root.querySelector("#ovTop").addEventListener("click", e => {
      const c = e.target.closest("[data-section]");
      if (c) charts.select(c.dataset.section);
    });
  }
  root.querySelector("#ovTop").innerHTML = top(state, sections);
  extras.render(root.querySelector("#ovExtras"), state, root.querySelector("#ovFlock"));
  charts.update(state);
}

function top(state, sections) {
  const now = serverNow();
  const g = state.guidance;
  const rows = sections.map(([id, r]) => {
    const history = state.history[id] || [];
    return {
      id, r, history,
      st: classify(r, g, now),
      water: waterOf(state.water && state.water[id], history, g, now),
      hoursLeft: tankHoursLeft(history, now),
    };
  });

  return `
    <div class="stack">
      ${statusStrip(state, rows)}
      ${summary(rows, g)}
      <div class="title-row">
        <h2 class="section-title">الأقسام</h2>
        ${g ? tip(`الألوان مقارنة بدليل Aviagen لعمر ${num(g.age_days, 0)} يوم: الهدف ${num(g.target_temp_c)} °م (${num(g.normal_band_c[0])}–${num(g.normal_band_c[1])})، الأمونيا حتى ${num(g.nh3_max_ppm, 0)} ppm، CO₂ حتى ${num(g.co2_max_ppm, 0)} ppm. اضغط على قسم لعرض رسومه البيانية.`) : ""}
        ${g && !g.verified_values ? `<span class="tag warn">قيم الدليل تقريبية بعد</span>` : ""}
      </div>
      ${limitsLine(g)}
      <div class="grid sections">
        ${rows.map(x => card(x, g)).join("")}
      </div>
    </div>`;
}

// ---------- what needs attention now, in one strip at the top ----------
function statusStrip(state, rows) {
  const items = [];
  const pend = state.pending.length;
  if (pend) {
    const first = state.pending[pend - 1];
    const mins = Math.max(0, Math.ceil((first.expires - serverNow()) / 60000));
    items.push({ tone: "hot", ico: "bell", href: "#approvals",
      text: `${pend === 1 ? "طلب موافقة" : `${pend} طلبات موافقة`} بانتظارك`, sub: `${first.action ? describeAction(first.action) : `#${first.id}`} · تنتهي خلال ${mins} د` });
  }
  for (const x of rows) {
    const lv = LEVELS[x.st.level];
    if (needsAttention(x.st.level)) {
      items.push({ tone: lv.tone, ico: problemIcon(x.st.problems[0], x.st.level), section: x.id,
        text: `القسم ${x.id}: ${lv.label}`, sub: x.st.problems[0] || "" });
    }
    if (x.water.alert) items.push({ tone: "warn", ico: "water", section: x.id, text: `القسم ${x.id}: الماء أقل من المعتاد`, sub: waterReason(x.water) });
    else if (x.water.low) items.push({ tone: "warn", ico: "water", section: x.id, text: `القسم ${x.id}: الخزان منخفض`, sub: x.water.fraction != null ? pct(x.water.fraction) : "" });
  }
  if (!items.length) {
    return `<div class="strip tone-ok">${icon("check")}<b>كل شيء على ما يرام</b><span class="muted">لا يوجد ما يحتاج انتباهك الآن · الأقسام ${rows.length} من ${rows.length} طبيعية</span></div>`;
  }
  return `<div class="strip-list" role="list">${items.map(i => `
    <${i.href ? `a href="${i.href}"` : `button type="button" data-section="${esc(i.section)}"`} class="strip tone-${i.tone}" role="listitem">
      ${icon(i.ico)}<b>${esc(i.text)}</b>${i.sub ? `<span>${esc(i.sub)}</span>` : ""}${i.href ? `<span class="go">افتح ←</span>` : ""}
    </${i.href ? "a" : "button"}>`).join("")}</div>`;
}

// The gateway's water figures (GET /water), the same ones the agent and the daily
// report use. An older gateway without /water: compute them here from tank_l.
function waterOf(w, history, g, now) {
  if (!w) return { ...waterToday(history, g, now), expected: null, fraction: null, low: false, note: "" };
  return {
    today: w.today_l,
    yesterday: w.yesterday_same_hours_l,
    drop: w.drop_fraction,
    alert: w.alert,
    // the gateway only judges water after 3 h of data; before that an "expected" range is noise
    expected: w.expected_l && w.hours >= 3 && !w.note ? w.expected_l : null,
    vsExpected: w.vs_expected_low,
    fraction: w.tank_fraction,
    low: w.tank_low,
    note: waterNote(w),
  };
}

/** Why the water isn't judged yet, in plain words (the gateway's own reason, shortened). */
function waterNote(w) {
  if (!w.note) return "";
  if (/less than [\d.]+ h/.test(w.note)) return "تُجمع البيانات، ويصدر الحكم بعد 3 ساعات";
  if (/fault|stale|no reading/i.test(w.note)) return "لا يمكن الحكم: عطل في الحساس أو قراءات قديمة";
  return w.note_ar || "لا يوجد حكم على استهلاك الماء بعد";
}

// ---------- summary row ----------
function summary(rows, g) {
  const attention = rows.filter(x => needsAttention(x.st.level));
  // farthest from the target in either direction (too hot or too cold)
  const hottest = rows.filter(x => x.st.dt != null).sort((a, b) => Math.abs(b.st.dt) - Math.abs(a.st.dt))[0];

  const today = rows.map(x => x.water.today).filter(v => v != null);
  const yesterday = rows.map(x => x.water.yesterday).filter(v => v != null);
  const totalToday = today.length ? today.reduce((a, b) => a + b, 0) : null;
  const totalYesterday = yesterday.length === rows.length ? yesterday.reduce((a, b) => a + b, 0) : null;
  const waterAlert = rows.find(x => x.water.alert);
  const expected = rows.every(x => x.water.expected)
    ? rows.reduce((a, x) => [a[0] + x.water.expected.low, a[1] + x.water.expected.high], [0, 0]) : null;

  // lowest by percentage when the gateway knows the tank size, otherwise by litres
  const tanks = rows.filter(x => x.r && x.r.tank_l != null)
    .sort((a, b) => (a.water.fraction ?? a.r.tank_l) - (b.water.fraction ?? b.r.tank_l));
  const lowTank = tanks[0];

  return `
    <section class="kpis" aria-label="ملخص">
      ${kpi("حالة المجسّم",
            attention.length ? `${attention.length} من ${rows.length}` : "كل الأقسام طبيعية",
            attention.length ? `أقسام تحتاج انتباهاً: ${attention.map(x => `ق${esc(x.id)}`).join("، ")}` : "لا شيء يحتاج انتباهك",
            attention.some(x => LEVELS[x.st.level].tone === "crit") ? "crit" : attention.length ? "warn" : "ok")}
      ${kpi("أبعد قسم عن الهدف",
            hottest ? `<span class="num">${signed(hottest.st.dt)}</span> <small>°م</small>` : "—",
            hottest ? `القسم ${esc(hottest.id)} · ${hottest.st.dt >= 0 ? "فوق" : "تحت"} الهدف ${g ? num(g.target_temp_c) : ""}` : "",
            hottest ? LEVELS[hottest.st.level].tone : "")}
      ${kpi("الماء اليوم",
            totalToday != null ? `<span class="num">${num(totalToday)}</span> <small>لتر</small>` : "—",
            waterAlert ? `القسم ${esc(waterAlert.id)}: ${waterReason(waterAlert.water)}`
              : [expected ? `المتوقع ${num(expected[0])}–${num(expected[1])} لتر` : "",
                 totalYesterday ? `أمس لنفس الساعات ${num(totalYesterday)} لتر` : ""].filter(Boolean).join(" · ")
                || "لا بيانات للأمس بعد",
            waterAlert ? "warn" : "")}
      ${kpi("أقل خزان",
            lowTank ? tankValue(lowTank) : "—",
            lowTank ? `القسم ${esc(lowTank.id)}${lowTank.hoursLeft != null ? ` · ≈ ${hoursText(lowTank.hoursLeft)} بهذا الاستهلاك` : ""}` : "",
            lowTank && (lowTank.water.low || (lowTank.hoursLeft != null && lowTank.hoursLeft < 3)) ? "warn" : "")}
    </section>`;
}

// ---------- safe ranges (Aviagen, for the flock's age) ----------
// Shown in words so a visitor with no poultry background knows what "normal" is.
function rhBand(g) {
  const [lo, hi] = (g && g.rh_acceptable_pct_for_age) || [];
  return [lo ?? null, hi ?? null];
}

function rhText(g) {
  const [lo, hi] = rhBand(g);
  if (lo != null && hi != null) return `${num(lo, 0)}–${num(hi, 0)}٪`;
  if (hi != null) return `حتى ${num(hi, 0)}٪`;
  if (lo != null) return `من ${num(lo, 0)}٪`;
  return `${num(g.rh_ideal_pct[0], 0)}–${num(g.rh_ideal_pct[1], 0)}٪`;
}

function rhTone(rh, g) {
  const [lo, hi] = rhBand(g);
  if (rh == null || !g) return "ok";
  return (hi != null && rh > hi) || (lo != null && rh < lo) ? "warn" : "ok";
}

function limitsLine(g) {
  if (!g) return "";
  const item = (name, val) => `<span class="limit"><b>${name}</b> ${val}</span>`;
  return `<div class="limits-line">
    <span class="muted">الحدود الآمنة لعمر ${num(g.age_days, 0)} يوم:</span>
    ${item("الحرارة", `${num(g.normal_band_c[0])}–${num(g.normal_band_c[1])} °م (الهدف ${num(g.target_temp_c)})`)}
    ${item("الرطوبة", rhText(g))}
    ${item("CO₂", `أقل من <bdi>${num(g.co2_max_ppm, 0)} ppm</bdi>`)}
    ${item("الأمونيا NH₃", `أقل من <bdi>${num(g.nh3_max_ppm, 0)} ppm</bdi> (والأفضل أقل من <bdi>${num(g.nh3_ideal_ppm, 0)} ppm</bdi>)`)}
  </div>`;
}

function kpi(label, value, sub, tone = "") {
  return `<div class="kpi ${tone ? `tone-${tone}` : ""}">
    <div class="label">${label}</div>
    <div class="value">${value}</div>
    <div class="sub">${sub}</div>
  </div>`;
}

function waterReason(w) {
  const parts = [];
  if (w.drop != null && w.drop > 0.02) parts.push(`أقل من أمس بـ ${pct(w.drop)}`);
  if (w.vsExpected != null && w.vsExpected < 0) parts.push(`أقل من المتوقع بـ ${pct(-w.vsExpected)}`);
  return parts.join(" و") || "استهلاك أقل من المعتاد";
}

function tankValue(x) {
  return x.water.fraction != null
    ? `<span class="num">${pct(x.water.fraction)}</span> <small>(${num(x.r.tank_l)} لتر)</small>`
    : `<span class="num">${num(x.r.tank_l)}</span> <small>لتر</small>`;
}

// ---------- section card ----------
function card({ id, r, history, st, water, hoursLeft }, g) {
  const lv = LEVELS[st.level];
  if (!r) {
    return `<article class="card section tone-${lv.tone}">
      ${head(id, lv)}<p class="hint">${esc(st.problems[0])}</p></article>`;
  }
  // A faulty or silent node's numbers are not to be relied on: grey them and add "؟".
  const bad = !r.ok || st.level === "stale";
  const q = bad ? "؟" : "";
  return `
    <article class="card section tone-${lv.tone}${bad ? " unreliable" : ""}" data-section="${esc(id)}" title="اضغط لعرض الرسوم">
      ${head(id, lv)}
      <div class="temp-row">
        <div class="big tone-${bad ? "muted" : st.temp}"><span class="num">${num(r.temp)}</span><span class="deg">°${q}</span></div>
        <div class="target">${st.dt != null ? `الهدف <span class="num">${num(r.temp - st.dt)}°</span> · ΔT <span class="num">${signed(st.dt)}</span>` : bad ? "القيم آخر ما وصل، غير موثوقة" : ""}</div>
      </div>
      <div class="metrics">
        ${metric("الرطوبة", num(r.rh, 0) + q, "%", bad ? "muted" : rhTone(r.rh, g), g ? `الآمن ${rhText(g)}` : "")}
        ${metric("CO₂", num(r.co2, 0) + q, "ppm", bad ? "muted" : st.co2, g ? `الآمن أقل من ${num(g.co2_max_ppm, 0)}` : "")}
        ${metric("NH₃", num(r.nh3) + (bad ? q : trend(history, "nh3")), "ppm", bad ? "muted" : st.nh3,
                 g ? `الآمن أقل من ${num(g.nh3_max_ppm, 0)}` : "")}
        ${metric("الماء اليوم", water.today != null ? num(water.today) : "—", "لتر", water.alert ? "warn" : "ok",
                 water.note || [vsYesterday(water.drop), water.expected ? `المتوقع ${num(water.expected.low)}–${num(water.expected.high)}` : ""]
                   .filter(Boolean).join(" · "))}
      </div>
      <div class="tank${water.low ? " tone-warn" : ""}">
        <span>الخزان <b class="num">${num(r.tank_l)}${q}</b> لتر${water.fraction != null ? ` · <span class="num">${pct(water.fraction)}</span>` : ""}${water.low ? " · منخفض" : ""}</span>
        <span class="muted">${hoursLeft != null && !bad ? `≈ ${hoursText(hoursLeft)}` : ""}</span>
      </div>
      ${devicesRow(r, bad)}
      ${st.problems.length ? `<ul class="problems">${st.problems.map(p => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
      <p class="foot">آخر قراءة ${ago(r.time)}</p>
    </article>`;
}

/** What the section's equipment is doing now, as the node reported it with this reading. */
const DEV_ICON = { "المراوح": "fan", "الستارة": "curtain", "الدفاية": "heater", "الرذاذ": "mist", "الإنذار": "alarm" };
function devicesRow(r, bad) {
  let d = r.devices;
  if (typeof d === "string") { try { d = JSON.parse(d); } catch { d = null; } }
  if (!d || typeof d !== "object") return "";
  const items = [];
  if (d.fan != null) items.push(["المراوح", Number(d.fan) ? `${num(d.fan, 0)}%` : "متوقفة", Number(d.fan) > 0]);
  if (d.curtain != null) items.push(["الستارة", Number(d.curtain) ? `مفتوحة ${num(d.curtain, 0)}%` : "مغلقة", Number(d.curtain) > 0]);
  if (d.heater != null) items.push(["الدفاية", Number(d.heater) ? "تعمل" : "مطفأة", Number(d.heater) > 0]);
  if (d.mist != null) items.push(["الرذاذ", Number(d.mist) ? `${num(d.mist, 0)} ث` : "متوقف", Number(d.mist) > 0]);
  if (d.alarm != null && Number(d.alarm)) items.push(["الإنذار", "يعمل", true, "crit"]);
  if (!items.length) return "";
  return `<ul class="devices${bad ? " stale" : ""}" title="حالة المعدات مع آخر قراءة">${items.map(([k, v, on, tone]) =>
    `<li class="${on ? "on" : ""} ${tone ? "tone-" + tone : ""}" title="${k}">${icon(DEV_ICON[k])}<span>${k}</span><b>${v}</b></li>`).join("")}</ul>`;
}

function head(id, lv) {
  return `<header><h2>القسم ${esc(id)}</h2><span class="pill tone-${lv.tone}">${lv.label}</span></header>`;
}

function metric(label, value, unit, tone = "ok", extra = "") {
  return `<div class="metric tone-${tone}">
    <div class="label">${label}</div>
    <div class="value"><span class="num">${value}</span> <small>${unit}</small></div>
    ${extra ? `<div class="extra">${esc(extra)}</div>` : ""}
  </div>`;
}

const signed = v => `${v > 0 ? "+" : v < 0 ? "−" : ""}${num(Math.abs(v))}`;
const pct = f => `${Math.round(f * 100)}%`;

// drop > 0 means less water than the same hours yesterday
function vsYesterday(drop) {
  if (drop == null) return "";
  if (Math.abs(drop) < 0.02) return "مثل أمس";
  return `${drop > 0 ? "أقل" : "أكثر"} من أمس بـ ${pct(Math.abs(drop))}`;
}

// Arabic counted nouns: 3–10 take the plural (3 ساعات), otherwise the singular (12 ساعة)
const counted = (n, one, few) => `${n} ${n >= 3 && n <= 10 ? few : one}`;
function hoursText(h) {
  if (h >= 48) return counted(Math.round(h / 24), "يوم", "أيام");
  if (h >= 1) return counted(Math.round(h), "ساعة", "ساعات");
  return counted(Math.max(1, Math.round(h * 60)), "دقيقة", "دقائق");
}
