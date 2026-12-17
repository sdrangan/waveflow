// Hover-card check (tests/viz/test_pricing.py drives it).
// Usage: node browser_card.js <page.html> <level to open, or ""> <node id to hover>
// Prints one JSON line: errors and the card's text.
const { chromium } = require('playwright');
(async () => {
  const [,, file, level, nodeId] = process.argv;
  const out = { errors: [] };
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    page.on('pageerror', e => out.errors.push(String(e)));
    page.on('console', m => { if (m.type() === 'error') out.errors.push(m.text()); });
    await page.goto('file://' + file);
    await page.waitForFunction(() => Number(document.body.dataset.renders) >= 1, null, { timeout: 30000 });
    if (level) {
      await page.evaluate(id => window.wfDiagram.open(id), level);
      await page.waitForFunction(() => Number(document.body.dataset.renders) >= 2, null, { timeout: 30000 });
    }
    const box = await page.locator(`g[data-node="${nodeId}"] rect.body`).boundingBox();
    await page.mouse.move(box.x + 20, box.y + 10);
    await page.waitForSelector('#wf-card:not([hidden])', { timeout: 5000 });
    out.card = await page.evaluate(() => document.getElementById('wf-card').innerText);
    out.conf = await page.evaluate(() => {
      const c = document.querySelector('#wf-card .conf');
      return c ? c.className : null;
    });
  } catch (e) {
    out.errors.push(String(e));
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify(out));
})();
