// One answer per section: the single most important thing to know and do, in farmer words.
// Several problems at once never give two advices that fight each other («افتح الشبابيك» above
// «لا تفتح الشبابيك»): the problems are ranked (sensor > critical heat/cold > heat > cold > bad air
// > humidity), the top one gives the sentence and the action, and the action already takes the
// others into account. Lower problems become a short «وأيضاً» line that agrees with the action.
// The house profile (GET /house) decides the wording: a device the house hasn't is never advised,
// one the worker runs by hand is said as the worker's job, one the system runs as the system's.

import { num } from "./format.js";

/** Acceptable humidity for the flock's age, [lo, hi] (either may be null). */
export function rhBand(g) {
  const [lo, hi] = (g && g.rh_acceptable_pct_for_age) || [];
  return [lo ?? null, hi ?? null];
}

/** "dry" | "humid" | "" for a healthy reading. */
export function rhState(rh, g) {
  const [lo, hi] = rhBand(g);
  if (rh == null || !g) return "";
  if (lo != null && rh < lo) return "dry";
  if (hi != null && rh > hi) return "humid";
  return "";
}

/** «ريحة الأمونيا» in three words: [word, tone]. ppm stays in the details. */
export function ammoniaWord(nh3, g) {
  if (nh3 == null || !g) return ["غير معروفة", "muted"];
  if (nh3 > g.nh3_max_ppm) return ["عالية", nh3 > 2 * g.nh3_max_ppm ? "crit" : "hot"];
  if (nh3 > (g.nh3_ideal_ppm ?? g.nh3_max_ppm / 2)) return ["متوسطة", "ok"];
  return ["قليلة", "ok"];
}

/** How each device is worked in this house: auto | manual | none, or "" when the house is not known. */
function modes(profile) {
  if (!profile) return { windows: "", fans: "", mist: "", heat: "" };
  const m = k => (profile[k] && profile[k].mode) || "none";
  const h = profile.heating || {};
  return { windows: m("windows"), fans: m("fans"), mist: m("mist"), heat: !h.fuel || h.fuel === "none" ? "none" : h.mode || "manual" };
}

// [the deed as a noun (for «النظام يتولّى …» / «على العامل …»), the same as an order to the reader]
const DEED = {
  openAll:    ["فتح الشبابيك كلها", "افتح الشبابيك كلها"],
  openMore:   ["فتح الشبابيك أكثر", "افتح الشبابيك أكثر"],
  openLittle: ["فتح الشبابيك فتحة صغيرة لتجديد الهواء", "افتح الشبابيك فتحة صغيرة لتجديد الهواء"],
  close:      ["إغلاق الشبابيك", "أغلق الشبابيك"],
  fansOn:     ["تشغيل المراوح", "شغّل المراوح"],
  heatUp:     ["رفع الدفاية", "ارفع الدفاية"],
  heatDown:   ["إطفاء الدفاية أو خفضها", "أطفئ الدفاية أو اخفضها"],
};
const DEVICE_OF = { openAll: "windows", openMore: "windows", openLittle: "windows", close: "windows", fansOn: "fans", heatUp: "heat", heatDown: "heat" };

const and = list => list.length < 2 ? (list[0] || "") : `${list.slice(0, -1).join("، و")}، و${list.at(-1)}`;

/** One sentence for several deeds, grouped by who does them. Deeds on a device the house hasn't are left out. */
function deeds(keys, md) {
  const plain = [], auto = [], hand = [];
  for (const k of keys) {
    const mode = md[DEVICE_OF[k]];
    if (mode === "none") continue;
    if (mode === "auto") auto.push(DEED[k][0]);
    else if (mode === "manual") hand.push(DEED[k][0]);
    else plain.push(DEED[k][1]);
  }
  const parts = [];
  if (plain.length) parts.push(and(plain));
  if (auto.length) parts.push(`النظام يتولّى ${and(auto)}`);
  if (hand.length) parts.push(`على العامل ${and(hand)}`);
  return parts.join("، و");
}

const sentence = (...bits) => {
  const t = bits.filter(Boolean).join("، ");
  return t ? t.replace(/^و/, "") + "." : "";
};

/**
 * The advice for one section, or null when it is normal.
 * x: {id, r, st (status.classify), water: {alert, low}}; g: /guidance; profile: /house profile.
 * Returns {section, tone, ico, what, todo, also: [], why: []}.
 */
