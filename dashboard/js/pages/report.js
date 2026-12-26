// «التقرير»: today's numbers for the open house, the same report the owner gets on Telegram
// each morning, built live (GET /report?store=false, so opening the page logs nothing).
// Then the impact measures we can measure, what the agent and the rules did, and system health.

import * as api from "../api.js";
import { esc, num } from "../format.js";
import { tip, empty, skeleton, icon } from "../bits.js";
import { CATEGORY, countAr, NOUN } from "../labels.js";
import { can } from "../perm.js";

let data = null, err = "", loadedAt = 0, hours = 24, busy = false;
let sys = null, usage = null, today = null;   // today = GET /impact?days=1: the same figures as «الأثر»
let root = null, st = null;

export function render(el, state) {
  root = el; st = state;
  if (!busy && Date.now() - loadedAt > 60_000) load();
  draw();
}

let loadSeq = 0;
async function load() {
  const my = ++loadSeq;
  busy = true; loadedAt = Date.now();
  try {
    const [rep, db, llm, imp] = await Promise.all([
      api.getReport(hours),
      api.getDbStatus().catch(() => null),
      showAi() ? api.getLlmUsage(hours).catch(() => null) : null,
      can(st, "house") ? api.getImpact(1).catch(() => null) : null,     // the worker has no «الأثر» (404)
    ]);
    if (my !== loadSeq) return;       // the range changed while this was loading
    data = rep; sys = db; usage = llm; today = imp; err = "";
  } catch (e) {
    if (my !== loadSeq) return;
    err = e.status === 404 ? "نظام المدجنة نسخة أقدم لا تدعم التقرير المباشر." : e.message;
  } finally { if (my === loadSeq) { busy = false; draw(); } }
}

const range = v => v && v.min != null ? `${num(v.min)}–${num(v.max)}` : "—";

