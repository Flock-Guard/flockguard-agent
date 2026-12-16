// Render final.html → FlockGuard-Phase2-PAT.pdf with the Phase 1 footer:
//   node render_final.js <puppeteer-core dir> $PWD/final.html $PWD/FlockGuard-Phase2-PAT.pdf
const pc = require(process.argv[2]);
(async () => {
  const b = await pc.launch({ executablePath: "/usr/bin/google-chrome", args: ["--no-sandbox"] });
  const p = await b.newPage();
  await p.goto("file://" + process.argv[3], { waitUntil: "networkidle0" });
  const foot = `<div style="width:100%; margin:0 15mm; font-family:'IBM Plex Sans Arabic',sans-serif; font-size:8pt; color:#787c85;
      direction:rtl; display:flex; justify-content:space-between; align-items:center; border-top:1px solid #d3dbe4; padding-top:1.4mm;">
    <span>المشاريع الصغيرة والمتوسطة</span>
    <span style="color:#1f2933; font-size:8.6pt;">صفحة <span class="pageNumber"></span> من <span class="totalPages"></span></span>
    <span>RoboCraft 2.0.0</span></div>`;
  await p.pdf({ path: process.argv[4], format: "A4", printBackground: true, displayHeaderFooter: true,
                headerTemplate: "<div></div>", footerTemplate: foot,
                margin: { top: "12mm", bottom: "15mm", left: "15mm", right: "15mm" } });
  await b.close();
})();
