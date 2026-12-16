// Arabic wording for actions, approvals and their results, shared by the
// approvals page (#26) and the decision log (#27).
// Devices and statuses come from gateway/flockguard/safety.py and actions.py.

export const DEVICES = {
  fan: "المراوح",
  curtain: "الستارة",
  heater: "الدفاية",
  mist: "الرذاذ",
  alarm: "الإنذار",
  worker_task: "مهمة للعامل",
  feed_schedule: "موعد العلف",
  notify_vet: "إبلاغ الطبيب البيطري",
  isolate_section: "عزل القسم",
  set_limits: "تغيير حدود الأمان",
  set_target_temp: "الحرارة المستهدفة للفوج",
};

// Devices on the ESP32 node: only these get a confirmation (ack) from the node.
// Messages (worker_task, notify_vet, feed_schedule) and set_target_temp do not.
export const NODE_DEVICES = new Set(["fan", "curtain", "heater", "mist", "alarm"]);

/** One line in plain Arabic: "فتح الستارة إلى 60%", "تشغيل الدفاية", "موعد العلف: …" */
export function describeAction(a) {
  const dev = a.device;
  const v = a.value;
  switch (dev) {
    case "fan":     return `المراوح إلى ${v}%`;
    case "curtain": return Number(v) ? `فتح الستارة إلى ${v}%` : "إغلاق الستارة";
    case "heater":  return Number(v) ? "تشغيل الدفاية" : "إطفاء الدفاية";
    case "mist":    return `دورة رذاذ ${v} ثانية`;
    case "alarm":   return Number(v) ? "تشغيل الإنذار" : "إطفاء الإنذار";
    case "set_target_temp":
      return v === "auto" ? "إرجاع الحرارة المستهدفة إلى قيم الدليل" : `تغيير الحرارة المستهدفة إلى ${v} °م`;
    default:        return v != null && v !== "" ? `${DEVICES[dev] || dev}: ${v}` : (DEVICES[dev] || dev);
  }
}

export const CATEGORY = {
  A: { label: "الفئة A · تلقائي", tone: "ok" },
  B: { label: "الفئة B · بعد فحوص", tone: "cold" },
  C: { label: "الفئة C · تحتاج موافقتك", tone: "hot" },
  REJECT: { label: "مرفوض من القواعد", tone: "crit" },
};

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
  waiting_approval: "بانتظار الموافقة",
  rejected_by_owner: "رُفض، لم يُنفَّذ",
  rejected_by_rules: "رفضته القواعد",
  expired: "انتهت المهلة، لم يُنفَّذ",
  device_refused: "رفضته العقدة (حدود الأمان)",
  device_no_ack: "لا تأكيد من العقدة، لا يُعدّ منفّذاً",
};

/** Arabic status. Pass the device so "done" says the node confirmed it only
 *  when there is a node: messages and the target temperature have none. */
export function actionStatus(s, device) {
  if (s === "done" && NODE_DEVICES.has(device)) return "نُفّذ بتأكيد العقدة";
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

/** "أكّدت العقدة خلال 44 ms" from an action's ack_ms, or "". */
export function ackTime(act) {
  if (!act || act.ack_ms == null) return "";
  const ms = Number(act.ack_ms);
  if (ms < 1) return "أكّدت العقدة فوراً (أقل من 1 ms)";
  return ms < 1000 ? `أكّدت العقدة خلال ${ms} ms` : `أكّدت العقدة خلال ${(ms / 1000).toFixed(1)} ث`;
}

/** Equipment line for a section card: "المراوح 60% · الستارة 30% · الدفاية مطفأة". */
export function devicesLine(dev) {
  if (!dev) return "";
  const on = v => Number(v) > 0;
  const parts = [];
  if (dev.fan != null) parts.push(`المراوح ${Math.round(dev.fan)}%`);
  if (dev.curtain != null) parts.push(`الستارة ${Math.round(dev.curtain)}%`);
  if (dev.heater != null) parts.push(on(dev.heater) ? "الدفاية تعمل" : "الدفاية مطفأة");
  if (dev.mist != null && on(dev.mist)) parts.push("الرذاذ يعمل");
  if (dev.alarm != null && on(dev.alarm)) parts.push("الإنذار يعمل");
  return parts.join(" · ");
}

/** Reasons the gateway itself writes in English (the agent's are in Arabic). */
export function reasonText(r) {
  if (!r) return r;
  const m = /^emergency rule: approval #(\d+) expired in a critical state/.exec(r);
  if (m) return `قاعدة الطوارئ: انتهت مهلة الطلب #${m[1]} والحالة حرجة`;
  return r;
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