let drawnKey = "";
function draw() {
  if (!root) return;
  if (!data) {
    root.innerHTML = err ? `<div class="placeholder">${esc(err)}</div>` : `<div class="stack">${skeleton("card")}${skeleton("table", 4)}</div>`;
    return;
  }
  // the app re-renders every 30 s: unchanged data keeps the page as it is («نص التقرير» stays open, the scroll stays)
  const key = JSON.stringify([hours, data, sys, usage, today, !!st.guidance]);
  if (key === drawnKey && root.querySelector(".report-head")) return;
  drawnKey = key;
  const d = data.data, g = st.guidance;
  const secs = Object.entries(d.sections || {});
  // one value per measure: hours outside and response time are «الأثر»'s numbers for today (GET /impact)
  const day = today?.temperature?.daily?.at(-1);
  const resp = today?.response || {};
  const k = d.acks || {}, a = d.actions || {}, ap = d.approvals || {}, u = usage || d.llm || {};
  const ai = showAi();
  const tokens = (u.prompt_tokens || 0) + (u.completion_tokens || 0);

  root.innerHTML = `
    <div class="stack">
      <div class="report-head">
        <p class="report-meta">التقرير نفسه الذي يصلك كل صباح، محسوباً الآن ${tip("يصل عبر تيليجرام إن كان مربوطاً، وتختار وقته أو توقفه من «الإعدادات».")}</p>
        <div class="seg" id="rpRange">
          ${[6, 24, 72].map(h => `<button type="button" data-h="${h}" aria-selected="${h === hours}">${h === 72 ? "3 أيام" : h === 6 ? "6 ساعات" : "24 ساعة"}</button>`).join("")}
        </div>
      </div>

      <div class="kpis portal-kpis">
        ${today ? `<a class="card kpi kpi-link" href="#impact"><div class="label">ساعات خارج الحرارة المناسبة اليوم</div><div class="value">${day && day.hours_measured > 0 ? `<span class="num">${num(day.hours_outside)}</span> <small>ساعة</small>` : "—"}</div><div class="sub muted small">${day && day.hours_measured > 0 ? `متوسط الأقسام · عن ${num(day.hours_measured)} ساعة فيها قراءات` : "لا قياسات اليوم بعد"}</div></a>
        <a class="card kpi kpi-link" href="#impact"><div class="label">زمن الاستجابة اليوم</div><div class="value">${resp.count ? `<span class="num">${num(resp.median_min)}</span> <small>دقيقة</small>` : "—"}</div><div class="sub muted small">${resp.count ? `اليوم، من ${resp.count === 1 ? "حالة واحدة" : resp.count === 2 ? "حالتين" : `${resp.count} ${resp.count <= 10 ? "حالات" : "حالة"}`}` : "لا حالات اليوم"}</div></a>` : ""}
        <div class="card kpi"><div class="label">أوامر للمعدات ${periodAr(hours)}</div><div class="value num">${k.commands || 0}</div><div class="sub muted small">${k.median_ms != null ? (k.median_ms < 2000 ? "أكّدها الجهاز فوراً" : `أكّدها الجهاز خلال ${num(k.median_ms / 1000, 0)} ثوانٍ`) : "لا توجد أوامر"}</div></div>
        <div class="card kpi"><div class="label">طلبات موافقة ${periodAr(hours)}</div><div class="value num">${(ap.approved || 0) + (ap.rejected || 0) + (ap.expired || 0) + (ap.pending || 0)}</div><div class="sub muted small">قُبل ${ap.approved || 0} · رُفض ${ap.rejected || 0} · انتهى ${ap.expired || 0}</div></div>
      </div>

      <section class="card">
        <h2>الأقسام</h2>
        <div class="table-wrap"><table class="table report-table stackable">
          <thead><tr><th>القسم</th><th>الحرارة (أدنى–أعلى)</th><th>المعدّل</th><th>خارج الحرارة المناسبة</th><th>الرطوبة</th><th>أعلى أمونيا</th><th class="opt">أعلى CO₂</th><th>الماء اليوم</th><th class="opt">قراءات</th></tr></thead>
          <tbody>${secs.map(([id, s]) => {
            const w = s.water || {};
            const nh3Bad = g && s.nh3?.max > g.nh3_max_ppm, co2Bad = g && s.co2?.max > g.co2_max_ppm;
            const wTone = w.alert ? "tone-warn" : "";
            return `<tr>
              <td class="row-head"><b>القسم ${esc(id)}</b></td>
              <td class="num" data-label="الحرارة (أدنى–أعلى)">${range(s.temp)} °م</td>
              <td class="num" data-label="المعدّل">${s.temp?.avg != null ? num(s.temp.avg) + " °م" : "—"}</td>
              <td class="num ${s.hours_outside_band > 2 ? "tone-text-warn" : ""}" data-label="خارج الحرارة المناسبة">${num(s.hours_outside_band || 0)} س</td>
              <td class="num" data-label="الرطوبة">${range(s.rh)} %</td>
              <td class="num ${nh3Bad ? "tone-text-crit" : ""}" data-label="أعلى أمونيا">${s.nh3?.max != null ? num(s.nh3.max) : "—"} ppm</td>
              <td class="num opt ${co2Bad ? "tone-text-crit" : ""}" data-label="أعلى CO₂">${s.co2?.max != null ? num(s.co2.max, 0) + " ppm" : "—"}</td>
              <td class="${wTone}" data-label="الماء اليوم"><span class="cell"><span class="num">${w.today_l != null ? num(w.today_l) : "—"}</span> ل
                ${w.expected_l && !w.note ? `<div class="small muted">المتوقع ${num(w.expected_l.low)}–${num(w.expected_l.high)}</div>` : ""}
                ${w.note ? `<div class="small muted">${/less than [\d.]+ h/.test(w.note) ? "تُجمع البيانات" : esc(w.note_ar || "")}</div>` : ""}
                ${(w.alert_reasons_ar || []).map(r => `<div class="small tone-text-warn">${esc(r)}</div>`).join("")}</span></td>
              <td class="num opt" data-label="قراءات">${num(s.readings, 0)}${s.sensor_fault_readings ? ` <span class="tag warn">${s.sensor_fault_readings} عطل</span>` : ""}</td>
            </tr>`;
          }).join("")}</tbody>
        </table></div>
      </section>

      <div class="report-cols">
        <section class="card">
          <h2>ما فعله المساعد والقواعد ${tip("قواعد الأمان الثابتة تقرّر كيف يُنفَّذ كل اقتراح: تلقائياً ضمن الحدود، أو بعد فحص الشروط، أو بعد موافقتك، أو تمنعه.")}</h2>
          ${(a.A || 0) + (a.B || 0) + (a.C || 0) + (a.REJECT || 0) ? `<ul class="bars">
            ${bar(CATEGORY.A.label, a.A, "ok", CATEGORY.A.tip)}${bar(CATEGORY.B.label, a.B, "cold", CATEGORY.B.tip)}${bar(CATEGORY.C.label, a.C, "warn", CATEGORY.C.tip)}${bar(CATEGORY.REJECT.label, a.REJECT, "crit", CATEGORY.REJECT.tip)}
          </ul>` : empty("info", "لا توجد إجراءات في هذه الفترة", "كانت الأقسام ضمن الحدود أو لم يحتج المساعد إلى التدخّل")}
          ${k.commands ? `<p class="hint">أوامر المعدات: نُفّذ ${k.by_status?.done || 0}، رفضه جهاز القسم ${k.by_status?.refused || 0}، بلا تأكيد ${k.by_status?.no_ack || 0}${k.max_ms != null ? ` · أبطأ تأكيد ${k.max_ms < 1000 ? "أقل من ثانية" : `${num(k.max_ms / 1000, 1)} ثانية`}` : ""}.</p>` : ""}
        </section>
        ${ai ? `<section class="card">
          <h2>الذكاء الاصطناعي</h2>
          <dl class="facts">
            <div><dt>مرات سؤال المساعد</dt><dd class="num">${u.calls || 0}</dd></div>
            <div><dt>حجم النص المتبادل (رموز)</dt><dd class="num">${tokens.toLocaleString("en")}</dd></div>
            <div><dt>الكلفة</dt><dd>${u.cost_usd != null ? `<span class="num">$${num(u.cost_usd, 3)}</span>` : `<span class="muted">لم تُضبط الأسعار</span>`}</dd></div>
          </dl>
          <p class="hint">يستلم المساعد قراءات المزرعة فقط، دون أي بيانات شخصية.</p>
        </section>` : ""}
      </div>

      <a class="link-line" href="#impact">${icon("chart")}مقاييس الأثر (النفوق، الزيارات الليلية، الطاقة، الوزن) في صفحة «الأثر» ←</a>

      ${sys && ai ? systemCard(sys) : ""}

      <details class="card raw-report"><summary>نص التقرير</summary>${reportHtml(ai ? data.text : data.text.split("\n").filter(l => !/^(المساعد الذكي|الذكاء الاصطناعي):/.test(l)).join("\n"))}</details>
    </div>`;
  root.querySelectorAll("#rpRange [data-h]").forEach(b => b.addEventListener("click", () => {
    hours = +b.dataset.h; data = null; loadedAt = 0; draw(); load();
  }));
}

