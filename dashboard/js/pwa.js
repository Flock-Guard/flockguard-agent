// Installable app: registers the service worker and shows «تثبيت التطبيق» until the app is installed.
// When the browser offers installing (Chrome/Edge) the button opens that prompt; otherwise (iPhone
// Safari, or Chrome before it offers) it opens a small sheet with the steps by hand.
const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

if ("serviceWorker" in navigator && isSecureContext) {
  navigator.serviceWorker.register("sw.js").catch(() => {});   // the page works without it
  // a new version took over: load it fully (never a mix of old and new files), but not under someone's
  // fingers: now if the page is in the background, else the next time it comes back to the front
  const hadController = !!navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (!hadController) return;                       // the very first install: this page is already new
    if (document.hidden) location.reload();
    else document.addEventListener("visibilitychange", () => { if (!document.hidden) location.reload(); }, { once: true });
  });
}

let deferred = null;
const ios = /iphone|ipad|ipod/i.test(navigator.userAgent) && !window.MSStream;

function buttons() { return document.querySelectorAll("[data-install]"); }
function show(on) { buttons().forEach((b) => { b.hidden = !on; }); }

window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); deferred = e; show(!standalone); });
window.addEventListener("appinstalled", () => { deferred = null; show(false); });

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-install]");
  if (!b) return;
  if (deferred) {
    deferred.prompt();
    const choice = await deferred.userChoice.catch(() => null);
    deferred = null;
    // dismissed: the button stays, and the next tap shows the steps by hand
    if (choice && choice.outcome === "accepted") show(false);
  } else {
    installSheet();          // no prompt from this browser: say how to add it by hand
  }
});

/** A small sheet with the steps for the phone in hand (the other phone's steps folded below). */
function installSheet() {
  const android = `<li><b>أندرويد (Chrome):</b> اضغط زر القائمة <span class="key" aria-label="ثلاث نقاط">⋮</span> فوق، ثم «إضافة إلى الشاشة الرئيسية» أو «تثبيت التطبيق».</li>`;
  const iphone = `<li><b>آيفون (Safari):</b> اضغط زر المشاركة <span class="key" aria-hidden="true">⬆︎</span> تحت، ثم «إضافة إلى الشاشة الرئيسية».</li>`;
  const d = document.createElement("dialog");
  d.className = "install-help";
  d.innerHTML = `<h2>تثبيت FlockGuard على جوالك</h2>
    <p>يصير له أيقونة على الشاشة ويفتح مثل أي تطبيق، حتى مع إنترنت ضعيف.</p>
    <ol class="install-steps">${ios ? iphone + android : android + iphone}</ol>
    <form method="dialog"><button class="btn primary big-btn">حسناً</button></form>`;
  document.body.append(d);
  d.addEventListener("close", () => d.remove());
  d.addEventListener("click", (ev) => { if (ev.target === d) d.close(); });
  d.showModal();
}

// Not installed yet: the button is always there; it opens the browser's prompt when there is one,
// otherwise the steps above.
if (!standalone) show(true);
