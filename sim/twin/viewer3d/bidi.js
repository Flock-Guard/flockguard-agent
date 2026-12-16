// Arabic pages with English units and names: in a right-to-left line, "20.8 ppm" shows as
// "ppm 20.8" and "CO2 1,635 ppm" falls apart. This wraps every number-with-a-Latin-unit and every
// run of Latin words in <bdi dir="ltr">, so each keeps its own order inside the Arabic sentence.
// It works on the text nodes the pages render (never on attributes), and keeps watching the page,
// so new content (charts' legends, agent answers, live readings) is fixed too.
// The same file is used by the dashboard (dashboard/js/bidi.js) and the 3D viewer (this copy).

const LATIN = "A-Za-z\u00C0-\u024F";
// a number (with sign, decimals, a range) followed by a unit, e.g. "20.8 ppm", "1,635 ppm", "0.5-2 °C"
const NUM_UNIT = `[+\\-−]?\\d[\\d.,]*(?:\\s?[–\\-]\\s?\\d[\\d.,]*)?\\s?(?:ppm|kWh|kW|lux|MB|KB|GB|ms|km/h|m/s|mL|ml|L|kg|g|cm|mm|°C|°F|W|V|Hz|h|min|s|°(?!\\s?م)|%)(?![${LATIN}])`;   // "°م" is an Arabic unit: left as it is
// a run of Latin words, with digits, subscripts and simple punctuation inside it,
// e.g. "Open-Meteo", "Aviagen 2025", "CO₂", "DeepSeek", "ESP32", "NH3 20 ppm"
const WORDS = `[${LATIN}][${LATIN}0-9₀-₉]*(?:[ .\\-/:+][${LATIN}0-9₀-₉][${LATIN}0-9₀-₉.,%°]*)*`;
// a range with an en dash, "24.8–28.8": left to right, not "28.8–24.8" (dates use "-", not "–")
const RANGE = `[+\\-−]?\\d[\\d.,]*\\s?–\\s?[+\\-−]?\\d[\\d.,]*`;
const RE = new RegExp(`${NUM_UNIT}|${RANGE}|${WORDS}`, "g");
const SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "INPUT", "BDI", "CODE", "SVG", "CANVAS", "OPTION", "TITLE"]);
const ARABIC = /[\u0600-\u06FF]/;

function fixText(node) {
  const t = node.nodeValue;
  if (!t || !ARABIC.test(t)) return;            // only lines that mix Arabic with Latin need it
  RE.lastIndex = 0;
  if (!RE.test(t)) return;
  RE.lastIndex = 0;
  const frag = document.createDocumentFragment();
  let last = 0, m;
  while ((m = RE.exec(t))) {
    if (m.index > last) frag.append(t.slice(last, m.index));
    const b = document.createElement("bdi");
    b.dir = "ltr";
    b.textContent = m[0];
    frag.append(b);
    last = m.index + m[0].length;
  }
  if (last < t.length) frag.append(t.slice(last));
  node.replaceWith(frag);
}

function skipped(el) {
  for (let e = el; e && e !== document.body; e = e.parentElement) {
    if (SKIP.has(e.nodeName.toUpperCase()) || e.isContentEditable || e.dataset?.nobidi != null) return true;
  }
  return false;
}

export function fixBidi(root = document.body) {
  if (!root) return;
  if (root.nodeType === Node.TEXT_NODE) {
    if (!skipped(root.parentElement)) fixText(root);
    return;
  }
  if (root.nodeType !== Node.ELEMENT_NODE || skipped(root)) return;
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (skipped(n.parentElement) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const nodes = [];
  while (walk.nextNode()) nodes.push(walk.currentNode);
  nodes.forEach(fixText);
}

let queued = new Set(), timer = 0;
export function watchBidi(root = document.body) {
  fixBidi(root);
  new MutationObserver((list) => {
    for (const m of list) {
      if (m.type === "characterData") queued.add(m.target);
      else m.addedNodes.forEach((n) => queued.add(n));
    }
    if (!timer) timer = requestAnimationFrame(() => {
      timer = 0;
      const todo = queued; queued = new Set();
      todo.forEach((n) => n.isConnected && fixBidi(n));
    });
  }).observe(root, { childList: true, subtree: true, characterData: true });
}
