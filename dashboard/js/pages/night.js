// «الليلة الماضية»: on the home page each morning, what happened while nobody was watching (the
// problem the project started from). From data the page already has: 48 h of readings per section,
// the recent actions and approvals. Shown 05:00–14:00 when last night has readings; nothing is guessed.

import { serverNow } from "../api.js";
import { esc, num, farmParts, farmMidnight } from "../format.js";
import { icon } from "../bits.js";
import { countAr, NOUN } from "../labels.js";

const FROM_H = 20, TO_H = 6;          // the night: 20:00 → 06:00
const SHOW_FROM_H = 5, SHOW_TO_H = 14;

export function lastNight(state) {
  const now = serverNow();
  const h = farmParts(now).h;                      // the farm's hour, not the phone's
  if (h < SHOW_FROM_H || h >= SHOW_TO_H) return "";
  const end = new Date(farmMidnight(now).getTime() + TO_H * 3_600_000);
  if (end > now) return "";                        // 05:00–06:00: the night isn't over yet
  const start = new Date(farmMidnight(now, -1).getTime() + FROM_H * 3_600_000);
  const g = state.guidance;
  const inNight = t => t >= start && t < end;

  const lines = [];
  let measured = false;
  for (const [id, list] of Object.entries(state.history || {})) {
    const rows = (list || []).filter(r => r.ok && r.temp != null && inNight(r.time)).sort((a, b) => a.time - b.time);
    if (rows.length < 10) continue;                // too few readings to say anything about the night
    measured = true;
    const temps = rows.map(r => r.temp);
    let outMin = 0;
    if (g && g.normal_band_c) {
      const [lo, hi] = g.normal_band_c;
      for (let i = 0; i < rows.length; i++) {
        const next = rows[i + 1]?.time ?? end;
        const dt = Math.min(next - rows[i].time, 5 * 60_000);   // a gap counts at most 5 minutes
        if (rows[i].temp < lo || rows[i].temp > hi) outMin += dt / 60_000;
      }
    }
    const out = Math.round(outMin);
    lines.push(`<li><b>القسم ${esc(id)}</b><span class="num">${num(Math.min(...temps))}–${num(Math.max(...temps))} °م</span>
      <span class="${out > 60 ? "tone-text-warn" : "muted"}">${out < 5 ? "ضمن الحرارة المناسبة طوال الليل"
        : `خارج الحرارة المناسبة ${out >= 90 ? countAr(Math.round(out / 60), NOUN.hour) : countAr(out, NOUN.minute)}`}</span></li>`);
  }
  if (!measured) return "";

  const acts = (state.actions || []).filter(a => a.time && inNight(a.time));
  const auto = acts.filter(a => !a.todo && a.device && a.status === "done" && (a.category === "A" || a.category === "B")).length;
  const tasks = acts.filter(a => a.device === "worker_task" || a.todo != null).length;
  const asked = (state.approvals || []).filter(ap => ap.time && inNight(ap.time)).length;
  const facts = [
    auto ? `ضبط النظام المعدات ${countAr(auto, NOUN.time)} بنفسه` : "لم يحتج النظام لتحريك المعدات",
    asked ? `طلب موافقتك ${countAr(asked, NOUN.time)}` : "",
    tasks ? `أرسل للعامل ${tasks === 1 ? "مهمة واحدة" : tasks === 2 ? "مهمتين" : `${tasks} ${tasks <= 10 ? "مهام" : "مهمة"}`}` : "",
  ].filter(Boolean);

  return `<section class="card night-card" aria-labelledby="nightTitle">
    <header class="card-head-row"><h2 id="nightTitle">${icon("moon")}الليلة الماضية</h2><span class="muted small num">20:00–06:00</span></header>
    <ul class="night-list">${lines.join("")}</ul>
    <p class="night-facts">${facts.map(esc).join(" · ")}</p>
  </section>`;
}
