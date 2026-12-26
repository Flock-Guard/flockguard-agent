// Arabic wording for actions, approvals and their results, shared by the
// approvals page (#26) and the decision log (#27).
// Devices and statuses come from gateway/flockguard/safety.py and actions.py.

export const DEVICES = {
  fan: "المراوح",
  curtain: "الشبابيك",
  heater: "الدفاية",
  mist: "الرذاذ",
  alarm: "الإنذار",
  worker_task: "مهمة للعامل",
  feed_schedule: "موعد العلف",
  notify_vet: "إبلاغ الطبيب البيطري",
  isolate_section: "عزل القسم",
  set_limits: "تغيير حدود الأمان",
  set_target_temp: "الحرارة المطلوبة للفوج",
};

// Devices on the ESP32 node: only these get a confirmation (ack) from the node.
// Messages (worker_task, notify_vet, feed_schedule) and set_target_temp do not.
export const NODE_DEVICES = new Set(["fan", "curtain", "heater", "mist", "alarm"]);

// Heater levels in this house (GET /house heating.levels): 1 = on/off, 2–3 = stages. Set by the app.
let heaterLevels = 3;
export function setHeaterLevels(n) { if (Number(n) >= 1) heaterLevels = Number(n); }
export const heaterHasLevels = () => heaterLevels > 1;
// devices the house settings say don't exist (mode «none»): never shown as «متوقفة»
const PROFILE_DEVICE = { fans: "fan", windows: "curtain", heating: "heater", mist: "mist", alarm: "alarm" };
let absentDevices = new Set();
export function setAbsentDevices(profile) {
  absentDevices = new Set(Object.entries(PROFILE_DEVICE).filter(([k]) => profile?.[k]?.mode === "none").map(([, d]) => d));
}
export const deviceAbsent = dev => absentDevices.has(dev);
/** Arabic number agreement (the -ين dual, as after a preposition, like the gateway): 1 واحد, 2 dual, 3–10 plural, 11+ singular accusative. */
export function countAr(n, [one, two, few, many]) {
  if (n == null || n === "" || !Number.isFinite(Number(n))) return "—";   // never «NaN يوماً» or «0 يوم» for a missing value
  n = Math.round(Number(n));
  if (n === 1) return one;
  if (n === 2) return two;
  const m = n % 100;
  return `${n} ${m >= 3 && m <= 10 ? few : m === 0 || m === 1 || m === 2 ? one.split(" ")[0] : many}`;
}
export const NOUN = {
  day: ["يوم واحد", "يومين", "أيام", "يوماً"],
  hour: ["ساعة واحدة", "ساعتين", "ساعات", "ساعة"],
  bird: ["طير واحد", "طيرين", "طيور", "طيراً"],
  case_: ["حالة واحدة", "حالتين", "حالات", "حالة"],
  record: ["سجل واحد", "سجلين", "سجلات", "سجلاً"],
  minute: ["دقيقة واحدة", "دقيقتين", "دقائق", "دقيقة"],
  flock: ["فوج واحد", "فوجين", "أفواج", "فوجاً"],
  time: ["مرة واحدة", "مرتين", "مرات", "مرة"],
};

/** One line in plain Arabic: "فتح الشبابيك إلى 60%", "الدفاية إلى المستوى 2", "موعد العلف: …" */
export function describeAction(a) {
  const dev = a.device;
  const v = a.value;
  switch (dev) {
    case "fan":     return Number(v) ? `المراوح إلى ${v}%` : "إطفاء المراوح";
    case "curtain": return Number(v) ? `فتح الشبابيك إلى ${v}%` : "إغلاق الشبابيك";
    case "heater":  return !Number(v) ? "إطفاء الدفاية" : heaterLevels > 1 ? `الدفاية إلى المستوى ${Number(v)}` : "تشغيل الدفاية";
    case "mist":    return `دورة رذاذ ${v} ثانية`;
    case "alarm":   return Number(v) ? "تشغيل الإنذار" : "إطفاء الإنذار";
    case "set_target_temp":
      return v === "auto" ? "إرجاع الحرارة المطلوبة إلى قيم الدليل" : `تغيير الحرارة المطلوبة إلى ${v} °م`;
    default:        return v != null && v !== "" ? `${DEVICES[dev] || dev}: ${v}` : (DEVICES[dev] || dev);
  }
}

