// Installable app: registers the service worker and shows «تثبيت التطبيق» when the browser
// offers installing (Chrome/Edge on desktop and Android).  iPhone/iPad (Safari) has no install
// prompt, so the button explains Share → Add to Home Screen instead.  Not shown once installed.
const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

if ("serviceWorker" in navigator && isSecureContext) {
  navigator.serviceWorker.register("sw.js").catch(() => {});   // the page works without it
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
    await deferred.userChoice.catch(() => null);
    deferred = null;
    show(false);
  } else if (ios) {
    alertIos();
  }
});

function alertIos() {
  const d = document.createElement("dialog");
  d.className = "install-help";
  d.innerHTML = `<p><b>تثبيت FlockGuard على الآيفون</b></p>
    <p>من Safari: اضغط زر المشاركة <span aria-hidden="true">⬆︎</span>، ثم «إضافة إلى الشاشة الرئيسية».</p>
    <form method="dialog"><button>حسناً</button></form>`;
  document.body.append(d);
  d.addEventListener("close", () => d.remove());
  d.showModal();
}

if (ios && !standalone) show(true);