/** AI usage and cost are for the platform admin (and the team's own dashboard without sign-in), not owners or workers. */
function showAi() {
  return !st.me || st.me.role === "admin";
}

function systemCard(s) {
  const mb = s.size_bytes != null ? s.size_bytes / 1e6 : null;
  // the backup file is named flockguard-YYYY-MM-DD[...].db: show its day like every other date
  const bm = s.last_backup ? String(s.last_backup).match(/(\d{4})-(\d{2})-(\d{2})/) : null;
  const backup = s.last_backup ? (bm ? `${bm[3]}/${bm[2]}/${bm[1]}` : "موجودة") : null;
  const r = s.rows || {};
  const ok = s.journal_mode === "wal" && s.schema_version === s.latest_version;
  return `
    <section class="card">
      <header class="card-head-row"><h2>صحة النظام</h2><span class="pill ${ok ? "tone-ok" : "tone-warn"}">${ok ? "سليم" : "يحتاج انتباهاً"}</span></header>
      <dl class="facts sys-facts">
        <div><dt>قاعدة البيانات</dt><dd><span class="num">${mb != null ? num(mb, 1) : "—"}</span> ميغابايت · ${s.journal_mode === "wal" ? "محمية من انقطاع الكهرباء" : "غير محمية من انقطاع الكهرباء"}</dd></div>
        <div><dt>آخر نسخة احتياطية</dt><dd class="num">${backup ? esc(backup) : "<span class='tone-text-warn'>لا توجد</span>"}</dd></div>
        <div><dt>القراءات المحفوظة</dt><dd class="num">${(r.readings || 0).toLocaleString("en")}</dd></div>
        <div><dt>الأحداث / الإجراءات</dt><dd class="num">${(r.events || 0).toLocaleString("en")} / ${(r.actions || 0).toLocaleString("en")}</dd></div>
        <div><dt>تحديث قاعدة البيانات</dt><dd>${s.schema_version === s.latest_version ? "آخر إصدار" : `<span class="tone-text-warn">تحتاج تحديثاً</span>`}</dd></div>
      </dl>
    </section>`;
}

function bar(label, n, tone, title = "") {
  return `<li title="${esc(title)}"><span>${label}</span><b class="num">${n || 0}</b><i class="tone-bg-${tone}" style="--w:${Math.min(100, (n || 0) * 8)}%"></i></li>`;
}

/** The daily report text (the same one Telegram gets) as headings and lists in the page's own font:
 *  blocks are separated by blank lines; a block's first line without "•" is its heading. */
function reportHtml(text) {
  const bold = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  return `<div class="report-text">${String(text || "").split(/\n\s*\n/).map(block => {
    const lines = block.split("\n").map(l => l.trim()).filter(Boolean);
    if (!lines.length) return "";
    const head = !lines[0].startsWith("•") ? lines.shift() : null;
    const items = lines.filter(l => l.startsWith("•")).map(l => `<li>${bold(l.replace(/^•\s*/, ""))}</li>`);
    const rest = lines.filter(l => !l.startsWith("•")).map(l => `<p>${bold(l)}</p>`);
    return `<section>${head ? `<h4>${bold(head)}</h4>` : ""}${items.length ? `<ul>${items.join("")}</ul>` : ""}${rest.join("")}</section>`;
  }).join("")}</div>`;
}

// the chip's period, for the figures that follow it (the first two are always today's, like «الأثر»)
function periodAr(h) {
  return h === 72 ? "(آخر 3 أيام)" : h === 6 ? "(آخر 6 ساعات)" : "(آخر 24 ساعة)";
}