// How an action runs, in farmer words; the rules' letter (A/B/C) only as a small tooltip.
export const CATEGORY = {
  A: { label: "تلقائياً", short: "تلقائياً", tone: "ok", tip: "الفئة A: ينفّذه النظام تلقائياً ضمن حدود الأمان" },
  B: { label: "بعد فحص الشروط", short: "بعد فحص الشروط", tone: "cold", tip: "الفئة B: ينفّذه النظام بعد فحص الشروط (الطقس، العمر، الحساسات)" },
  C: { label: "بعد موافقتك", short: "بعد موافقتك", tone: "hot", tip: "الفئة C: لا يُنفَّذ إلا بعد موافقة المالك" },
  REJECT: { label: "منعته القواعد", short: "منعته القواعد", tone: "crit", tip: "رفضته قواعد الأمان الثابتة" },
};

/** "تلقائياً" with the letter in a tooltip, as HTML. */
export function categoryChip(cat) {
  const c = CATEGORY[cat];
  return c ? `<span class="cat-chip tone-${c.tone}" title="${c.tip}">${c.short}</span>` : "";
}

export const APPROVAL_STATUS = {
  pending:  { label: "بانتظارك",        tone: "warn" },
  approved: { label: "تمت الموافقة",    tone: "ok" },
  rejected: { label: "مرفوض",           tone: "muted" },
  expired:  { label: "انتهت المهلة",    tone: "crit" },
};

// Statuses from gateway/flockguard/actions.py. A device's ack becomes
// "done" or f"device_{status}": device_refused, or device_no_ack from bus.py.
export const ACTION_STATUS = {
  executing: "قيد التنفيذ",
  done: "نُفّذ",
  saved: "حُفظ",
  waiting_approval: "بانتظار الموافقة",
  rejected_by_owner: "رُفض، لم يُنفَّذ",
  rejected_by_rules: "رفضته القواعد",
  expired: "انتهت المهلة، لم يُنفَّذ",
  device_refused: "رفضه الجهاز (حدود الأمان)",
  device_no_ack: "لم يؤكّد الجهاز، لا يُعدّ منفّذاً",
};

/** Arabic status. Pass the device so "done" says the node confirmed it only
 *  when there is a node: messages and the target temperature have none. */
export function actionStatus(s, device) {
  if (s === "done" && NODE_DEVICES.has(device)) return "نُفّذ وأكّده الجهاز";
  return ACTION_STATUS[s] || s;
}

/**
 * The gateway writes deviation problems in English (app.py / reference.py).
 * Translate the known patterns; anything else is shown as it is.
 */