export function sectionAdvice(x, g, profile) {
  const { r, st } = x;
  const md = modes(profile);
  const why = [...(st.problems || [])];
  const also = [];
  // tone "watch": mild and being handled or only to keep an eye on (calm «للمتابعة», not a yellow «انتبه»)
  const out = (tone, ico, what, todo) => ({ section: x.id, tone, ico, what, todo, also, why });

  // water is the lowest: a line under the main advice, or the advice itself when nothing else is wrong
  const water = x.water?.alert ? ["الطيور تشرب أقل من المعتاد", "افحص خطوط الشرب والمناهل."]
    : x.water?.low ? ["خزان الماء منخفض", "املأ الخزان."] : null;
  const addWater = () => { if (water) also.push(`${water[0]}: ${water[1]}`); };

  if (st.level === "stale") return out("muted", "wifi", "لا تصل قراءات من القسم", "تأكّد من الكهرباء واتصال جهاز القياس.");
  if (st.level === "fault") { addWater(); return out("crit", "wifi", "جهاز القياس في القسم لا يعمل جيداً", "افحص الحساس، أو اتصل بالدعم. لا تعتمد على أرقامه حتى يُصلح."); }
  if (!r) return null;

  const hum = r.ok ? rhState(r.rh, g) : "";
  if (hum) {
    const [lo, hi] = rhBand(g);
    const line = hum === "dry" ? `الرطوبة ${num(r.rh, 0)}%، أقل من ${num(lo, 0)}% المناسبة لعمر الفوج`
      : `الرطوبة ${num(r.rh, 0)}%، أعلى من ${num(hi, 0)}% المناسبة لعمر الفوج`;
    // status.classify may already list humidity: one line per reason in «ليش؟»
    if (!why.some(w => w.startsWith("الرطوبة"))) why.push(line);
  }
  const airBad = st.nh3 !== "ok" || st.co2 !== "ok";
  const airCrit = st.nh3 === "crit";
  const mist = md.mist !== "none" && hum === "dry";
  const veryCold = st.temp === "crit" && st.dt < 0;      // "crit" is far from the target, on either side
  const noVent = md.windows === "none" && md.fans === "none";
  const heatAlso = () => {
    if (airBad) also.push("الهواء ثقيل، والتهوية نفسها تجدّده.");
    if (hum === "humid") also.push("الرطوبة عالية، والتهوية تخفّفها.");
  };

  // 1. heat
  if ((st.temp === "crit" && !veryCold) || st.temp === "hot") {
    const crit = st.temp === "crit";
    const todo = sentence(
      deeds(["heatDown", crit ? "openAll" : "openMore", "fansOn"], md),
      mist ? "والرذاذ يساعد لأن الهواء جاف" : "",
      noVent ? "خفّف الحركة في العنبر" : "",
      "وتأكّد أن الماء يصل إلى الطيور");
    heatAlso(); addWater();
    return out(crit ? "crit" : "hot", "thermo", crit ? "الجو حار جداً" : "الجو حار", todo);
  }
  if (st.temp === "warn") {
    const todo = airBad
      ? sentence(deeds(["openMore", "fansOn"], md) || "جدّد الهواء", "فالجو أدفأ قليلاً والهواء ثقيل")
      : sentence("راقب الطيور", deeds(["openMore"], md) ? `وإذا كانت تلهث: ${deeds(["openMore"], md)}` : "");
    if (hum === "humid") also.push("الرطوبة عالية، والتهوية تخفّفها.");
    if (mist) also.push("الهواء جاف، والرذاذ يساعد.");
    addWater();
    return out(airBad || x.water?.alert || x.water?.low ? "warn" : "watch", "thermo", "الجو أدفأ قليلاً من المطلوب", todo);
  }
  // 2. cold: close up, but leave a small opening when the air is bad (never «أغلق» above «افتح»)
  if (st.temp === "cold" || veryCold) {
    const todo = sentence(deeds(["heatUp", airBad ? "openLittle" : "close"], md),
      md.heat === "none" ? "غطِّ الفتحات التي يدخل منها الهواء البارد" : "",
      "وراقب: الطيور المتجمّعة تشعر بالبرد");
    if (airBad) also.push("الهواء ثقيل، لذلك فتحة صغيرة فقط لا أكثر.");
    if (hum === "humid") also.push("الرطوبة عالية: افحص الفرشة والمناهل من التسريب.");
    if (hum === "dry") also.push("الهواء جاف، وإبقاء الشبابيك مغلقة يحفظ الرطوبة.");
    addWater();
    return out(veryCold ? "crit" : "cold", "thermo", veryCold ? "الجو بارد جداً على الطيور" : "الجو بارد على الطيور", todo);
  }
  // 3. bad air
  if (airBad) {
    const todo = sentence(deeds(airCrit ? ["openMore", "fansOn"] : ["openLittle"], md) || "جدّد الهواء",
      airCrit ? "وافحص الفرشة: المبلولة تطلق الأمونيا" : "");
    if (hum === "humid") also.push("الرطوبة عالية، وتجديد الهواء يخفّفها.");
    if (hum === "dry") also.push("الهواء جاف، فلا تفتح أكثر من اللازم.");
    addWater();
    return out(airCrit ? "crit" : st.nh3 === "warn" || st.co2 === "warn" ? "warn" : "watch", "wind", airCrit ? "الهواء ثقيل جداً" : "الهواء ثقيل", todo);
  }
  // 4. humidity
  if (hum === "dry") {
    addWater();
    return out(water ? "warn" : "watch", "water", "الهواء جاف", sentence(
      md.mist !== "none" ? (md.mist === "manual" ? "على العامل تشغيل الرذاذ قليلاً" : md.mist === "auto" ? "الرذاذ يساعد، والنظام يشغّله عند الحاجة" : "شغّل الرذاذ قليلاً إن وُجد") : "",
      md.windows !== "none" ? "ولا تفتح الشبابيك أكثر من اللازم" : "") || "راقب الطيور، وتأكّد أن الماء متوفر.");
  }
  if (hum === "humid") {
    addWater();
    return out(water ? "warn" : "watch", "water", "الرطوبة عالية", sentence(deeds(["openLittle"], md), "وافحص الفرشة والمناهل من التسريب"));
  }
  // 5. water only
  if (water) return { ...out("warn", "water", water[0], water[1]), also: [] };
  return null;
}
