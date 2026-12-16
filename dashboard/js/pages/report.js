// «التقرير»: today's numbers for the open house, the same report the owner gets on Telegram
// each morning, built live (GET /report?store=false, so opening the page logs nothing).
// Then the impact measures we can measure, what the agent and the rules did, and system health.

import * as api from "../api.js";
import { esc, num } from "../format.js";
import { tip, empty } from "../bits.js";

let data = null, err = "", loadedAt = 0, hours = 24, busy = false;
let sys = null, usage = null;
let root = null, st = null;

export function render(el, state) {
  root = el; st = state;
  if (!busy && Date.now() - loadedAt > 60_000) load();
  draw();
}

async function load() {
  busy = true; loadedAt = Date.now();
  try {
    const [rep, db, llm] = await Promise.all([
      api.getReport(hours),
      api.getDbStatus().catch(() => null),
      showAi() ? api.getLlmUsage(hours).catch(() => null) : null,
    ]);
    data = rep; sys = db; usage = llm; err = "";
  } catch (e) {
    err = e.status === 404 ? "البوابة نسخة أقدم لا تدعم التقرير المباشر." : e.message;
  } finally { busy = false; draw(); }
}

const range = v => v && v.min != null ? `${num(v.min)}–${num(v.max)}` : "—";

function draw() {
  if (!root) return;
  if (!data) {
    root.innerHTML = `<div class="placeholder">${err ? esc(err) : "جارٍ تحضير التقرير…"}</div>`;
    return;
  }
  const d = data.data, g = st.guidance;
  const secs = Object.entries(d.sections || {});
  const totalOut = secs.reduce((a, [, s]) => a + (s.hours_outside_band || 0), 0);
  const resp = secs.flatMap(([, s]) => (s.response_minutes || [])).filter(v => v != null);
  const k = d.acks || {}, a = d.actions || {}, ap = d.approvals || {}, u = usage || d.llm || {};
  const ai = showAi();
  const tokens = (u.prompt_tokens || 0) + (u.completion_tokens || 0);

  root.innerHTML = `
    <div class="stack">
      <div class="report-head">
        <p class="report-meta">عمر الفوج <b class="num">${num(d.age_days, 0)}</b> يوم · الحرارة المستهدفة <b class="num">${num(d.target_temp_c)}</b> °م ${tip("التقرير نفسه الذي يصل إلى المالك عبر تيليجرام كل صباح، محسوباً الآن من قاعدة البيانات.")}</p>
        <div class="seg" id="rpRange">
          ${[6, 24, 72].map(h => `<button type="button" data-h="${h}" aria-selected="${h === hours}">${h === 72 ? "3 أيام" : h + " ساعة"}</button>`).join("")}
        </div>
      </div>

      <div class="kpis portal-kpis">
        <div class="card kpi"><div class="label">ساعات خارج نطاق الراحة</div><div class="value"><span class="num">${trim(totalOut)}</span> <small>ساعة</small></div><div class="sub muted small">كل الأقسام مجتمعة</div></div>
        <div class="card kpi"><div class="label">من الانحراف إلى الإجراء</div><div class="value">${resp.length ? `<span class="num">${num(median(resp))}</span> <small>دقيقة</small>` : "—"}</div><div class="sub muted small">الوسيط${resp.length ? ` من ${resp.length}` : ""}</div></div>
        <div class="card kpi"><div class="label">أوامر للمعدات</div><div class="value num">${k.commands || 0}</div><div class="sub muted small">${k.median_ms != null ? `تأكيد العقدة خلال ${num(k.median_ms, 0)} ms` : "لا توجد أوامر"}</div></div>
        <div class="card kpi"><div class="label">طلبات موافقة</div><div class="value num">${(ap.approved || 0) + (ap.rejected || 0) + (ap.expired || 0) + (ap.pending || 0)}</div><div class="sub muted small">قُبل ${ap.approved || 0} · رُفض ${ap.rejected || 0} · انتهى ${ap.expired || 0}</div></div>
      </div>

      <section class="card">
        <h2>الأقسام</h2>
        <div class="table-wrap"><table class="table report-table">
          <thead><tr><th>القسم</th><th>الحرارة (أدنى–أعلى)</th><th>المعدّل</th><th>خارج النطاق</th><th class="opt">الرطوبة</th><th>الأمونيا الأعلى</th><th class="opt">CO₂ الأعلى</th><th>الماء اليوم</th><th class="opt">قراءات</th></tr></thead>
          <tbody>${secs.map(([id, s]) => {
            const w = s.water || {};
            const nh3Bad = g && s.nh3?.max > g.nh3_max_ppm, co2Bad = g && s.co2?.max > g.co2_max_ppm;
            const wTone = w.alert ? "tone-warn" : "";
            return `<tr>
              <td><b>القسم ${esc(id)}</b></td>
              <td class="num">${range(s.temp)} °</td>
              <td class="num">${s.temp?.avg != null ? num(s.temp.avg) + " °" : "—"}</td>
              <td class="num ${s.hours_outside_band > 2 ? "tone-text-warn" : ""}">${num(s.hours_outside_band || 0)} س</td>
              <td class="num opt">${range(s.rh)} %</td>
              <td class="num ${nh3Bad ? "tone-text-crit" : ""}">${s.nh3?.max != null ? num(s.nh3.max) : "—"} ppm</td>
              <td class="num opt ${co2Bad ? "tone-text-crit" : ""}">${s.co2?.max != null ? num(s.co2.max, 0) : "—"}</td>
              <td class="${wTone}"><span class="num">${w.today_l != null ? num(w.today_l) : "—"}</span> ل
                ${w.expected_l && !w.note ? `<div class="small muted">المتوقع ${num(w.expected_l.low)}–${num(w.expected_l.high)}</div>` : ""}
                ${w.note ? `<div class="small muted">${/less than [\d.]+ h/.test(w.note) ? "تُجمع البيانات" : esc(w.note_ar || "")}</div>` : ""}
                ${(w.alert_reasons_ar || []).map(r => `<div class="small tone-text-warn">${esc(r)}</div>`).join("")}</td>
              <td class="num opt">${s.readings}${s.sensor_fault_readings ? ` <span class="tag warn">${s.sensor_fault_readings} عطل</span>` : ""}</td>
            </tr>`;
          }).join("")}</tbody>
        </table></div>
      </section>

      <div class="report-cols">
        <section class="card">
          <h2>ما فعله الوكيل والقواعد ${tip("يصنّف محرّك القواعد الثابت كل إجراء يقترحه الوكيل: A تلقائي، B بعد فحوص، C بموافقة المالك، أو مرفوض.")}</h2>
          ${(a.A || 0) + (a.B || 0) + (a.C || 0) + (a.REJECT || 0) ? `<ul class="bars">
            ${bar("تلقائي (A)", a.A, "ok")}${bar("بشروط (B)", a.B, "cold")}${bar("بموافقة المالك (C)", a.C, "warn")}${bar("رفضته القواعد", a.REJECT, "crit")}
          </ul>` : empty("check", "لا توجد إجراءات في هذه الفترة", "كانت الأقسام ضمن الحدود أو لم يحتج الوكيل إلى التدخّل")}
          ${k.commands ? `<p class="hint">أوامر المعدات: نُفّذ ${k.by_status?.done || 0}، رفضه ESP32 ${k.by_status?.refused || 0}، بلا تأكيد ${k.by_status?.no_ack || 0}${k.max_ms != null ? ` · أبطأ تأكيد ${num(k.max_ms, 0)} ms` : ""}.</p>` : ""}
        </section>
        ${ai ? `<section class="card">
          <h2>الذكاء الاصطناعي</h2>
          <dl class="facts">
            <div><dt>استدعاءات</dt><dd class="num">${u.calls || 0}</dd></div>
            <div><dt>رموز (tokens)</dt><dd class="num">${tokens.toLocaleString("en")}</dd></div>
            <div><dt>الكلفة</dt><dd>${u.cost_usd != null ? `<span class="num">$${num(u.cost_usd, 3)}</span>` : `<span class="muted">لم تُضبط الأسعار</span>`}</dd></div>
          </dl>
          <p class="hint">يستلم الوكيل قراءات المزرعة فقط، دون أي بيانات شخصية.</p>
        </section>` : ""}
      </div>

      ${impactCard(d.flock_log)}

      ${sys ? systemCard(sys) : ""}

      <details class="card raw-report"><summary>نص التقرير</summary>${reportHtml(ai ? data.text : data.text.split("\n").filter(l => !l.startsWith("الذكاء الاصطناعي:")).join("\n"))}</details>
    </div>`;
  root.querySelectorAll("#rpRange [data-h]").forEach(b => b.addEventListener("click", () => {
    hours = +b.dataset.h; data = null; loadedAt = 0; draw(); load();
  }));
}

