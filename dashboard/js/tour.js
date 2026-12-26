// A short first-visit tour: four bubbles that point at the main parts of the home page. Shown once per
// browser (kept in localStorage), skippable at any step, and replayed from «جولة سريعة» in the menu.
// A step whose target isn't on screen (a worker has no approvals; the phone folds the assistant) is skipped.

const KEY = "fg-tour-v1";

const STEPS = [
  { sel: ["#ovSections"], title: "الأقسام",
    text: "كل بطاقة قسم من العنبر. الكلمة واللون والشكل يقولان حاله: ● طبيعي، ○ للمتابعة، ▲ انتبه، ◆ خطر." },
  { sel: ['.nav [data-page="approvals"]', '.tabs [data-page="approvals"]', '[data-page="approvals"]'], title: "الموافقات",
    text: "لا يُنفَّذ أي قرار حساس قبل موافقتك. كل طلب يقول السبب وما سيحدث، وينتهي بعد 30 دقيقة إن لم تقرّر." },
  { sel: ['[data-page="tasks"]'], title: "المهام",
    text: "ما يحتاج يد العامل: النظام يكتبها بجملة واضحة، والعامل يضغط «تمّ» عند الإنجاز." },
  { sel: ['[data-page="flock"]'], title: "سجل الفوج",
    text: "سجّل النفوق ووزن العيّنات هنا، فيقيس النظام أثره على فوجك." },
  { sel: ["#chatCard", "#ovMore > summary"], title: "اسأل المساعد",
    text: "اكتب أو تكلّم بلهجتك، مثل «قيّم العنبر». يقرأ الحساسات والطقس ويقترح، والقواعد الثابتة تمنع أي خطوة خطرة." },
];

const visible = el => {
  if (!el) return false;
  // inside a folded <details> (the assistant on a phone) it is not on screen, only its summary line is
  const fold = el.closest("details:not([open])");
  if (fold && !(el.tagName === "SUMMARY" && el.parentElement === fold)) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden";
};
const find = step => step.sel.map(s => [...document.querySelectorAll(s)].find(visible)).find(Boolean);

let box = null;

export function maybeStartTour() {
  try { if (localStorage.getItem(KEY)) return; } catch { return; }
  if (new URLSearchParams(location.search).get("tour") === "0") return;   // e.g. while recording
  setTimeout(() => { if (document.querySelector("#ovSections .tile")) startTour(); }, 900);
}

export function startTour() {
  if (box) return;
  const steps = STEPS.filter(s => find(s));
  if (!steps.length) return;
  let i = 0;
  box = document.createElement("div");
  box.className = "tour";
  box.innerHTML = `<div class="tour-spot"></div>
    <div class="tour-tip" role="dialog" aria-modal="true" aria-labelledby="tourTitle">
      <div class="tour-count num"></div><h2 id="tourTitle"></h2><p></p>
      <div class="tour-btns"><button type="button" class="btn primary" data-next></button>
        <button type="button" class="btn ghost" data-skip>تخطَّ الجولة</button></div>
    </div>`;
  document.body.append(box);
  const spot = box.querySelector(".tour-spot"), tip = box.querySelector(".tour-tip");
  const end = () => {
    try { localStorage.setItem(KEY, "1"); } catch { /* private mode: it shows again next time */ }
    removeEventListener("resize", place); box.remove(); box = null;
  };
  function place() {
    const el = find(steps[i]);
    if (!el) return;
    const inBar = !!el.closest("nav, aside, .sidebar, .tabs");          // menu items stay where they are
    if (!inBar) { el.scrollIntoView({ block: "start", behavior: "instant" }); scrollBy(0, -16); }
    const r = el.getBoundingClientRect(), pad = 6, gap = 14;
    const w = Math.min(340, innerWidth - 24), tipH = 210;
    // a tall target (the sections on a phone) is lit only as far as leaves room for the bubble under it
    const top = Math.max(8, r.top - pad);
    const bottom = Math.max(top + 48, Math.min(r.bottom + pad, innerHeight - tipH - 90));
    Object.assign(spot.style, { top: `${top}px`, left: `${Math.max(4, r.left - pad)}px`,
      width: `${Math.min(innerWidth - 8, r.width + pad * 2)}px`, height: `${(inBar ? r.bottom + pad : bottom) - top}px` });
    tip.style.width = `${w}px`;
    tip.style.left = `${Math.max(12, Math.min(innerWidth - w - 12, r.left + r.width / 2 - w / 2))}px`;
    // no room under it (the end of the page): the bubble goes above, and the whole target is lit
    const roomBelow = r.bottom + pad + gap + tipH < innerHeight - 80;
    const above = inBar ? r.top > innerHeight / 2 : !roomBelow && r.top > tipH + 40;
    if (above && !inBar) Object.assign(spot.style, { top: `${r.top - pad}px`, height: `${r.height + pad * 2}px` });
    tip.style.top = above ? "" : `${Math.min((inBar ? r.bottom + pad : bottom) + gap, innerHeight - tipH - 12)}px`;
    tip.style.bottom = above ? `${innerHeight - r.top + gap}px` : "";
    // a sidebar item on a wide screen: the bubble beside it, not over it
    if (inBar && !above && innerWidth >= 900) { tip.style.top = `${Math.max(12, r.top - 10)}px`; tip.style.left = `${Math.max(12, r.left - w - 18)}px`; }
  }
  function show() {
    const s = steps[i];
    tip.querySelector(".tour-count").textContent = `${i + 1} / ${steps.length}`;
    tip.querySelector("h2").textContent = s.title;
    tip.querySelector("p").textContent = s.text;
    tip.querySelector("[data-next]").textContent = i === steps.length - 1 ? "فهمت" : "التالي";
    place();
    tip.querySelector("[data-next]").focus();
  }
  box.querySelector("[data-next]").addEventListener("click", () => { if (++i >= steps.length) end(); else show(); });
  box.querySelector("[data-skip]").addEventListener("click", end);
  box.addEventListener("keydown", e => { if (e.key === "Escape") end(); });
  addEventListener("resize", place);
  show();
}
