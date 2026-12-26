// Runs the visitor's own house away from the page, so the 3D view stays smooth.
import { Lab } from "./node.js";

let lab = null, info = null, last = 0, sent = 0;
const send = () => { sent = performance.now(); postMessage({ kind: "state", data: lab.state() }); };

setInterval(() => {
  const now = performance.now(), real = Math.min(0.3, (now - last) / 1000);
  last = now;
  if (!lab) return;
  if (!lab.paused) lab.advance(real * lab.speed);
  if (now - sent > 300) send();
}, 50);

const early = [];                       // pressed before the house was ready: done as soon as it is
onmessage = ({ data: m }) => {
  if (m.do === "start") { info = m.info; lab = new Lab(info, m.age); for (const e of early.splice(0)) onmessage({ data: e }); }
  else if (!lab) { early.push(m); return; }
  else if (m.do === "reset") { const { speed, age } = lab, n = lab.flock.b.length; lab = new Lab(info, age, n); lab.speed = speed; }
  else if (m.do === "toggle") lab.toggle(m.id, m.section);
  else if (m.do === "command") { const why = lab.command(m.section, m.device, m.value, m.who); postMessage({ kind: "answer", why, ...m }); }
  else if (m.do === "target") { lab.setTarget(m.value); lab.say(`الحرارة المطلوبة ← ${lab.target.toFixed(1)}°`, m.who); }
  else if (m.do === "repair") lab.repair(m.section);
  else if (m.do === "age") lab.setAge(m.value);
  else if (m.do === "birds") lab.flock.setBirds(m.value);
  else if (m.do === "speed") { lab.speed = m.value; lab.paused = false; }
  else if (m.do === "pause") lab.paused = m.value;
  else if (m.do === "snapshot") postMessage({ kind: "snapshot", data: lab.snapshot() });
  send();
};