const FUEL = { diesel_l: "لتر مازوت", coal_kg: "كغ فحم", gas_kg: "كغ غاز", wood_kg: "كغ حطب" };

/** Table 11: two measures come from the sensors (above), three from the flock log people fill in. */
function impactCard(f) {
  const t = tip("من الجدول 11 في المقترح. تُقاس ساعات خارج النطاق والوقت من الانحراف إلى الإجراء تلقائياً (في الأعلى). ويُدخل المالك والعامل النفوق وزيارات الليل والطاقة في «سجل الفوج» في النظرة العامة أو عبر تيليجرام. ولا نعلن أي تحسّن قبل الاختبار.");
  if (!f) return `<section class="card"><h2>مقاييس الأثر ${t}</h2>${empty("task", "البوابة نسخة أقدم لا تدعم سجل الفوج")}</section>`;
  const m = f.mortality, energy = [
    ...Object.entries(f.fuel || {}).map(([u, v]) => `${num(v, v % 1 ? 1 : 0)} ${FUEL[u] || u}`),
    ...(f.electricity_kwh ? [`${num(f.electricity_kwh, 0)} كيلوواط ساعي`] : []),
  ];
  const cell = (label, value, sub, missing) => `
    <div class="impact ${missing ? "missing" : ""}"><span>${label}</span>
      <b>${missing ? "لم يُسجَّل بعد" : value}</b><small>${sub}</small></div>`;
  return `
    <section class="card">
      <header class="card-head-row"><h2>مقاييس الأثر ${t}</h2><span class="tag">مدخل يدوياً</span></header>
      <div class="impact-grid">
        ${cell("النفوق في الفوج", `<span class="num">${m.flock}</span> طير${m.pct != null ? ` · <span class="num">${num(m.pct, 2)}%</span>` : ""}`,
          m.past_avg != null ? `متوسط الأفواج السابقة <span class="num">${m.past_avg}</span>` : `من <span class="num">${f.birds}</span> طير · اليوم <span class="num">${m.today}</span>`, !m.flock)}
        ${cell("زيارات الليل", `<span class="num">${f.night_visits.week}</span> هذا الأسبوع`, `في الفوج كله <span class="num">${f.night_visits.flock}</span>`, !f.night_visits.flock)}
        ${cell("الطاقة في الفوج", energy.join("<br>"), "من الفواتير والوقود المشترى", !energy.length)}
      </div>
      ${f.past.length ? `<p class="hint">أفواج سابقة (من ذاكرة المالك): ${f.past.map(p => `${p.flock.replace("past-", "قبل ")} · نفوق ${p.mortality}`).join("، ")}</p>` : ""}
    </section>`;
}