export function problemText(p) {
  let m;
  const n = (v, d = 1) => Number(v).toLocaleString("en-US", { maximumFractionDigits: d });
  if ((m = p.match(/^temperature ([\d.]+)°C is ([+-][\d.]+)°C (above|below) target ([\d.]+)°C/))) {
    return `الحرارة ${n(m[1])} °م، ${m[3] === "above" ? "أعلى" : "أقل"} من الهدف ${n(m[4])} بـ ${n(Math.abs(Number(m[2])))} °م`;
  }
  if ((m = p.match(/^ammonia ([\d.]+) ppm > ([\d.]+) ppm/))) return `الأمونيا ${n(m[1])} ppm فوق الحد ${n(m[2], 0)}`;
  if ((m = p.match(/^CO2 ([\d.]+) ppm > ([\d.]+) ppm/))) return `CO₂ ${n(m[1], 0)} ppm فوق الحد ${n(m[2], 0)}`;
  if ((m = p.match(/^RH ([\d.]+)% is below ([\d.]+)% for the flock age/))) return `الرطوبة ${n(m[1])}%، أقل من ${n(m[2])}% المناسبة لعمر الفوج (الهواء الجاف يجفّف الطيور)`;
  if ((m = p.match(/^RH ([\d.]+)% is above ([\d.]+)% for the flock age/))) return `الرطوبة ${n(m[1])}%، أعلى من ${n(m[2])}% المناسبة لعمر الفوج (تبلّل الفرشة)`;
  if ((m = p.match(/^RH ([\d.]+)% is below ([\d.]+)% at ([\d.]+)°C/))) return `الرطوبة ${n(m[1])}%، أقل من ${n(m[2])}% والحرارة ${n(m[3])} °م (تضر بالأداء)`;
  if (/^sensor fault/.test(p)) return "عطل في حساس أو لا توجد بيانات";
  if ((m = p.match(/^no readings for ([\d.]+) min/))) return `لا قراءات منذ ${n(m[1], 0)} دقيقة (انقطاع كهرباء أو اتصال)`;
  return p;
}

/** The rules engine's reasons: the gateway sends an Arabic copy (reasons_ar)
 *  next to the English one the agent reads; older events have only English. */
export function reasonsOf(d) {
  return d.reasons_ar && d.reasons_ar.length ? d.reasons_ar : (d.reasons || []);
}

/** "أكّد الجهاز فوراً" (or "خلال N ثوانٍ") from an action's ack_ms, or "". */
export function ackTime(act) {
  if (!act || act.ack_ms == null) return "";
  const ms = Number(act.ack_ms);
  if (ms < 2000) return "أكّد الجهاز فوراً";                     // a farmer doesn't read milliseconds
  return `أكّد الجهاز خلال ${Math.round(ms / 1000)} ثوانٍ`;
}

/** Equipment line for a section card: "المراوح 60% · الشبابيك 30% · الدفاية مطفأة". */
export function devicesLine(dev) {
  if (!dev) return "";
  const on = v => Number(v) > 0;
  const parts = [];
  if (dev.fan != null) parts.push(`المراوح ${Math.round(dev.fan)}%`);
  if (dev.curtain != null) parts.push(on(dev.curtain) ? `الشبابيك ${Math.round(dev.curtain)}%` : "الشبابيك مغلقة");
  if (dev.heater != null) parts.push(!on(dev.heater) ? "الدفاية مطفأة" : heaterLevels > 1 ? `الدفاية المستوى ${Math.round(dev.heater)}` : "الدفاية تعمل");
  if (dev.mist != null && on(dev.mist)) parts.push("الرذاذ يعمل");
  if (dev.alarm != null && on(dev.alarm)) parts.push("الإنذار يعمل");
  return parts.join(" · ");
}

/** Reasons the gateway itself writes in English (the agent's are in Arabic). */
export function reasonText(r) {
  if (!r) return r;
  const m = /^emergency rule: approval #(\d+) expired in a critical state/.exec(r);
  if (m) return `قاعدة الطوارئ: انتهت مهلة الطلب #${m[1]} والحالة حرجة`;
  // The gateway's humidity purge keeps its reason while the air dries a little (rounded "69% فوق 70%"):
  // never show a number "above" a bigger limit.
  return String(r).replace(/الرطوبة (\d+)% فوق (\d+)%/g, (all, a, b) => Number(a) > Number(b) ? all : `الرطوبة ${a}%، قريبة من الحد ${b}%`);
}

/** "dashboard" / "telegram:123" / "timeout" → who decided, in Arabic */
export function decidedBy(by) {
  if (!by) return "—";
  if (by === "timeout") return "لا رد";
  // The dashboard has no login, so it cannot say who pressed the button.
  if (by === "dashboard") return "من اللوحة";
  if (by.startsWith("telegram")) return "المالك · تيليجرام";
  return by;
}
