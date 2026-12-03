// make_pdf.js -- print print.html (from build_static.py) to deck.pdf, one 1920 x 1080 page a slide.
// Run from anywhere:  node presentations/agentic_dse/make_pdf.js
const path = require('path');
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1920, height: 1080 } });
  await p.goto('file://' + path.join(__dirname, 'print.html'), { waitUntil: 'networkidle' });
  await p.waitForTimeout(500);
  await p.pdf({ path: path.join(__dirname, 'deck.pdf'), width: '1920px', height: '1080px', printBackground: true });
  await b.close();
})();