/** AI usage and cost are for the platform admin (and the team's own dashboard without sign-in), not owners or workers. */
function showAi() {
  return !st.me || st.me.role === "admin";
}

function systemCard(s) {
  const mb = s.size_bytes != null ? s.size_bytes / 1e6 : null;
  const backup = s.last_backup ? s.last_backup.split("/").pop().replace(/^flockguard-|\.db$/g, "") : null;
  const r = s.rows || {};
  const ok = s.journal_mode === "wal" && s.schema_version === s.latest_version;
  return `
    <section class="card">
      <header class="card-head-row"><h2>صحة النظام</h2><span class="pill ${ok ? "tone-ok" : "tone-warn"}">${ok ? "سليم" : "يحتاج انتباهاً"}</span></header>
      <dl class="facts sys-facts">
        <div><dt>قاعدة البيانات</dt><dd><span class="num">${mb != null ? num(mb, 1) + " MB" : "—"}</span> · ${s.journal_mode === "wal" ? "محمية من انقطاع الكهرباء (WAL)" : esc(s.journal_mode || "")}</dd></div>
        <div><dt>آخر نسخة احتياطية</dt><dd class="num">${backup ? esc(backup) : "<span class='tone-text-warn'>لا توجد</span>"}</dd></div>
        <div><dt>القراءات المحفوظة</dt><dd class="num">${(r.readings || 0).toLocaleString("en")}</dd></div>
        <div><dt>الأحداث / الإجراءات</dt><dd class="num">${(r.events || 0).toLocaleString("en")} / ${(r.actions || 0).toLocaleString("en")}</dd></div>
        <div><dt>نسخة المخطط</dt><dd class="num">${s.schema_version}${s.schema_version !== s.latest_version ? ` (الأحدث ${s.latest_version})` : ""}</dd></div>
      </dl>
    </section>`;
}

function bar(label, n, tone) {
  return `<li><span>${label}</span><b class="num">${n || 0}</b><i class="tone-bg-${tone}" style="--w:${Math.min(100, (n || 0) * 8)}%"></i></li>`;
}

/** 0 → "0", 1.25 → "1.3": no "0.0" for an empty day. */
function trim(v) {
  return !v ? "0" : num(v, v >= 10 ? 0 : 1);
}

function median(xs) {
  const s = [...xs].sort((a, b) => a - b), m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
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
