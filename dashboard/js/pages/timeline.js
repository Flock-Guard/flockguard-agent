// «يوم العنبر»: one bar per section for the last 24 h (GET /timeline), coloured by the monitor's level,
// with a small marker for each thing that was done (a device moved, a worker task, a worker's «تم»).
// Time runs right to left like Arabic reading: the oldest hour on the right, «الآن» on the left.
// Loads on its own every 60 s, so it never holds up the rest of the home page.

import * as api from "../api.js";
import { serverNow } from "../api.js";
import { clock, esc } from "../format.js";
import { icon, skeleton } from "../bits.js";
import { countAr, NOUN } from "../labels.js";

const HOURS = 24;
const RELOAD_MS = 60_000;
// level -> colour class (green normal, amber warm/air, orange hot, blue cold, red critical, grey fault)
const TONE = { normal: "ok", warm: "warn", air: "warn", hot: "hot", cold: "cold", critical: "crit", fault: "fault" };
const MARK_AR = { device: "جهاز تحرّك", worker: "مهمة للعامل", confirmed: "العامل أكّد «تم»" };

let data = null, loadedAt = 0, loading = false, failed = false;
let box = null, drawnKey = "";

export function render(el) {
  box = el;
  if (!loading && Date.now() - loadedAt > RELOAD_MS) load();
  draw();
}

async function load() {
  loading = true; loadedAt = Date.now();
  try { data = await api.getTimeline(HOURS); failed = data == null; }
  catch { failed = !data; }
  finally { loading = false; draw(); }
}
setInterval(() => { if (box && document.body.contains(box) && !box.closest("[hidden]")) load(); }, RELOAD_MS);

function draw() {
  if (!box) return;
  if (failed && !data) { box.innerHTML = ""; return; }        // an older gateway: no timeline, nothing to show
  if (!data) { box.innerHTML = `<section class="card timeline">${skeleton("table", 2)}</section>`; return; }
  const key = JSON.stringify([data.to, Object.keys(data.sections).length, Object.values(data.sections).map(s => [s.segments.length, s.marks.length, s.segments.at(-1)?.to])]);
  if (key === drawnKey && box.querySelector(".timeline")) return;
  drawnKey = key;

  const to = data.to || serverNow().getTime() / 1000;
  // a young house (a new flock, the demo) shows only the hours that have readings, not 24 h of grey
  let first = to;
  for (const s of Object.values(data.sections)) {
    for (const g of s.segments) if (g.level !== "none" && g.to > to - HOURS * 3600) first = Math.min(first, Math.max(g.from, to - HOURS * 3600));
    for (const m of s.marks) if (m.t > to - HOURS * 3600) first = Math.min(first, m.t);
  }
  // whole hours once there are more than 2, quarter hours before that (at least 30 min)
  const sec = to - first, q = sec > 2 * 3600 ? 3600 : 900;
  const spanS = Math.min(HOURS * 3600, Math.max(1800, Math.ceil(sec / q) * q));
  const hours = spanS / 3600;
  const from = to - spanS;
  const span = to - from;
  // x measured from the LEFT edge = how long ago: «الآن» sits on the left, the oldest on the right
  const left = t => Math.max(0, Math.min(100, ((to - t) / span) * 100));
  const ticks = [0, 1, 2, 3, 4].map(i => ({ x: i * 25, label: i === 0 ? "الآن" : clock(new Date((to - (i / 4) * span) * 1000)) }));

  const rows = Object.entries(data.sections).map(([sec, s]) => {
    const segs = s.segments.filter(g => g.level !== "none" && g.to > from).map(g => {
      const a = left(Math.min(g.to, to)), b = left(Math.max(g.from, from));
      const w = Math.max(0.4, b - a);
      return `<i class="tl-seg tl-${TONE[g.level] || "fault"}" style="left:${a}%;width:${w}%" title="${esc(g.level_ar)}: ${clock(new Date(g.from * 1000))}–${clock(new Date(g.to * 1000))}"></i>`;
    }).join("");
    // marks closer than 2 % of the bar become one marker with a count, so they never pile up
    const groups = [];
    for (const m of s.marks.filter(m => m.t >= from).sort((x, y) => y.t - x.t)) {
      const g = groups.at(-1);
      if (g && left(m.t) - g.x < 2) g.items.push(m); else groups.push({ x: left(m.t), items: [m] });
    }
    const marks = groups.map(g => {
      const lines = g.items.slice(0, 4).map(m => `${m.text_ar} · ${clock(new Date(m.t * 1000))}`);
      if (g.items.length > 4) lines.push(`و${g.items.length - 4} غيرها`);
      const kind = g.items[0].kind, text = lines.join("\n");
      return `<button type="button" class="tl-mark tl-m-${esc(kind)}${g.items.length > 1 ? " tl-many" : ""}" style="left:${g.x}%" aria-label="${esc(g.items.length > 1 ? `${g.items.length} أحداث` : MARK_AR[kind] || "")}: ${esc(lines.join("، "))}" data-tip="${esc(text)}">${g.items.length > 1 ? `<b>${g.items.length}</b>` : ""}</button>`;
    }).join("");
    return `<div class="tl-row"><span class="tl-name">القسم ${esc(sec)}</span><div class="tl-bar" dir="ltr">${segs}${marks}</div></div>`;
  }).join("");

  box.innerHTML = `<section class="card timeline" aria-labelledby="tlTitle">
    <h2 id="tlTitle">${icon("chart")}${hours === HOURS ? "يوم العنبر" : "حال العنبر"}: ${hours === HOURS ? "آخر 24 ساعة" : hours === 1 ? "آخر ساعة" : hours < 1 || hours % 1 ? `آخر ${countAr(Math.round(hours * 60), NOUN.minute)}` : `آخر ${countAr(hours, NOUN.hour)}`}</h2>
    <div class="tl-rows">${rows}
      <div class="tl-row tl-axis-row"><span class="tl-name"></span><div class="tl-axis" dir="ltr">${ticks.map(t =>
        `<span style="left:${t.x}%"${t.x === 0 ? ' class="now"' : t.x === 100 ? ' class="end"' : ""}>${t.label}</span>`).join("")}</div></div>
    </div>
    <div class="tl-legend"><span><i class="tl-ok"></i>طبيعي</span><span><i class="tl-warn"></i>دافئ أو حار</span>
      <span><i class="tl-cold"></i>بارد</span><span><i class="tl-crit"></i>خطر</span>
      <details class="tl-more"><summary>بقية الألوان</summary><div>
        <span><i class="tl-hot"></i>حار</span><span><i class="tl-warn"></i>هواء ثقيل</span><span><i class="tl-fault"></i>عطل قياس</span><span><i class="tl-none"></i>لا قراءات</span>
        <span><b class="tl-mk tl-m-device"></b>جهاز</span><span><b class="tl-mk tl-m-worker"></b>مهمة</span><span><b class="tl-mk tl-m-confirmed"></b>تم</span>
        <span class="tl-dir">الآن ← على اليسار</span></div></details></div>
  </section>`;
}
