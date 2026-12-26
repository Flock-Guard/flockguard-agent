// «كيف يعمل النظام»: the animated diagram of the agent (how.html) inside the dashboard.
// The diagram is a fixed explainer: it shows no farm data and calls no gateway URL. The frame is
// drawn once; later refreshes of the dashboard leave it alone so a running animation keeps going.

export function render(el) {
  if (el.querySelector("iframe.how-frame")) return;
  el.innerHTML = `
    <div class="how-bar">
      <p class="how-intro">ما يحدث بعد أن تكتب هدفاً، خطوة بخطوة: متى يعمل النظام وحده، ومتى ينتظر موافقتك.</p>
      <div class="how-actions">
        <button type="button" class="btn" id="howFull">ملء الشاشة</button>
        <a class="btn" href="how.html" target="_blank" rel="noopener">صفحة مستقلة</a>
      </div>
    </div>
    <iframe class="how-frame" src="how.html?embed=1" title="كيف يعمل وكيل FlockGuard" loading="lazy" allowfullscreen></iframe>`;
  el.querySelector("#howFull").addEventListener("click", () => {
    const fr = el.querySelector("iframe");
    // full screen shows the standalone (dark) page: reload it without ?embed for that, and back after
    const back = () => { if (!document.fullscreenElement) { fr.src = "how.html?embed=1"; document.removeEventListener("fullscreenchange", back); } };
    if (fr.requestFullscreen) { fr.src = "how.html"; fr.requestFullscreen().then(() => document.addEventListener("fullscreenchange", back)).catch(() => { fr.src = "how.html?embed=1"; }); }
  });
  const f = el.querySelector("iframe");
  // grow the frame to its page's height (same origin), so the dashboard scrolls, not the frame
  f.addEventListener("load", () => {
    const doc = f.contentDocument;
    if (!doc) return;
    const fit = () => { f.style.height = doc.documentElement.scrollHeight + "px"; };
    fit();
    if ("ResizeObserver" in window) new ResizeObserver(fit).observe(doc.body);
  });
}
